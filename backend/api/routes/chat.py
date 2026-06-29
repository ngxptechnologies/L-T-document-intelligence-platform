"""
Chat sessions + SSE streaming using RAGFlow's pipeline.
Each chat session is tied to a project (knowledge base).
"""
import asyncio
import json
import uuid
from typing import AsyncGenerator, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from api.core.config import settings
from api.core.deps import AuthUser

router = APIRouter()


class CreateSessionRequest(BaseModel):
    project_id: str
    title: Optional[str] = "New Chat"
    top_n: Optional[int] = 10          # how many chunks to retrieve (1-50)
    similarity_threshold: Optional[float] = 0.2


class ChatRequest(BaseModel):
    message: str
    stream: bool = True


def _fmt_session(s) -> dict:
    return {
        "id": str(s.id),
        "title": getattr(s, "name", ""),
        "project_id": str(getattr(s, "dialog_id", "")),
        "message_count": len(getattr(s, "message", []) or []),
        "created_at": str(getattr(s, "create_time", "")),
        "updated_at": str(getattr(s, "update_time", "")),
    }


def _get_kb(project_id: str, tenant_id: str):
    from api.db.services.knowledgebase_service import KnowledgebaseService
    ok, kb = KnowledgebaseService.get_by_id(project_id)
    if not ok or not kb or str(kb.tenant_id) != tenant_id:
        raise HTTPException(status_code=404, detail="Project not found")
    return kb


def _get_conv(session_id: str):
    from api.db.services.conversation_service import ConversationService
    ok, conv = ConversationService.get_by_id(session_id)
    if not ok or not conv:
        raise HTTPException(status_code=404, detail="Session not found")
    return conv


def _get_dialog(dialog_id: str):
    from api.db.services.dialog_service import DialogService
    ok, dialog = DialogService.get_by_id(dialog_id)
    if not ok or not dialog:
        raise HTTPException(status_code=404, detail="Dialog not found")
    return dialog


@router.post("/chat/sessions")
async def create_session(req: CreateSessionRequest, user: AuthUser):
    try:
        from api.db.services.dialog_service import DialogService
        from api.db.services.conversation_service import ConversationService

        kb = _get_kb(req.project_id, user.tenant_id)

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

        # Resolve tenant's rerank model if available
        # Resolve rerank model: prefer tenant DB setting, fall back to .env RERANK_PROVIDER
        _rerank_id = settings.active_rerank_ragflow_id  # default from .env
        try:
            from api.db.services.user_service import TenantService
            _, tenant = TenantService.get_by_id(user.tenant_id)
            tenant_rerank = str(getattr(tenant, "rerank_id", "") or "")
            if tenant_rerank:
                _rerank_id = tenant_rerank  # RAGFlow UI setting takes priority
        except Exception:
            pass

        dialogs = DialogService.query(kb_id=req.project_id, tenant_id=user.tenant_id, status="1")
        if dialogs:
            dialog = dialogs[0]
            # Always sync the latest system prompt, weights, and reranker
            DialogService.update_by_id(str(dialog.id), {
                "prompt_config": {
                    **getattr(dialog, "prompt_config", {}),
                    "system": _SYSTEM_PROMPT,
                },
                "vector_similarity_weight": 0.5,
                "top_n": req.top_n,
                "similarity_threshold": req.similarity_threshold,
                "rerank_id": _rerank_id,
            })
            _, dialog = DialogService.get_by_id(str(dialog.id))
        else:
            dialog_id = uuid.uuid4().hex
            DialogService.save(**{
                "id": dialog_id,
                "tenant_id": user.tenant_id,
                "kb_ids": [req.project_id],
                "name": f"{kb.name} Assistant",
                "description": "",
                "icon": "",
                "language": getattr(kb, "language", "English"),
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
            "message": [{"role": "assistant", "content": getattr(dialog, "prompt_config", {}).get("prologue", "Hello!")}],
        })
        ok, conv = ConversationService.get_by_id(session_id)
        return _fmt_session(conv)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/chat/sessions")
