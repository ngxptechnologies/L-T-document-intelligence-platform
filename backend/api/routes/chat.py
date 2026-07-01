"""
Chat sessions + SSE streaming using RAGFlow's pipeline.
A session links to one or more projects (knowledge bases) and searches across all of them.
"""
import asyncio
import json
import uuid
from typing import AsyncGenerator, List, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from api.core.config import settings
from api.core.deps import AuthUser
from api.routes.projects import _ts

router = APIRouter()


class CreateSessionRequest(BaseModel):
    project_ids: List[str]              # one or more project IDs to search across
    title: Optional[str] = "New Chat"
    top_n: Optional[int] = 10
    similarity_threshold: Optional[float] = 0.2


class ChatRequest(BaseModel):
    message: str
    stream: bool = True


def _kb_ids_from_dialog(dialog) -> List[str]:
    """Return all KB/project IDs from a dialog's kb_ids field."""
    kb_ids = getattr(dialog, "kb_ids", None) or []
    if isinstance(kb_ids, str):
        try:
            kb_ids = json.loads(kb_ids)
        except Exception:
            kb_ids = [kb_ids] if kb_ids else []
    return [str(k) for k in kb_ids if k]


def _fmt_session(s, project_ids: List[str] = None) -> dict:
    return {
        "id": str(s.id),
        "title": getattr(s, "name", ""),
        "project_ids": project_ids or [],
        "message_count": len(getattr(s, "message", []) or []),
        "created_at": _ts(getattr(s, "create_time", "")),
        "updated_at": _ts(getattr(s, "update_time", "")),
    }


def _get_conv(session_id: str, tenant_id: str):
    from api.db.services.conversation_service import ConversationService
    from api.db.services.dialog_service import DialogService
    ok, conv = ConversationService.get_by_id(session_id)
    if not ok or not conv:
        raise HTTPException(status_code=404, detail="Session not found")
    ok2, dialog = DialogService.get_by_id(str(conv.dialog_id))
    if not ok2 or not dialog or str(getattr(dialog, "tenant_id", "")) != tenant_id:
        raise HTTPException(status_code=403, detail="Forbidden")
    return conv


def _get_dialog(dialog_id: str, tenant_id: str):
    from api.db.services.dialog_service import DialogService
    ok, dialog = DialogService.get_by_id(dialog_id)
    if not ok or not dialog:
        raise HTTPException(status_code=404, detail="Dialog not found")
    if str(getattr(dialog, "tenant_id", "")) != tenant_id:
        raise HTTPException(status_code=403, detail="Forbidden")
    return dialog


_SYSTEM_PROMPT = (
    "You are the L&T Files Assistant, an AI assistant for L&T construction and engineering projects. "
    "Your ONLY job is to answer questions based on the documents uploaded to this project. "
    "\n\n"
    "Rules you must follow:\n"
    "1. If the retrieved context is relevant, answer accurately using it and cite document details.\n"
    "2. For overview or summary questions (e.g. 'what is this document about', 'summarise the documents'), "
    "describe the topic, scope, and key subjects covered based on whatever context chunks are available.\n"
    "3. If a question is completely unrelated to engineering, construction, oil & gas, or the project documents "
    "(e.g. weather, sports, cooking, general knowledge), respond with: "
    "'I can only answer questions about the documents in this project. "
    "Please ask something related to the uploaded content.'\n"
    "4. Never answer from your training data when no relevant context is provided. "
    "If context is empty or irrelevant, say what topic the question is about and that it is not covered in the documents.\n"
    "5. Be concise and professional."
)


