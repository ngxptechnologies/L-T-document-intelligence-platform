"""
LLM, embedding, and reranking model configuration.
All providers resolved from .env via pydantic BaseSettings.
"""
from fastapi import APIRouter, HTTPException

from api.core.config import settings
from api.core.deps import AdminUser, AuthUser

router = APIRouter()


@router.get("/models/providers")
async def list_providers(user: AuthUser):
    """All supported LLM providers with active/configured status."""
    active = settings.LLM_PROVIDER.lower()
    providers = [
        {
            "id": "openai",
            "name": "OpenAI",
            "active": active == "openai",
            "configured": bool(settings.OPENAI_API_KEY),
            "model": settings.OPENAI_MODEL,
        },
        {
            "id": "groq",
            "name": "Groq (free tier)",
            "active": active == "groq",
            "configured": bool(settings.GROQ_API_KEY),
            "model": settings.GROQ_MODEL,
        },
        {
            "id": "gemini",
            "name": "Google Gemini",
            "active": active == "gemini",
            "configured": bool(settings.GEMINI_API_KEY),
            "model": settings.GEMINI_MODEL,
        },
        {
            "id": "local",
            "name": "Ollama (Local)",
            "active": active == "local",
            "configured": bool(settings.OLLAMA_BASE_URL and settings.OLLAMA_MODEL),
            "model": settings.OLLAMA_MODEL,
        },
    ]
    return {"active_provider": active, "providers": providers}


@router.get("/models/active")
async def get_active_model(user: AuthUser):
    """Active LLM + embedding + reranker — all three resolved from .env."""
    provider = settings.LLM_PROVIDER.lower()
    base_url_map = {
        "local":  settings.OLLAMA_BASE_URL,
        "openai": "https://api.openai.com/v1",
        "groq":   "https://api.groq.com/openai/v1",
        "gemini": "https://generativelanguage.googleapis.com/v1beta",
    }
    return {
        # ── LLM ──────────────────────────────────────────
        "llm": {
            "provider": provider,
            "model":    settings.active_llm_model,
            "base_url": base_url_map.get(provider, ""),
        },
        # ── Embedding ────────────────────────────────────
        "embedding": {
            "provider":   settings.EMBEDDING_PROVIDER,
            "model":      settings.active_embedding_model,
            "factory":    settings.active_embedding_factory,
            "ragflow_id": settings.active_embedding_ragflow_id,
        },
        # ── Reranking ────────────────────────────────────
        "reranking": {
            "provider":   settings.RERANK_PROVIDER or "disabled",
            "model":      settings.active_rerank_model or "disabled",
            "factory":    settings.active_rerank_factory or "disabled",
            "ragflow_id": settings.active_rerank_ragflow_id or "disabled",
            "enabled":    bool(settings.active_rerank_ragflow_id),
        },
    }


@router.get("/models/embedding")
async def get_embedding_config(user: AuthUser):
    """All embedding provider options and which is active."""
    return {
        "active_provider": settings.EMBEDDING_PROVIDER,
        "active_model":    settings.active_embedding_model,
        "active_factory":  settings.active_embedding_factory,
        "ragflow_id":      settings.active_embedding_ragflow_id,
        "options": {
            "openai": {
                "model":       settings.OPENAI_EMBEDDING_MODEL,
                "factory":     "OpenAI",
                "requires_key": True,
                "cost":         "paid",
            },
            "bge": {
                "model":       settings.BGE_EMBEDDING_MODEL,
                "factory":     "BAAI",
                "requires_key": False,
                "cost":         "free",
            },
            "local": {
                "model":       settings.LOCAL_EMBEDDING_MODEL,
                "factory":     "Ollama",
                "requires_key": False,
                "cost":         "free (runs on your machine)",
            },
        },
    }


@router.get("/models/rerank")
async def get_rerank_config(user: AuthUser):
    """Reranking provider options and which is active."""
    return {
        "active_provider": settings.RERANK_PROVIDER or "disabled",
        "active_model":    settings.active_rerank_model or "disabled",
        "active_factory":  settings.active_rerank_factory or "disabled",
        "ragflow_id":      settings.active_rerank_ragflow_id or "disabled",
        "enabled":         bool(settings.active_rerank_ragflow_id),
        "options": {
            "bge": {
                "model":       settings.BGE_RERANK_MODEL,
                "factory":     "BAAI",
                "requires_key": False,
                "cost":         "free",
                "note":         "Set RERANK_PROVIDER=bge in .env to enable",
            },
            "local": {
                "model":       settings.LOCAL_RERANK_MODEL,
                "factory":     "Ollama",
                "requires_key": False,
                "cost":         "free (runs on your machine)",
                "note":         "Set RERANK_PROVIDER=local in .env to enable",
            },
        },
    }


@router.post("/models/test")
async def test_llm_connection(user: AdminUser):
    """Test the active LLM provider with a live call (admin only)."""
    try:
        from litellm import completion
        provider = settings.LLM_PROVIDER.lower()
        model_map = {
            "local":  f"ollama/{settings.OLLAMA_MODEL}",
            "openai": settings.OPENAI_MODEL,
            "groq":   f"groq/{settings.GROQ_MODEL}",
            "gemini": f"gemini/{settings.GEMINI_MODEL}",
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
            kwargs["api_key"] = settings.GROQ_API_KEY
        elif provider == "gemini":
            kwargs["api_key"] = settings.GEMINI_API_KEY

        response = completion(**kwargs)
        return {
            "status": "ok",
            "provider": provider,
            "model": model_id,
            "reply": response.choices[0].message.content,
        }
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"LLM connection failed: {str(e)}")