async def list_sessions(project_id: Optional[str] = None, user: AuthUser = None):  # noqa: B008
    try:
        from api.db.services.conversation_service import ConversationService
        from api.db.services.dialog_service import DialogService

        if project_id:
            dialogs = DialogService.query(kb_id=project_id, tenant_id=user.tenant_id, status="1")
        else:
            dialogs = DialogService.query(tenant_id=user.tenant_id, status="1")

        sessions = []
        for d in dialogs:
            sessions.extend(ConversationService.query(dialog_id=str(d.id)))
        return [_fmt_session(s) for s in sessions]
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/chat/sessions/{session_id}")
async def get_session(session_id: str, user: AuthUser):
    try:
        conv = _get_conv(session_id)
        return {**_fmt_session(conv), "messages": getattr(conv, "message", []) or []}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/chat/sessions/{session_id}")
async def delete_session(session_id: str, user: AuthUser):
    try:
        from api.db.services.conversation_service import ConversationService
        _get_conv(session_id)
        ConversationService.delete_by_id(session_id)
        return {"message": "Session deleted"}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


async def _stream_chat(session_id: str, message: str, user_id: str) -> AsyncGenerator[str, None]:
    try:
        from api.db.services.conversation_service import ConversationService

        ok, conv = ConversationService.get_by_id(session_id)
        if not ok or not conv:
            yield f"data: {json.dumps({'error': 'Session not found'})}\n\n"
            return

        ok, dialog = None, None
        try:
            from api.db.services.dialog_service import DialogService
            ok, dialog = DialogService.get_by_id(str(conv.dialog_id))
        except Exception:
            pass

        if not dialog:
            yield f"data: {json.dumps({'error': 'Dialog not found'})}\n\n"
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

        # Build search_config — validate rerank_id against registered providers first;
        # fall back to no reranking if the provider isn't available in this RAGFlow build.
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
        # RAGFlow async_ask yields delta pieces; the final chunk has answer="" and contains references
        async for chunk in async_ask(message, kb_ids, tenant_id, chat_llm_name=llm_id or None, search_config=search_config):
            if not isinstance(chunk, dict):
                continue
            delta = chunk.get("answer", "")
            is_final = chunk.get("final", False)
            if delta:
                # Always treat as delta piece — append and stream to client
                full_answer += delta
                yield f"data: {json.dumps({'type': 'delta', 'content': delta})}\n\n"
                await asyncio.sleep(0)
            if "reference" in chunk and chunk["reference"]:
                references = chunk["reference"]
            # final=True signals end of stream (answer="" on this chunk)
            if is_final:
                break

        messages.append({"role": "assistant", "content": full_answer, "reference": references})
        ConversationService.update_by_id(session_id, {"message": messages})
        yield f"data: {json.dumps({'type': 'done', 'content': full_answer, 'references': references})}\n\n"
        yield "data: [DONE]\n\n"

    except Exception as e:
        import traceback; traceback.print_exc()
        yield f"data: {json.dumps({'type': 'error', 'content': str(e)})}\n\n"
        yield "data: [DONE]\n\n"


@router.post("/chat/sessions/{session_id}/messages")
async def send_message(session_id: str, req: ChatRequest, user: AuthUser):
    if req.stream:
        return StreamingResponse(
            _stream_chat(session_id, req.message, user.id),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
        )
    full = ""
    refs = []
    async for event in _stream_chat(session_id, req.message, user.id):
        if event.startswith("data: ") and not event.strip().endswith("[DONE]"):
            try:
                payload = json.loads(event[6:].strip())
                if payload.get("type") == "done":
                    full = payload.get("content", "")
                    refs = payload.get("references", [])
            except json.JSONDecodeError:
                pass
    return {"answer": full, "references": refs}


@router.get("/chat/sessions/{session_id}/messages")
async def get_messages(session_id: str, user: AuthUser):
    try:
        conv = _get_conv(session_id)
        return {"session_id": session_id, "messages": getattr(conv, "message", []) or []}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
