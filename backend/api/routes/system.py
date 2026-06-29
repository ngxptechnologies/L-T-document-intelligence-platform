"""
System health, diagnostics, and admin endpoints.
"""
import os
import time

from fastapi import APIRouter, HTTPException

from api.core.config import settings
from api.core.deps import AdminUser, AuthUser

router = APIRouter()

_START_TIME = time.time()


@router.get("/health")
async def health_check():
    """Public health check — no auth required."""
    return {"status": "ok", "service": "L&T Files Assistant"}


@router.get("/system/status")
async def system_status(user: AuthUser):
    """Full system status for authenticated users."""
    status = {
        "app": {"status": "ok", "uptime_seconds": int(time.time() - _START_TIME)},
        "database": _check_db(),
        "elasticsearch": _check_es(),
        "redis": _check_redis(),
        "llm": _check_llm(),
    }
    overall = all(v.get("status") == "ok" for v in status.values() if isinstance(v, dict))
    return {"overall": "ok" if overall else "degraded", **status}


@router.get("/system/info")
async def system_info(user: AdminUser):
    """Detailed system info for admins."""
    try:
        import common.settings as _cs
        ragflow_embd = getattr(_cs, "EMBEDDING_MDL", "") or "not configured"
        ragflow_rerank = getattr(_cs, "RERANK_MDL", "") or "not configured"
    except Exception:
        ragflow_embd = ragflow_rerank = "unknown"
    return {
        "app_name": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "environment": settings.APP_ENV,
        "db_type": settings.DB_TYPE,
        "llm_provider": settings.LLM_PROVIDER,
        "llm_model": settings.active_llm_model,
        "doc_engine": settings.DOC_ENGINE,
        "ragflow_embedding_model": ragflow_embd,
        "ragflow_rerank_model": ragflow_rerank,
        "max_upload_mb": settings.MAX_UPLOAD_SIZE_MB,
    }


@router.get("/system/parsers")
async def list_parsers(user: AuthUser):
    """List all available document parsers."""
    return {
        "parsers": [
            {"id": "naive",   "name": "General",         "description": "General-purpose chunker for any document"},
            {"id": "paper",   "name": "Academic Paper",  "description": "Optimized for research papers with sections"},
            {"id": "book",    "name": "Book",             "description": "Long-form books with chapters"},
            {"id": "laws",    "name": "Laws / Regulations", "description": "Legal documents and regulations"},
            {"id": "manual",  "name": "Manual",           "description": "Technical manuals and documentation"},
            {"id": "qa",      "name": "Q&A",              "description": "Q&A format documents"},
            {"id": "table",   "name": "Table",            "description": "Tabular data in Excel/CSV"},
            {"id": "resume",  "name": "Resume",           "description": "Resumes and CVs"},
            {"id": "picture", "name": "Picture",          "description": "Image-heavy documents"},
            {"id": "one",     "name": "One (No Chunk)",   "description": "Keep document as single chunk"},
            {"id": "audio",   "name": "Audio",            "description": "Audio files via transcription"},
            {"id": "email",   "name": "Email",            "description": "Email format"},
            {"id": "tag",     "name": "Tag",              "description": "Structured tag documents"},
            {"id": "knowledge_graph", "name": "Knowledge Graph", "description": "GraphRAG entity extraction"},
        ]
    }


@router.post("/system/reindex/{project_id}")
async def reindex_project(project_id: str, user: AdminUser):
    """Re-push all documents in a project to the task queue."""
    try:
        from api.db.services.knowledgebase_service import KnowledgebaseService
        from api.db.services.document_service import DocumentService
        import redis

        _, kb = KnowledgebaseService.get_by_id(project_id)
        if not kb or str(kb.tenant_id) != user.tenant_id:
            raise HTTPException(status_code=404, detail="Project not found")

        docs = DocumentService.query(kb_id=project_id, status="1")
        _pw = settings.REDIS_PASSWORD
        _auth = f":{_pw}@" if _pw else ""
        r = redis.from_url(f"redis://{_auth}{settings.REDIS_HOST}:{settings.REDIS_PORT}/{settings.REDIS_DB}")
        count = 0
        for d in docs:
            r.xadd("te.0.common", {"doc_id": str(d.id), "kb_id": project_id, "action": "parse"})
            DocumentService.update_by_id(str(d.id), {"run": "0", "progress": 0, "progress_msg": ""})
            count += 1
        return {"message": f"Queued {count} documents for re-indexing"}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _check_db() -> dict:
    try:
        from api.db import db_models
        db_models.DB.execute_sql("SELECT 1")
        return {"status": "ok", "type": settings.DB_TYPE}
    except Exception as e:
        return {"status": "error", "error": str(e)}


def _check_es() -> dict:
    try:
        import requests
        resp = requests.get(settings.ES_HOST, timeout=3)
        info = resp.json()
        return {"status": "ok", "version": info["version"]["number"]}
    except Exception as e:
        return {"status": "error", "error": str(e)}


def _check_redis() -> dict:
    try:
        import redis
        password = settings.REDIS_PASSWORD
        auth = f":{password}@" if password else ""
        url = f"redis://{auth}{settings.REDIS_HOST}:{settings.REDIS_PORT}/{settings.REDIS_DB}"
        r = redis.from_url(url)
        r.ping()
        return {"status": "ok"}
    except Exception as e:
        return {"status": "error", "error": str(e)}


def _check_llm() -> dict:
    provider = settings.LLM_PROVIDER.lower()
    configured = bool(settings.active_llm_api_key)
    if provider == "local":
        configured = True  # Ollama has no API key
    return {
        "status": "ok" if configured else "warning",
        "provider": provider,
        "model": settings.active_llm_model,
        "configured": configured,
    }
