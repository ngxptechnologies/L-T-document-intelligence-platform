"""
Voice service — Speech-to-Text (STT) and Text-to-Speech (TTS) for the chat.

This module is intentionally ADDITIVE and ISOLATED. It does NOT touch the chat pipeline: voice is
just a wrapper — STT turns the user's speech into text, that text is sent through the EXACT SAME
existing chat flow (router → agents → verifier → RAG), and the final answer text is turned back into
speech by TTS. Nothing about retrieval or answer generation changes.

Design guarantees (so the rest of the app is never affected):
  * The ML libraries (qwen-asr for Qwen3-ASR STT, piper for TTS) are imported LAZILY, inside
    the loader functions — never at module import. If those packages aren't installed, importing this
    module still succeeds and the voice endpoints simply report "unavailable" (HTTP 503). The rest of
    the backend runs exactly as before.
  * Models are loaded once (singletons), on first use, guarded by a lock.
  * Everything is bounded/try-guarded; any failure returns a clean error, never crashes the server.

Models (English now; the language is a parameter so more languages can be enabled later):
  * STT: Qwen3-ASR-1.7B  (Qwen/Qwen3-ASR-1.7B, via the `qwen-asr` package) — multilingual (52
    languages/dialects); we pass language="English".
  * TTS: Piper  (en_US-lessac-medium; a small local ONNX voice, no `transformers` dependency).
    For other languages, point TTS_MODEL at a different Piper voice.
"""
import io
import logging
import os
import subprocess
import tempfile
import threading

logger = logging.getLogger("lt_assistant.voice")

# ── Config (from env, with safe defaults) ────────────────────────────────────
VOICE_ENABLED = os.environ.get("VOICE_ENABLED", "1") == "1"
STT_MODEL = os.environ.get("STT_MODEL", "Qwen/Qwen3-ASR-1.7B")
TTS_MODEL = os.environ.get("TTS_MODEL", "en_US-lessac-medium")   # Piper voice name
DEFAULT_VOICE_LANG = os.environ.get("VOICE_LANG", "en")
_DEVICE_PREF = os.environ.get("VOICE_DEVICE", "auto")  # auto | cuda | cpu
# Where the Piper voice files (<name>.onnx + <name>.onnx.json) live (pre-downloaded in the image).
PIPER_DATA_DIR = os.environ.get("PIPER_DATA_DIR", "/app/piper_voices")

# ── Curated voice catalog (per-project selectable voices) ────────────────────
# Fixed, hand-picked set exposed to the UI for project-level voice customization. `id` is the
# Piper voice name (must have a matching .onnx/.onnx.json in PIPER_DATA_DIR — see Dockerfile.lt).
# This is ADDITIVE: a project with no voice_id set keeps using the TTS_MODEL env default above,
# unaffected by any of this.
VOICE_CATALOG = [
    {"id": "en_US-ryan-medium", "name": "Leo", "gender": "male"},
    {"id": "en_GB-alan-medium", "name": "Noah", "gender": "male"},
    {"id": "en_US-lessac-high", "name": "Aira", "gender": "female"},
    {"id": "en_GB-cori-medium", "name": "Eva", "gender": "female"},
]


def voice_catalog() -> list[dict]:
    """The curated voice list, each flagged with whether its files are actually present on this
    server (only pre-baked voices — see Dockerfile.lt INSTALL_VOICE — are usable without a rebuild)."""
    out = []
    for v in VOICE_CATALOG:
        onnx_path = os.path.join(PIPER_DATA_DIR, v["id"] + ".onnx")
        out.append({**v, "available": os.path.exists(onnx_path)})
    return out


# ── Lazily-loaded singletons ──────────────────────────────────────────────────
_stt_model = None
_stt_lock = threading.Lock()
_stt_error = None   # remembered reason if STT can't load (so we don't retry a hopeless import)
# TTS voices are cached per voice-name (a project can pick any of the 4 catalog voices, or none —
# in which case the TTS_MODEL default below is used), not as a single global singleton.
_tts_models: dict = {}
_tts_lock = threading.Lock()
_tts_errors: dict = {}


