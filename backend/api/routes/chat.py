"""
Chat sessions + SSE streaming using RAGFlow's pipeline.
A session links to one or more projects (knowledge bases) and searches across all of them.
"""
import asyncio
import json
import logging
import uuid
from typing import AsyncGenerator, List, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from api.core.config import settings
from api.core.deps import AuthUser
from api.routes.projects import _ts

router = APIRouter()

# Structured, single-line RAG pipeline logging — separate from RAGFlow's own verbose
# [HISTORY]/[HISTORY STREAMLY] dumps, so the router's decision and retrieval/rerank results are
# easy to find and grep for (search logs for "[RAG]") instead of parsing the full prompt dumps.
_rag_log = logging.getLogger("lt_rag_pipeline")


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


_INTENT_ROUTER_PROMPT = (
    "You are the first-pass reasoning step of a document Q&A (RAG) assistant, running BEFORE retrieval. "
    "Analyze the user's message and prepare it for the retrieval pipeline. "
    "Respond with ONLY a single-line JSON object — no markdown, no explanation, no code fences.\n\n"
    "Step 1 — is this a greeting?\n"
    'Set "is_greeting": true ONLY if the message is purely social small talk with no request for document '
    "information at all — greetings (hi, hello, good morning/afternoon/evening), politeness (how are you, "
    "thank you, please, sorry), farewells (bye, see you), or similar conversational filler, with nothing else "
    "in the message. A message that mixes a greeting with a real question (e.g. \"Hi, what does chapter 2 "
    "cover?\") is NOT a greeting — set this to false and handle the real question instead. "
    'If true, also produce a short, warm, professional "reply" in the same language/tone as the user, '
    "introducing yourself as the L&T Files Assistant when appropriate and inviting them to ask about their "
    "project documents. Leave every other field empty/false when this is true.\n\n"
    "Step 2 — if not a greeting, prepare the retrieval query.\n"
    'Write "retrieval_query": the best version of the user\'s message to search the knowledge base with. '
    "Most of the time this should be the user's message almost unchanged. Only rewrite it when doing so "
    "would clearly help retrieval — e.g. resolving a pronoun using the recent conversation, spelling out an "
    "abbreviation, or making an implicit ask explicit. "
    "CRITICAL: never change what the user is actually asking for, never introduce a different meaning, and "
    "never resolve a word to a different sense than the user intended — many words are ambiguous (e.g. "
    '"progress" as a construction-schedule metric vs. general improvement, "plant" as machinery vs. a facility '
    "vs. vegetation), so when uncertain, keep the user's original wording rather than guessing a specific "
    "interpretation. When no rewrite is needed, set this to the user's message unchanged.\n\n"
    "Step 3 — does this need broad coverage of the data?\n"
    'Set "needs_broad_context": true if answering correctly requires drawing from MANY or ALL parts of the '
    "knowledge base rather than one narrow passage — this includes: summary/overview requests (\"summarize "
    'the file", "what is this about", "what documents are uploaded"), and comparison/ranking/counting/'
    'exhaustive-listing requests over many records ("who has the highest/lowest X", "list all Y", "how many '
    'Z", "which item has the most", top-N rankings) — common for spreadsheet/table-style data where each row '
    "is a separate record. Set to false for a normal question answerable from one or a few specific "
    "passages.\n\n"
    'Output format: {"is_greeting": true|false, "reply": "<only when is_greeting is true, else empty string>", '
    '"retrieval_query": "<the query to search with, empty when is_greeting is true>", '
    '"needs_broad_context": true|false}'
)


