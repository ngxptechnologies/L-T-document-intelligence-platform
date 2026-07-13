"""
Voice endpoints — Speech-to-Text and Text-to-Speech for the chat UI.

These are thin wrappers around `api.services.voice_service`. They do NOT run the chat pipeline
themselves: the frontend calls `/voice/transcribe` to turn a recording into text, then sends that
text through the normal `/chat/.../messages` flow (unchanged), and finally calls `/voice/synthesize`
on the answer text to get audio back. Fully additive — if the voice models aren't installed these
return 503 and nothing else in the app is affected.
"""
import logging

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from api.core.deps import AuthUser
from api.services import voice_service

router = APIRouter()
logger = logging.getLogger("lt_assistant.voice")

# Cap the recording size we'll accept (defensive) — ~25 MB is plenty for a chat utterance.
_MAX_AUDIO_BYTES = 25 * 1024 * 1024


class SynthesizeRequest(BaseModel):
    text: str
    lang: str | None = None
    project_id: str | None = None  # resolves to that project's chosen voice (VOICE_CATALOG id)


@router.get("/voice/status")
async def voice_status(user: AuthUser):
    """Whether voice is available (models installed + enabled). Never loads the models."""
    return voice_service.status()


@router.get("/voice/catalog")
async def voice_catalog(user: AuthUser):
    """Curated list of selectable voices for project voice-customization (each flagged whether it's
    actually installed on this server)."""
    return {"voices": voice_service.voice_catalog()}


@router.post("/voice/transcribe")
async def voice_transcribe(user: AuthUser, audio: UploadFile = File(...), lang: str | None = None):
    """Speech → text. Accepts the browser recording (webm/opus/wav/…) and returns the transcript."""
    st = voice_service.status()
    if not st.get("available"):
        raise HTTPException(status_code=503, detail=st.get("reason") or "Voice is not available.")
    data = await audio.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty audio upload.")
    if len(data) > _MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail="Recording too large.")
    try:
        text = await run_in_threadpool(voice_service.transcribe, data, audio.filename or "audio.webm", lang)
    except Exception as e:
        logger.warning("[VOICE] transcribe failed: %s", e)
        raise HTTPException(status_code=500, detail=f"Transcription failed: {e}")
    return {"text": text, "lang": lang or st.get("lang", "en")}


@router.post("/voice/synthesize")
async def voice_synthesize(req: SynthesizeRequest, user: AuthUser):
    """Text → speech. Returns a WAV audio stream of the spoken answer."""
    st = voice_service.status()
    if not st.get("available"):
        raise HTTPException(status_code=503, detail=st.get("reason") or "Voice is not available.")
    if not (req.text or "").strip():
        raise HTTPException(status_code=400, detail="Empty text.")
    voice_id = None
    if req.project_id:
        try:
            from api.db.services.knowledgebase_service import KnowledgebaseService
            ok, kb = KnowledgebaseService.get_by_id(req.project_id)
            if ok and kb and str(kb.tenant_id) == user.tenant_id:
                voice_id = getattr(kb, "voice_id", None) or None
        except Exception:
            voice_id = None
    try:
        wav_bytes, _sr = await run_in_threadpool(voice_service.synthesize, req.text, req.lang, voice_id)
    except Exception as e:
        logger.warning("[VOICE] synthesize failed: %s", e)
        raise HTTPException(status_code=500, detail=f"Speech synthesis failed: {e}")
    return Response(content=wav_bytes, media_type="audio/wav",
                    headers={"Cache-Control": "no-store"})