def _device() -> str:
    if _DEVICE_PREF in ("cuda", "cpu"):
        return _DEVICE_PREF
    try:
        import torch
        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def _packages_present() -> tuple[bool, str]:
    """Cheap check (import spec only, no model load) — are the voice libs installed?"""
    import importlib.util
    missing = []
    if importlib.util.find_spec("qwen_asr") is None:
        missing.append("qwen-asr (Qwen3-ASR STT)")
    if importlib.util.find_spec("piper") is None:
        missing.append("piper-tts (Piper TTS)")
    if missing:
        return False, "Voice packages not installed: " + ", ".join(missing)
    return True, ""


# Map short language codes to the full language NAMES Qwen3-ASR expects (English now; extend later).
# Unknown / empty → None, which makes Qwen3-ASR auto-detect the spoken language.
_QWEN_LANG_NAMES = {
    "en": "English", "zh": "Chinese", "yue": "Cantonese", "ar": "Arabic", "de": "German",
    "fr": "French", "es": "Spanish", "pt": "Portuguese", "id": "Indonesian", "it": "Italian",
    "ko": "Korean", "ru": "Russian", "th": "Thai", "vi": "Vietnamese", "ja": "Japanese",
    "tr": "Turkish", "hi": "Hindi", "ms": "Malay", "nl": "Dutch", "sv": "Swedish", "da": "Danish",
    "fi": "Finnish", "pl": "Polish", "cs": "Czech", "fil": "Filipino", "fa": "Persian",
    "el": "Greek", "hu": "Hungarian", "mk": "Macedonian", "ro": "Romanian",
}


def _qwen_language(lang: str | None) -> str | None:
    code = (lang or DEFAULT_VOICE_LANG or "").strip().lower()
    return _QWEN_LANG_NAMES.get(code)


def status() -> dict:
    """Report voice availability WITHOUT loading the (heavy) models."""
    if not VOICE_ENABLED:
        return {"available": False, "reason": "Voice is disabled (VOICE_ENABLED=0).",
                "stt_model": STT_MODEL, "tts_model": TTS_MODEL, "lang": DEFAULT_VOICE_LANG}
    ok, reason = _packages_present()
    return {"available": ok, "reason": reason if not ok else "",
            "stt_model": STT_MODEL, "tts_model": TTS_MODEL,
            "lang": DEFAULT_VOICE_LANG, "device": _device()}


# ── Audio conversion (browser records webm/opus; normalise to 16 kHz mono wav for the STT model) ──
def _to_wav_16k_mono(audio_bytes: bytes, src_suffix: str) -> str:
    """Convert arbitrary uploaded audio to a 16 kHz mono WAV file via ffmpeg. Returns the wav path."""
    in_fd, in_path = tempfile.mkstemp(suffix=src_suffix or ".webm")
    out_fd, out_path = tempfile.mkstemp(suffix=".wav")
    os.close(in_fd)
    os.close(out_fd)
    with open(in_path, "wb") as f:
        f.write(audio_bytes)
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-i", in_path, "-ar", "16000", "-ac", "1", "-f", "wav", out_path],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
    except FileNotFoundError:
        raise RuntimeError("ffmpeg is not installed on the server — required to decode recorded audio.")
    except subprocess.CalledProcessError as e:
        raise RuntimeError(f"Audio conversion failed: {e.stderr.decode('utf-8', 'ignore')[:300]}")
    finally:
        try:
            os.remove(in_path)
        except OSError:
            pass
    return out_path


def _load_stt():
    global _stt_model, _stt_error
    if _stt_model is not None:
        return _stt_model
    if _stt_error is not None:
        raise RuntimeError(_stt_error)
    with _stt_lock:
        if _stt_model is not None:
            return _stt_model
        try:
            import torch
            from qwen_asr import Qwen3ASRModel
            dev = _device()
            device_map = "cuda:0" if dev == "cuda" else "cpu"
            dtype = torch.bfloat16 if dev == "cuda" else torch.float32
            logger.info("[VOICE] loading STT model %s on %s ...", STT_MODEL, device_map)
            _stt_model = Qwen3ASRModel.from_pretrained(
                STT_MODEL,
                dtype=dtype,
                device_map=device_map,
                max_inference_batch_size=8,
                max_new_tokens=256,
            )
            logger.info("[VOICE] STT model ready.")
            return _stt_model
        except Exception as e:
            _stt_error = f"Failed to load STT model ({STT_MODEL}): {e}"
            logger.warning("[VOICE] %s", _stt_error)
            raise RuntimeError(_stt_error)