async def _classify_intent(message: str, tenant_id: str, llm_id: str | None) -> dict:
    """First-pass reasoning step, run before retrieval. Decides whether to short-circuit with a
    direct reply (greetings), and otherwise prepares the query that goes into the unchanged RAG
    pipeline: an optional meaning-preserving expansion/rewrite for retrieval, plus a flag for
    whether this request needs broad coverage of the knowledge base (summary/overview or
    comparison/ranking/listing across many records) rather than one narrow passage. Never touches
    the final-answer LLM call or its prompt."""
    fallback = {"is_greeting": False, "reply": "", "retrieval_query": message, "needs_broad_context": False}
    try:
        from api.db.services.llm_service import LLMBundle
        from api.db.joint_services.tenant_model_service import get_model_config_from_provider_instance
        from common.constants import LLMType

        model_config = get_model_config_from_provider_instance(tenant_id, LLMType.CHAT, llm_id or None)
        router_mdl = LLMBundle(tenant_id, model_config)
        txt = await router_mdl.async_chat(_INTENT_ROUTER_PROMPT, [{"role": "user", "content": message}], {"temperature": 0.0})
        txt = (txt or "").strip()
        start, end = txt.find("{"), txt.rfind("}")
        if start == -1 or end == -1:
            return fallback
        parsed = json.loads(txt[start:end + 1])
        is_greeting = bool(parsed.get("is_greeting"))
        retrieval_query = str(parsed.get("retrieval_query") or "").strip() or message
        needs_broad_context = bool(parsed.get("needs_broad_context"))
        return {
            "is_greeting": is_greeting,
            "reply": str(parsed.get("reply") or ""),
            "retrieval_query": retrieval_query,
            "needs_broad_context": needs_broad_context,
        }
    except Exception:
        import logging
        logging.getLogger(__name__).warning("Intent routing failed, defaulting to plain document_query", exc_info=True)
        return fallback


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

        # First-pass reasoning step, run before retrieval: an LLM analyzes the message and
        # decides (a) whether it's pure small talk that should skip RAG entirely, and if not,
        # (b) the best query to hand to the RAG pipeline (a meaning-preserving expansion of the
        # user's message, never a different question), and (c) whether this request needs broad
        # coverage of the knowledge base. Everything after this point — embeddings, hybrid
        # search, reranking, and the final-answer LLM/prompt — is the same unchanged RAG pipeline
        # for every non-greeting request.
        intent = await _classify_intent(message, tenant_id, llm_id or None)

        _rag_log.info(
            "[RAG] router session=%s is_greeting=%s needs_broad_context=%s original_query=%r%s",
            session_id, intent["is_greeting"], intent["needs_broad_context"], message,
            "" if intent["is_greeting"] or intent["retrieval_query"] == message
            else f" rewritten_query={intent['retrieval_query']!r}",
        )

        if intent["is_greeting"] and intent["reply"].strip():
            reply = intent["reply"].strip()
            yield f"data: {json.dumps({'type': 'delta', 'content': reply})}\n\n"
            messages.append({"role": "assistant", "content": reply, "reference": {}})
            ConversationService.update_by_id(session_id, {"message": messages})
            yield f"data: {json.dumps({'type': 'done', 'answer': reply, 'references': _fmt_references({})})}\n\n"
            yield "data: [DONE]\n\n"
            return

        retrieval_query = intent["retrieval_query"]

        base_similarity_threshold = getattr(dialog, "similarity_threshold", 0.2)
        base_top_k = getattr(dialog, "top_n", 10)
        base_vector_weight = getattr(dialog, "vector_similarity_weight", 0.5)
        # The retrieval engine (rag/nlp/search.py) only ever returns up to `page_size` chunks —
        # 12 by default — no matter how large the knowledge base is. That hard cap is fine for a
        # single-fact lookup, but it silently truncates anything that needs to see many/most rows
        # at once (a full table summary, or a comparison/ranking/"list all" question over
        # spreadsheet-style data). We widen it here, per-request, only when the router flagged
        # broad coverage as necessary.
        if intent["needs_broad_context"]:
            # Overview/summary and aggregate/ranking questions ("tell me the summary", "who has
            # the highest X", "list all Y") rarely share strong vocabulary or semantic similarity
            # with any single chunk, so the normal similarity_threshold filters retrieval down to
            # zero results — which is exactly why these questions used to get "not covered". The
            # retrieval engine treats similarity_threshold as a no-op whenever
            # vector_similarity_weight <= 0, and instead returns its top-ranked chunks
            # unconditionally. Setting vector_similarity_weight to 0 here (only for this request)
            # reliably pulls a much larger, representative slice of real chunks for the unchanged
            # final-answer prompt to work from, instead of returning nothing.
            similarity_threshold = 0.0
            vector_similarity_weight = 0.0
            top_k = max(base_top_k, 60)
            page_size = 60
        else:
            similarity_threshold = base_similarity_threshold
            vector_similarity_weight = base_vector_weight
            top_k = base_top_k
            page_size = 12

        search_config = {
            "top_k": top_k,
            "page_size": page_size,
            "similarity_threshold": similarity_threshold,
            "vector_similarity_weight": vector_similarity_weight,
            "rerank_id": rerank_id,
            "chat_id": llm_id or None,
            "kb_ids": kb_ids,
        }

        full_answer = ""
        references = []
        async for chunk in async_ask(retrieval_query, kb_ids, tenant_id, chat_llm_name=llm_id or None, search_config=search_config):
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

        # Log what retrieval + reranking actually returned — before any later suppression of
        # "sources" for declined answers — so the real chunks and their fused/vector/term scores
        # are visible regardless of what ends up shown to the user. By the time we receive it
        # here, dialog_service.py's decorate_answer has already run chunks_format() on it, so
        # fields are: content, document_id, document_name, similarity (fused score after
        # reranking), vector_similarity, term_similarity (rag/prompts/generator.py:chunks_format).
        raw_chunks = references.get("chunks", []) if isinstance(references, dict) else []
        _rag_log.info(
            "[RAG] retrieval session=%s chunk_count=%d top_chunks=%s",
            session_id, len(raw_chunks),
            [
                {
                    "doc": c.get("document_name", ""),
                    "similarity": round(float(c.get("similarity") or 0), 4),
                    "vector_similarity": round(float(c.get("vector_similarity") or 0), 4),
                    "term_similarity": round(float(c.get("term_similarity") or 0), 4),
                    "preview": (c.get("content") or "")[:80],
                }
                for c in sorted(raw_chunks, key=lambda c: float(c.get("similarity") or 0), reverse=True)[:10]
            ],
        )

        # The final-answer LLM inserts literal "[ID:n]" markers only next to sentences it
        # actually grounded in a retrieved chunk (rag/nlp/search.py: insert_citations). For a
        # genuine document_query answer with zero such markers, the model didn't really use any
        # retrieved content (e.g. it politely declined because nothing relevant was found) —
        # yet the underlying pipeline still attaches whatever weakly-matching chunks were
        # retrieved as "sources" (a fallback in dialog_service.py's decorate_answer). That
        # mismatch is what caused sources to appear under a "not covered" style answer. We
        # detect that mismatch here, using the model's own citation signal rather than
        # matching any specific wording, and drop the sources in that case. Broad/summary and
        # aggregate answers are exempt: they legitimately synthesize/compute across many chunks
        # and often paraphrase rather than quote, so they naturally carry fewer/no citation
        # markers even when genuinely grounded in the retrieved content.
        if not intent["needs_broad_context"] and "[ID:" not in full_answer:
            references = {}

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