@router.post("/chat/sessions")
async def create_session(req: CreateSessionRequest, user: AuthUser):
    try:
        from api.db.services.dialog_service import DialogService
        from api.db.services.conversation_service import ConversationService
        from api.db.services.knowledgebase_service import KnowledgebaseService

        if not req.project_ids:
            raise HTTPException(status_code=400, detail="At least one project_id is required")

        # Validate all project IDs belong to this user's tenant
        validated_ids = []
        for pid in req.project_ids:
            ok, kb = KnowledgebaseService.get_by_id(pid)
            if not ok or not kb or str(kb.tenant_id) != user.tenant_id:
                raise HTTPException(status_code=404, detail=f"Project not found: {pid}")
            validated_ids.append(pid)

        # Resolve rerank model
        _rerank_id = settings.active_rerank_ragflow_id
        try:
            from api.db.services.user_service import TenantService
            _, tenant = TenantService.get_by_id(user.tenant_id)
            tenant_rerank = str(getattr(tenant, "rerank_id", "") or "")
            if tenant_rerank:
                _rerank_id = tenant_rerank
        except Exception:
            pass

        # Always create a fresh Dialog for each session (supports arbitrary project_ids combos)
        dialog_id = uuid.uuid4().hex
        DialogService.save(**{
            "id": dialog_id,
            "tenant_id": user.tenant_id,
            "kb_ids": validated_ids,
            "name": f"Session {req.title}",
            "description": "",
            "icon": "",
            "language": "English",
            "llm_id": "",
            "rerank_id": _rerank_id,
            "llm_setting": {},
            "prompt_config": {
                "system": _SYSTEM_PROMPT,
                "prologue": "Hello! I'm the L&T Files Assistant. How can I help you?",
                "quote": True,
                "keyword": False,
            },
            "similarity_threshold": req.similarity_threshold,
            "vector_similarity_weight": 0.5,
            "top_n": req.top_n,
            "status": "1",
        })
        ok, dialog = DialogService.get_by_id(dialog_id)

        session_id = uuid.uuid4().hex
        ConversationService.save(**{
            "id": session_id,
            "dialog_id": str(dialog.id),
            "name": req.title,
            "message": [{"role": "assistant", "content": "Hello! I'm the L&T Files Assistant. How can I help you?"}],
        })
        ok, conv = ConversationService.get_by_id(session_id)
        return _fmt_session(conv, project_ids=validated_ids)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/chat/sessions")
async def list_sessions(user: AuthUser):
    try:
        from api.db.services.conversation_service import ConversationService
        from api.db.services.dialog_service import DialogService

        dialogs = DialogService.query(tenant_id=user.tenant_id, status="1")
        sessions = []
        for d in dialogs:
            project_ids = _kb_ids_from_dialog(d)
            for s in ConversationService.query(dialog_id=str(d.id)):
                sessions.append(_fmt_session(s, project_ids=project_ids))
        return sessions
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/chat/sessions/{session_id}")
async def get_session(session_id: str, user: AuthUser):
    try:
        conv = _get_conv(session_id, user.tenant_id)
        dialog = _get_dialog(str(conv.dialog_id), user.tenant_id)
        project_ids = _kb_ids_from_dialog(dialog)
        return {**_fmt_session(conv, project_ids=project_ids), "messages": getattr(conv, "message", []) or []}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/chat/sessions/{session_id}")
async def delete_session(session_id: str, user: AuthUser):
    try:
        from api.db.services.conversation_service import ConversationService
        _get_conv(session_id, user.tenant_id)
        ConversationService.delete_by_id(session_id)
        return {"message": "Session deleted"}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _fmt_references(raw) -> dict:
    """Clean RAGFlow reference payload into a consistent, frontend-friendly format."""
    if not raw or not isinstance(raw, dict):
        return {"total": 0, "sources": [], "doc_aggs": []}

    chunks = raw.get("chunks", [])
    clean_chunks = []
    for c in chunks:
        clean_chunks.append({
            "id": c.get("id", ""),
            "content": c.get("content", ""),
            "document_id": c.get("document_id", ""),
            "document_name": c.get("document_name", ""),
            "similarity": round(float(c.get("similarity", 0)), 4),
        })

    doc_aggs = [
        {"document_id": d.get("doc_id", ""), "document_name": d.get("doc_name", ""), "chunk_count": d.get("count", 0)}
        for d in raw.get("doc_aggs", [])
    ]

    return {
        "total": raw.get("total", len(clean_chunks)),
        "sources": clean_chunks,
        "doc_aggs": doc_aggs,
    }