def _load_tts(voice_name: str | None = None):
    """Load (or return the cached) Piper voice. `voice_name` overrides the TTS_MODEL default —
    used for a project's chosen voice from VOICE_CATALOG. Each distinct voice name loaded is
    cached independently so multiple projects with different voices can synthesize concurrently."""
    name = (voice_name or TTS_MODEL or "").strip()
    if name in _tts_models:
        return _tts_models[name]
    if name in _tts_errors:
        raise RuntimeError(_tts_errors[name])
    with _tts_lock:
        if name in _tts_models:
            return _tts_models[name]
        try:
            from piper import PiperVoice
            clean = name[:-5] if name.endswith(".onnx") else name
            onnx_path = os.path.join(PIPER_DATA_DIR, clean + ".onnx")
            if not os.path.exists(onnx_path):
                raise RuntimeError(
                    f"Piper voice not found at {onnx_path}. Build the image with "
                    f"--build-arg INSTALL_VOICE=true (it pre-downloads the voice), or place "
                    f"{clean}.onnx + {clean}.onnx.json in {PIPER_DATA_DIR}.")
            use_cuda = _device() == "cuda"
            logger.info("[VOICE] loading Piper TTS voice %s (cuda=%s) ...", clean, use_cuda)
            try:
                model = PiperVoice.load(onnx_path, use_cuda=use_cuda)
            except TypeError:
                # Older piper signature without use_cuda
                model = PiperVoice.load(onnx_path)
            _tts_models[name] = model
            logger.info("[VOICE] TTS voice %s ready.", clean)
            return model
        except Exception as e:
            _tts_errors[name] = f"Failed to load TTS voice ({name}): {e}"
            logger.warning("[VOICE] %s", _tts_errors[name])
            raise RuntimeError(_tts_errors[name])


def transcribe(audio_bytes: bytes, filename: str = "audio.webm", lang: str | None = None) -> str:
    """Speech → text. `lang` is accepted for forward-compat; English ('en') for now.
    Runs synchronously (call from a threadpool). Raises RuntimeError on failure."""
    model = _load_stt()
    suffix = os.path.splitext(filename or "")[1].lower() or ".webm"
    wav_path = _to_wav_16k_mono(audio_bytes, suffix)
    try:
        # Qwen3-ASR: `language` takes a full language NAME ("English") or None for auto-detect.
        out = model.transcribe(audio=wav_path, language=_qwen_language(lang))
        # Returns a list of results; each has a `.text` (and `.language`) attribute.
        if not out:
            return ""
        first = out[0]
        text = getattr(first, "text", first)
        return (text or "").strip()
    finally:
        try:
            os.remove(wav_path)
        except OSError:
            pass


# When a single utterance is too long, Piper can slur/garble it — worst on faster voices (e.g. Leo /
# en_US-ryan-medium), which on a long, sparsely-punctuated paragraph runs fast and unclear. Splitting
# long sentences into clause-sized segments keeps each utterance short and clear. 180 chars was chosen
# empirically (measured via an STT round-trip: it restored a long run-on's intelligibility to the level
# of the default voice), and it leaves normal-length sentences as a single unbroken segment so ordinary
# replies are unchanged for EVERY voice.
_TTS_MAX_SEGMENT_CHARS = 180


