"""
LLM and embedding model configuration.
Reads active provider from settings (loaded from .env via pydantic BaseSettings).
"""
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from api.core.config import settings
from api.core.deps import AdminUser, AuthUser

router = APIRouter()


class UpdateLLMRequest(BaseModel):
    provider: str          # local | openai | groq | gemini
    model: Optional[str] = None
    api_key: Optional[str] = None
    base_url: Optional[str] = None


@router.get("/models/providers")
async def list_providers(user: AuthUser):
    """Return all supported LLM providers and their configuration status."""
    provider_map = {
        "local": {
            "name": "Ollama (Local)",
            "configured": bool(settings.OLLAMA_BASE_URL and settings.OLLAMA_MODEL),
            "model": settings.OLLAMA_MODEL,
        },
        "openai": {
            "name": "OpenAI",
            "configured": bool(settings.OPENAI_API_KEY),
            "model": settings.OPENAI_MODEL,
        },
        "groq": {
            "name": "Groq",
            "configured": bool(getattr(settings, "GROQ_API_KEY", "")),
            "model": getattr(settings, "GROQ_MODEL", ""),
        },
        "gemini": {
            "name": "Google Gemini",
            "configured": bool(getattr(settings, "GEMINI_API_KEY", "")),
            "model": getattr(settings, "GEMINI_MODEL", ""),
        },
    }

    active_provider = settings.LLM_PROVIDER.lower()
    providers = [
        {"id": k, "name": v["name"], "active": k == active_provider,
         "configured": v["configured"], "model": v["model"]}
        for k, v in provider_map.items()
    ]
    return {"active_provider": active_provider, "providers": providers}


@router.get("/models/active")
async def get_active_model(user: AuthUser):
    """Return the currently active LLM configuration."""
    provider = settings.LLM_PROVIDER.lower()
    model_map = {
        "local": settings.OLLAMA_MODEL,
        "openai": settings.OPENAI_MODEL,
        "groq": getattr(settings, "GROQ_MODEL", ""),
        "gemini": getattr(settings, "GEMINI_MODEL", ""),
    }
    base_url_map = {
        "local": settings.OLLAMA_BASE_URL,
        "openai": "https://api.openai.com/v1",
        "groq": "https://api.groq.com/openai/v1",
        "gemini": "https://generativelanguage.googleapis.com/v1beta",
    }

    # Resolve what RAGFlow is actually using for embeddings (from common.settings)
    try:
        import common.settings as _cs
        ragflow_embd = getattr(_cs, "EMBEDDING_MDL", "") or "not configured"
        ragflow_rerank = getattr(_cs, "RERANK_MDL", "") or "not configured"
    except Exception:
        ragflow_embd = "unknown"
        ragflow_rerank = "unknown"

    return {
        "provider": provider,
        "model": model_map.get(provider, ""),
        "base_url": base_url_map.get(provider, ""),
        # What THIS backend's config says
        "embedding_model_env": settings.OPENAI_EMBEDDING_MODEL if provider == "openai" else settings.LOCAL_EMBEDDING_MODEL,
        "rerank_model_env": settings.RERANK_MODEL,
        # What RAGFlow's pipeline is ACTUALLY using
        "ragflow_embedding_model": ragflow_embd,
        "ragflow_rerank_model": ragflow_rerank,
    }


@router.get("/models/embedding")
async def get_embedding_config(user: AuthUser):
    try:
        import common.settings as _cs
        ragflow_embd = getattr(_cs, "EMBEDDING_MDL", "") or "not configured"
    except Exception:
        ragflow_embd = "unknown"
    return {
        "openai_embedding_model": settings.OPENAI_EMBEDDING_MODEL,
        "local_embedding_model": settings.LOCAL_EMBEDDING_MODEL,
        "ragflow_active_model": ragflow_embd,
    }


@router.get("/models/rerank")
async def get_rerank_config(user: AuthUser):
    try:
        import common.settings as _cs
        ragflow_rerank = getattr(_cs, "RERANK_MDL", "") or "not configured"
    except Exception:
        ragflow_rerank = "unknown"
    return {
        "env_model": settings.RERANK_MODEL,
        "ragflow_active_model": ragflow_rerank,
    }


@router.post("/models/test")
async def test_llm_connection(user: AdminUser):
    """Test that the active LLM provider is reachable."""
    try:
        from litellm import completion
        provider = settings.LLM_PROVIDER.lower()
        model_map = {
            "local": f"ollama/{settings.OLLAMA_MODEL}",
            "openai": settings.OPENAI_MODEL,
            "groq": f"groq/{getattr(settings, 'GROQ_MODEL', '')}",
            "gemini": f"gemini/{getattr(settings, 'GEMINI_MODEL', '')}",
        }
        model_id = model_map.get(provider, "")

        kwargs = {
            "model": model_id,
            "messages": [{"role": "user", "content": "Reply with 'ok' only."}],
            "max_tokens": 5,
        }
        if provider == "local":
            kwargs["api_base"] = settings.OLLAMA_BASE_URL
        elif provider == "openai":
            kwargs["api_key"] = settings.OPENAI_API_KEY
        elif provider == "groq":
            kwargs["api_key"] = getattr(settings, "GROQ_API_KEY", "")
        elif provider == "gemini":
            kwargs["api_key"] = getattr(settings, "GEMINI_API_KEY", "")

        response = completion(**kwargs)
        reply = response.choices[0].message.content
        return {"status": "ok", "provider": provider, "model": model_id, "reply": reply}
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"LLM connection failed: {str(e)}")