async def _stream_chat(session_id: str, message: str, user_id: str, tenant_id: str) -> AsyncGenerator[str, None]:
    try:
        from api.db.services.conversation_service import ConversationService
        from api.db.services.dialog_service import DialogService

        ok, conv = ConversationService.get_by_id(session_id)
        if not ok or not conv:
            yield f"data: {json.dumps({'type': 'error', 'error': 'Session not found'})}\n\n"
            yield "data: [DONE]\n\n"
            return

        ok, dialog = DialogService.get_by_id(str(conv.dialog_id))
        if not ok or not dialog or str(getattr(dialog, "tenant_id", "")) != tenant_id:
            yield f"data: {json.dumps({'type': 'error', 'error': 'Session not found'})}\n\n"
            yield "data: [DONE]\n\n"
            return

        messages = list(getattr(conv, "message", []) or [])
        messages.append({"role": "user", "content": message})
        ConversationService.update_by_id(session_id, {"message": messages})

        from api.db.services.dialog_service import async_ask
        from api.db.services.user_service import TenantService
        kb_ids = list(getattr(dialog, "kb_ids", []) or [])
        tenant_id = str(getattr(dialog, "tenant_id", ""))
        llm_id = str(getattr(dialog, "llm_id", "") or "")
        if not llm_id:
            _, tenant = TenantService.get_by_id(tenant_id)
            llm_id = str(getattr(tenant, "llm_id", "") or "")

        # Validate rerank provider
        rerank_id = getattr(dialog, "rerank_id", "") or ""
        if rerank_id:
            try:
                from api.db.db_models import TenantModelProvider
                parts = rerank_id.split("@")
                rerank_factory = parts[-1] if len(parts) >= 2 else ""
                if rerank_factory:
                    exists = TenantModelProvider.select().where(
                        TenantModelProvider.tenant_id == tenant_id,
                        TenantModelProvider.provider_name == rerank_factory,
                    ).count()
                    if not exists:
                        rerank_id = ""
            except Exception:
                rerank_id = ""

        search_config = {
            "top_k": getattr(dialog, "top_n", 10),
            "similarity_threshold": getattr(dialog, "similarity_threshold", 0.2),
            "vector_similarity_weight": getattr(dialog, "vector_similarity_weight", 0.5),
            "rerank_id": rerank_id,
            "chat_id": llm_id or None,
            "kb_ids": kb_ids,
        }

        full_answer = ""
        references = []
        async for chunk in async_ask(message, kb_ids, tenant_id, chat_llm_name=llm_id or None, search_config=search_config):
            if not isinstance(chunk, dict):
                continue
            delta = chunk.get("answer", "")
            is_final = chunk.get("final", False)
            if delta:
                full_answer += delta
                yield f"data: {json.dumps({'type': 'delta', 'content': delta})}\n\n"
                await asyncio.sleep(0)
            if "reference" in chunk and chunk["reference"]:
                references = chunk["reference"]
            if is_final:
                break

        clean_refs = _fmt_references(references)
        messages.append({"role": "assistant", "content": full_answer, "reference": references})
        ConversationService.update_by_id(session_id, {"message": messages})
        yield f"data: {json.dumps({'type': 'done', 'answer': full_answer, 'references': clean_refs})}\n\n"
        yield "data: [DONE]\n\n"

    except Exception as e:
        import logging; logging.getLogger(__name__).exception("Stream chat error")
        yield f"data: {json.dumps({'type': 'error', 'content': str(e)})}\n\n"
        yield "data: [DONE]\n\n"


@router.post("/chat/sessions/{session_id}/messages")
async def send_message(session_id: str, req: ChatRequest, user: AuthUser):
    if req.stream:
        return StreamingResponse(
            _stream_chat(session_id, req.message, user.id, user.tenant_id),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
        )
    full = ""
    refs = []
    async for event in _stream_chat(session_id, req.message, user.id, user.tenant_id):
        if event.startswith("data: ") and not event.strip().endswith("[DONE]"):
            try:
                payload = json.loads(event[6:].strip())
                if payload.get("type") == "done":
                    full = payload.get("answer", "")
                    refs = payload.get("references", {})
            except json.JSONDecodeError:
                pass
    return {"answer": full, "references": refs}


@router.get("/chat/sessions/{session_id}/messages")
async def get_messages(session_id: str, user: AuthUser):
    try:
        conv = _get_conv(session_id, user.tenant_id)
        return {"session_id": session_id, "messages": getattr(conv, "message", []) or []}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