def _split_for_tts(text: str, max_chars: int = _TTS_MAX_SEGMENT_CHARS) -> list[str]:
    """Split text into speak-friendly segments no longer than max_chars, breaking first at sentence
    ends (. ! ?), then at clause delimiters (, ; :), and finally at word boundaries — the punctuation
    is kept so Piper preserves natural pauses. Short input comes back as a single segment."""
    import re
    text = re.sub(r"\s+", " ", (text or "").strip())
    if not text:
        return []
    sentences = re.findall(r"[^.!?]*[.!?]+|\S[^.!?]*$", text)
    segments: list[str] = []
    for sent in sentences:
        sent = sent.strip()
        if not sent:
            continue
        if len(sent) <= max_chars:
            segments.append(sent)
            continue
        clauses = re.findall(r"[^,;:]*[,;:]+|\S[^,;:]*$", sent)
        cur = ""
        for cl in clauses:
            cl = cl.strip()
            if not cl:
                continue
            if len(cur) + len(cl) + 1 <= max_chars:
                cur = (cur + " " + cl).strip()
            else:
                if cur:
                    segments.append(cur)
                if len(cl) <= max_chars:
                    cur = cl
                else:  # a single clause longer than the budget → hard word-split
                    piece = ""
                    for w in cl.split():
                        if len(piece) + len(w) + 1 <= max_chars:
                            piece = (piece + " " + w).strip()
                        else:
                            if piece:
                                segments.append(piece)
                            piece = w
                    cur = piece
        if cur:
            segments.append(cur)
    return segments


def _needs_segmentation(text: str, max_chars: int = _TTS_MAX_SEGMENT_CHARS) -> bool:
    """True only if some sentence exceeds the budget (whole-text synthesis would make an over-long
    utterance). Normal, well-punctuated replies return False and take the unchanged whole-text path."""
    import re
    for sent in re.split(r"(?<=[.!?])\s+", (text or "").strip()):
        if len(sent) > max_chars:
            return True
    return False


def synthesize(text: str, lang: str | None = None, voice: str | None = None) -> tuple[bytes, int]:
    """Text → speech with Piper. Returns (wav_bytes, sample_rate). `voice` (a VOICE_CATALOG id, e.g.
    "en_US-ryan-medium") overrides the global TTS_MODEL default — used to honor a project's chosen
    voice; omit/None to keep prior behavior. Runs synchronously (call from a threadpool). Written
    defensively to support the piper API across versions."""
    text = (text or "").strip()
    if not text:
        raise RuntimeError("Empty text for synthesis.")
    import wave
    tts = _load_tts(voice)
    sr = int(getattr(getattr(tts, "config", None), "sample_rate", 22050))
    buf = io.BytesIO()

    # Only when some sentence is too long: split at sentence/clause boundaries and synthesize each
    # piece, concatenating the PCM. This fixes the fast/garbled long-paragraph case (esp. Leo) without
    # touching normal replies — well-punctuated text skips this and takes the unchanged path below.
    if _needs_segmentation(text) and hasattr(tts, "synthesize"):
        try:
            pcm = bytearray()
            seg_sr, samp_w, chans = sr, 2, 1
            got = False
            for seg in _split_for_tts(text):
                for chunk in tts.synthesize(seg):
                    data = getattr(chunk, "audio_int16_bytes", None)
                    if data:
                        pcm.extend(data)
                        got = True
                        seg_sr = int(getattr(chunk, "sample_rate", seg_sr))
                        samp_w = int(getattr(chunk, "sample_width", samp_w))
                        chans = int(getattr(chunk, "sample_channels", chans))
            if got:
                with wave.open(buf, "wb") as wf:
                    wf.setnchannels(chans)
                    wf.setsampwidth(samp_w)
                    wf.setframerate(seg_sr)
                    wf.writeframes(bytes(pcm))
                return buf.getvalue(), seg_sr
        except Exception:
            logger.warning("[VOICE] segmented synthesis failed — falling back to whole-text path", exc_info=True)
            buf = io.BytesIO()

    # piper >= 1.3: high-level WAV writer.
    if hasattr(tts, "synthesize_wav"):
        with wave.open(buf, "wb") as wf:
            tts.synthesize_wav(text, wf)
        return buf.getvalue(), int(getattr(getattr(tts, "config", None), "sample_rate", sr))

    # piper ~1.2: stream of raw 16-bit PCM chunks → wrap in a WAV container ourselves.
    if hasattr(tts, "synthesize_stream_raw"):
        pcm = bytearray()
        for chunk in tts.synthesize_stream_raw(text):
            pcm.extend(chunk)
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(bytes(pcm))
        return buf.getvalue(), sr

    # Last resort: older signature that writes directly into a wave file object.
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        tts.synthesize(text, wf)
    return buf.getvalue(), sr
