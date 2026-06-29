"""
System health, diagnostics, and admin endpoints.
"""
import os
import time

from fastapi import APIRouter, HTTPException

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
    return {
        "app_name": "L&T Files Assistant",
        "version": os.getenv("APP_VERSION", "1.0.0"),
        "environment": os.getenv("APP_ENV", "development"),
        "db_type": os.getenv("DB_TYPE", "sqlite"),
        "llm_provider": os.getenv("LLM_PROVIDER", "local"),
        "doc_engine": os.getenv("DOC_ENGINE", "elasticsearch"),
        "embedding_model": os.getenv("EMBEDDING_MODEL", "BAAI/bge-large-zh-v1.5"),
        "rerank_model": os.getenv("RERANK_MODEL", "BAAI/bge-reranker-v2-m3"),
        "upload_dir": os.getenv("UPLOAD_DIR", "./data/uploads"),
        "deepdoc_url": os.getenv("DEEPDOC_URL", "http://localhost:8124"),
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
        r = redis.from_url(os.getenv("REDIS_URL", "redis://localhost:6379/0"))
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
        return {"status": "ok", "type": os.getenv("DB_TYPE", "sqlite")}
    except Exception as e:
        return {"status": "error", "error": str(e)}


def _check_es() -> dict:
    try:
        from rag.utils.es_conn import ELASTICSEARCH
        info = ELASTICSEARCH.info()
        return {"status": "ok", "version": info["version"]["number"]}
    except Exception as e:
        return {"status": "error", "error": str(e)}


def _check_redis() -> dict:
    try:
        import redis
        r = redis.from_url(os.getenv("REDIS_URL", "redis://localhost:6379/0"))
        r.ping()
        return {"status": "ok"}
    except Exception as e:
        return {"status": "error", "error": str(e)}


def _check_llm() -> dict:
    provider = os.getenv("LLM_PROVIDER", "local").lower()
    configured = True
    if provider == "openai" and not os.getenv("OPENAI_API_KEY"):
        configured = False
    elif provider == "groq" and not os.getenv("GROQ_API_KEY"):
        configured = False
    elif provider == "gemini" and not os.getenv("GEMINI_API_KEY"):
        configured = False
    return {
        "status": "ok" if configured else "warning",
        "provider": provider,
        "configured": configured,
    }
