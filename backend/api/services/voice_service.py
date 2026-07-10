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

# ── Lazily-loaded singletons ──────────────────────────────────────────────────
_stt_model = None
_tts_model = None
_stt_lock = threading.Lock()
_tts_lock = threading.Lock()
_stt_error = None   # remembered reason if STT can't load (so we don't retry a hopeless import)
_tts_error = None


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


def _load_tts():
    global _tts_model, _tts_error
    if _tts_model is not None:
        return _tts_model
    if _tts_error is not None:
        raise RuntimeError(_tts_error)
    with _tts_lock:
        if _tts_model is not None:
            return _tts_model
        try:
            from piper import PiperVoice
            name = TTS_MODEL[:-5] if TTS_MODEL.endswith(".onnx") else TTS_MODEL
            onnx_path = os.path.join(PIPER_DATA_DIR, name + ".onnx")
            if not os.path.exists(onnx_path):
                raise RuntimeError(
                    f"Piper voice not found at {onnx_path}. Build the image with "
                    f"--build-arg INSTALL_VOICE=true (it pre-downloads the voice), or place "
                    f"{name}.onnx + {name}.onnx.json in {PIPER_DATA_DIR}.")
            use_cuda = _device() == "cuda"
            logger.info("[VOICE] loading Piper TTS voice %s (cuda=%s) ...", name, use_cuda)
            try:
                _tts_model = PiperVoice.load(onnx_path, use_cuda=use_cuda)
            except TypeError:
                # Older piper signature without use_cuda
                _tts_model = PiperVoice.load(onnx_path)
            logger.info("[VOICE] TTS voice ready.")
            return _tts_model
        except Exception as e:
            _tts_error = f"Failed to load TTS voice ({TTS_MODEL}): {e}"
            logger.warning("[VOICE] %s", _tts_error)
            raise RuntimeError(_tts_error)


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


def synthesize(text: str, lang: str | None = None) -> tuple[bytes, int]:
    """Text → speech with Piper. Returns (wav_bytes, sample_rate). English now; the voice is chosen
    by TTS_MODEL (a different Piper voice = a different language later). Runs synchronously (call from
    a threadpool). Written defensively to support the piper API across versions."""
    text = (text or "").strip()
    if not text:
        raise RuntimeError("Empty text for synthesis.")
    import wave
    voice = _load_tts()
    sr = int(getattr(getattr(voice, "config", None), "sample_rate", 22050))
    buf = io.BytesIO()

    # piper >= 1.3: high-level WAV writer.
    if hasattr(voice, "synthesize_wav"):
        with wave.open(buf, "wb") as wf:
            voice.synthesize_wav(text, wf)
        return buf.getvalue(), int(getattr(getattr(voice, "config", None), "sample_rate", sr))

    # piper ~1.2: stream of raw 16-bit PCM chunks → wrap in a WAV container ourselves.
    if hasattr(voice, "synthesize_stream_raw"):
        pcm = bytearray()
        for chunk in voice.synthesize_stream_raw(text):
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
        voice.synthesize(text, wf)
    return buf.getvalue(), sr
