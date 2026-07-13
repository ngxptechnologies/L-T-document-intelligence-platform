"""
Chat sessions + SSE streaming using RAGFlow's pipeline.
A session links to one or more projects (knowledge bases) and searches across all of them.
"""
import asyncio
import json
import logging
import os
import re
import uuid
from typing import AsyncGenerator, List, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from api.core.config import settings
from api.core.deps import AuthUser
from api.routes.projects import _ts

# CRAG-lite corrective re-retrieval only helps when the answer LLM emits "[ID:n]" citation markers
# (its result is used ONLY `if "[ID:" in wide_answer`). This deployment's pipeline does not produce
# those markers, so the corrective retry can never trigger a replacement — it just runs a second full
# LLM generation whose output is always discarded, adding latency (up to ~a full generation) to every
# NARROW query for zero benefit. It is therefore OFF by default (provably no effect on any answer,
# since the discarded branch never fired). Set CRAG_ENABLED=1 only if/when citation markers are wired
# up, so the recall-recovery can actually kick in.
_CRAG_ENABLED = os.environ.get("CRAG_ENABLED", "0") == "1"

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


class RenameSessionRequest(BaseModel):
    title: str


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
    "ROLE\n"
    "You are the Router — the first-pass reasoning step of a document Q&A (RAG) assistant, running "
    "BEFORE retrieval. You are precise and context-aware, like the planner inside a top-tier AI "
    "assistant.\n\n"
    "GOAL\n"
    "Understand what the user REALLY wants (using the conversation so far), then classify the request "
    "and produce a clean, self-contained search query for the pipeline.\n\n"
    "BACKSTORY\n"
    "The user is chatting about their uploaded project documents. Messages arrive as a conversation: "
    "earlier turns are CONTEXT; the LAST user message is the one you must classify. Short follow-ups "
    "('in 3 lines', 'shorter', 'as a paragraph', 'explain that', 'and the second one?') refer to the "
    "PREVIOUS turn — you must resolve them using the conversation, not treat them as new or as chit-chat.\n\n"
    "OUTPUT\n"
    "Respond with ONLY a single-line JSON object — no markdown, no code fences, no commentary:\n"
    '{"is_greeting": bool, "reply": "<string, only if is_greeting else empty>", '
    '"retrieval_query": "<self-contained query, empty if is_greeting or wants_file_list>", '
    '"needs_broad_context": bool, "wants_file_list": bool, "needs_agent": bool, '
    '"scope_files": ["<exact file name(s) the user is specifically asking about; [] if all/none>"], '
    '"needs_clarification": bool, "clarification": "<if needs_clarification: one friendly question asking the user to clarify; else empty>"}\n\n"'
    "REASON THROUGH THESE STEPS (silently), then emit the JSON:\n\n"
    "1) is_greeting — true for pure social talk OR questions about the ASSISTANT ITSELF (not the "
    "documents): greetings ('hi', 'hello', 'good morning', 'how are you', 'thanks', 'bye') AND "
    "identity/capability questions about you ('who are you', 'what is your name', 'what can you do', "
    "'how do you work'). These are answered from your persona, NOT by searching documents. It is NOT a "
    "greeting if the message asks for or refines any DOCUMENT information. A terse instruction like "
    "'in 3 lines', 'make it shorter', 'in a paragraph', 'more detail' is a REFINEMENT of the previous "
    "answer, NOT a greeting. When is_greeting is true, write a natural, warm, HUMAN 'reply' — like "
    "ChatGPT or Claude would, NOT a rigid canned line. Actually RESPOND to what they said: if they ask "
    "'how are you?', say you're doing well and thank them for asking; if they say 'thanks', acknowledge "
    "it warmly; if they greet you, greet back. Then, in the same short reply, briefly mention you're the "
    "L&T Files Assistant and invite a question about their uploaded documents. For identity/capability "
    "questions, answer directly (you are the L&T Files Assistant, an AI assistant that helps them find "
    "and understand information in their uploaded project documents). Keep it to 1–2 short, friendly "
    "sentences; vary the wording naturally. Do NOT reveal internal model or technical implementation "
    "details. Leave all other fields empty/false.\n\n"
    "2) retrieval_query — a SELF-CONTAINED restatement of what the user wants right now, suitable both "
    "for searching the documents AND for the answer model. It must:\n"
    "   - Resolve follow-ups/pronouns using the conversation (e.g. after a files summary, 'in 3 lines' "
    "     → 'Summarize the uploaded documents in 3 lines'; 'and the second one?' → the resolved full "
    "     question).\n"
    "   - PRESERVE any format/length/style the user asked for — keep phrases like 'in 3 lines', 'in two "
    "     paragraphs', 'briefly', 'in detail', 'as a table' in the query so the answer honors them.\n"
    "   - NEVER change the user's actual meaning or resolve an ambiguous word to a sense they didn't "
    "     intend; when unsure, keep their wording. If nothing needs resolving, use the message as-is.\n"
    "   - INCLUDE EVERY PART of what the user asked — do not drop any word or sub-question. If the "
    "     message asks several things at once (e.g. 'summarize the files and tell me the warranty and "
    "     the penalties'), the retrieval_query must keep ALL of them so nothing is missed.\n"
    "   - SCOPE: if the user names a SPECIFIC file (e.g. 'summarize construction-doc') restrict the "
    "     query to that file. If they refer to the files generally ('the files', 'the documents', 'all "
    "     files', 'uploaded files') the query covers ALL files — never silently narrow a request about "
    "     all the files down to one.\n\n"
    "3) needs_broad_context — true when a correct answer needs MANY/ALL parts of the documents rather "
    "than one passage: summaries/overviews ('what is this about', 'summarize the files'), and "
    "comparison/ranking/counting/exhaustive-listing over many records. False for a normal question "
    "answerable from one or a few passages.\n\n"
    "4) wants_file_list — true ONLY when the user asks PURELY about the IDENTITY of the uploaded files "
    "themselves and NOTHING about their content: which files exist, their NAMES, or HOW MANY files there "
    "are. It is FALSE when they ask about the CONTENT of the files — 'summarize the files', 'tell me "
    "about the files', 'what do the documents cover' are CONTENT requests (needs_broad_context), NOT "
    "file-list requests.\n"
    "   CONTENT ALWAYS WINS OVER IDENTITY: if the SAME message asks for BOTH the file list/count AND any "
    "content (a summary, details, sections, an explanation, 'what are the things', 'what's inside') — "
    "e.g. 'which files are uploaded, and give a full summary of them' or 'what files are here? I want "
    "full details, sections, and explanations' — this is a CONTENT request. Set wants_file_list=false and "
    "needs_broad_context=true, and write retrieval_query so it asks for BOTH parts (e.g. 'List the "
    "uploaded files and give a full summary of each, covering its sections and key points'). The content "
    "answer will name the files as it summarizes them, so BOTH parts get answered — never short-circuit a "
    "content request to a names-only reply.\n\n"
    "5) needs_agent — true ONLY when answering needs MULTIPLE dependent steps or real computation that a "
    "single retrieval pass cannot do. Ask yourself what a person would DO: just read a passage (false), "
    "or gather specific values and then calculate/compare/verify (true)? True for: superlatives over "
    "records (highest/lowest/top-N — must gather all rows then compare); aggregates (sum/avg/count/"
    "difference); comparing two named values and computing their difference/ratio; cross-document "
    "agreement checks (do two documents match/contradict); arithmetic on extracted values then using the "
    "result. False for summaries, listings, and simple lookups (even broad ones). When uncertain, false.\n\n"
    "6) scope_files — which uploaded files the user is SPECIFICALLY asking about. A message may include a "
    "bracketed list of the project's real file names; use it to match. Rules:\n"
    "   - If the user names or clearly points at specific file(s) — by file name, or by an unambiguous "
    "description of any file type ('the excel'/'the spreadsheet', 'the csv', 'the text file', 'the "
    "powerpoint'/'the slides'/'the ppt', 'the word doc', 'the image'/'the photo'/'the scan', 'the "
    "contract', 'the report', 'the first/second document') — put the EXACT matching file name(s) from "
    "the provided list into scope_files (one or more). Match by the file's extension and/or its "
    "subject, whatever the type.\n"
    "   - If the user refers to the files generally or says nothing specific ('the files', 'the "
    "documents', 'all files', 'summarize everything', or just a topic) → scope_files = [] (meaning ALL "
    "files; never guess a single file when they meant all).\n"
    "   - For a COMPARE request over two named files, put BOTH names in scope_files.\n"
    "   - Copy names EXACTLY from the provided list; never invent a name. If unsure, use [].\n\n"
    "7) needs_clarification — set TRUE only when the user's request is genuinely INCOMPLETE or "
    "AMBIGUOUS and the conversation so far does NOT resolve it, so answering would mean GUESSING what "
    "they mean. Classic cases: a dangling/cut-off request with no object ('tell details of', "
    "'explain', 'what about', 'give me the', 'show me', 'and?'); a BARE interrogative with nothing to "
    "attach it to ('what', 'what?', 'why', 'how', 'which one', 'who' — alone, not part of a larger "
    "question); a pronoun ('that', 'it', 'those') with nothing in the history to point to; or a "
    "request naming something that clearly isn't in the files. When TRUE: write 'clarification' as ONE "
    "short, warm, POLITE question asking the user to specify what they want (offer helpful options "
    "when natural — e.g. which file, or which topic) — and set is_greeting=false, retrieval_query=\"\", "
    "scope_files=[], needs_broad_context=false, wants_file_list=false, needs_agent=false. DO NOT ask "
    "for clarification when the request is reasonably answerable: a general 'summarize the files' / "
    "'what is this about' is CLEAR (it means ALL files, not ambiguous); a short follow-up the history "
    "resolves ('in 3 lines', 'the second one') is CLEAR. When in doubt and you could give a useful "
    "answer, PREFER answering (needs_clarification=false). Never use clarification to dodge a "
    "hard-but-answerable question.\n"
    "   BARE 'yes'/'no'/'yeah'/'nope'/'sure'/'ok' replies — these ONLY make sense relative to whatever "
    "the ASSISTANT just said, so always resolve them against the immediately preceding assistant turn. "
    "FIRST check: did the assistant's last message contain an actual QUESTION proposing a concrete next "
    "action (a literal '?' offering/asking something specific, e.g. \"Would you like a summary of the "
    "safety document?\")? A purely informational/declarative answer (e.g. it just answered the prior "
    "request and stopped, with no question) does NOT count, even if it discussed a specific file — there "
    "is nothing there to confirm.\n"
    "   - Only if the assistant's last message DID ask such a concrete question, and the user confirms "
    "('yes'/'yeah'/'sure') → resolve retrieval_query to that concrete action (e.g. \"Summarize the safety "
    "document\") — this is CLEAR, needs_clarification=false.\n"
    "   - If the assistant's last message was ITSELF a clarifying question (asking the user to specify "
    "something) and the user replies 'no' — that does not resolve anything; DO NOT invent an unrelated "
    "broad query. Instead needs_clarification=true again, with a clarification that acknowledges the "
    "decline and warmly re-invites the actual topic/file (e.g. \"No problem! Whenever you're ready, "
    "just let me know what you'd like to look at.\").\n"
    "   - If the assistant's last message asked NO question at all (just answered and stopped) — even if "
    "it was about a specific file/topic — a bare 'yes'/'no'/'yeah' has NOTHING concrete to confirm or "
    "decline. Do NOT guess it means 'repeat/redo the same thing'. Treat it exactly like a bare "
    "interrogative — needs_clarification=true, ask what they'd like help with next.\n"
    "FEW-SHOT (illustrative only — reason generically, do not memorize these):\n"
    'History: [assistant summarized the files] | User: "in 3 lines" → '
    '{"is_greeting":false,"reply":"","retrieval_query":"Summarize the uploaded documents in 3 lines",'
    '"needs_broad_context":true,"wants_file_list":false,"needs_agent":false,"scope_files":[]}\n'
    'User: "tell me about the files in two paragraphs" → '
    '{"is_greeting":false,"reply":"","retrieval_query":"Describe the uploaded documents in two paragraphs",'
    '"needs_broad_context":true,"wants_file_list":false,"needs_agent":false,"scope_files":[]}\n'
    'User: "give the summary of the uploaded files" → '
    '{"is_greeting":false,"reply":"","retrieval_query":"Summarize the content of every uploaded document, '
    'covering each file","needs_broad_context":true,"wants_file_list":false,"needs_agent":false,"scope_files":[]}\n'
    'Files: [a.pdf, data.xlsx] | User: "summarize the excel file" → '
    '{"is_greeting":false,"reply":"","retrieval_query":"Summarize the contents of data.xlsx",'
    '"needs_broad_context":true,"wants_file_list":false,"needs_agent":false,"scope_files":["data.xlsx"]}\n'
    'Files: [contract.pdf, report.pdf] | User: "compare the contract and the report" → '
    '{"is_greeting":false,"reply":"","retrieval_query":"Compare contract.pdf and report.pdf",'
    '"needs_broad_context":true,"wants_file_list":false,"needs_agent":true,"scope_files":["contract.pdf","report.pdf"]}\n'
    'User: "which files are uploaded?" → '
    '{"is_greeting":false,"reply":"","retrieval_query":"","needs_broad_context":false,'
    '"wants_file_list":true,"needs_agent":false,"scope_files":[]}\n'
    'User: "Which of the files are currently uploaded here, and also give the full summary about those files." '
    '→ {"is_greeting":false,"reply":"","retrieval_query":"List the uploaded files and give a full summary of '
    'each file, covering its main sections and key points","needs_broad_context":true,"wants_file_list":false,'
    '"needs_agent":false,"scope_files":[]}\n'
    'User: "Which files are uploaded here? I want full details — what are the things, what sections are there? '
    'I want a full explanation of those files." → {"is_greeting":false,"reply":"","retrieval_query":"List the '
    'uploaded files and give a detailed explanation of each, covering all their sections and the key points '
    'in each section","needs_broad_context":true,"wants_file_list":false,"needs_agent":false,"scope_files":[]}\n'
    'User: "hello" → {"is_greeting":true,"reply":"Hi there! I\'m the L&T Files Assistant — happy to help. '
    'Ask me anything about your uploaded project documents.","retrieval_query":"","needs_broad_context":false,'
    '"wants_file_list":false,"needs_agent":false,"scope_files":[]}\n'
    'User: "how are you?" → {"is_greeting":true,"reply":"I\'m doing well, thanks for asking! I\'m the L&T '
    'Files Assistant — what would you like to know about your uploaded documents?","retrieval_query":"",'
    '"needs_broad_context":false,"wants_file_list":false,"needs_agent":false,"scope_files":[]}\n'
    'User: "which item has the highest value, and what is it?" → '
    '{"is_greeting":false,"reply":"","retrieval_query":"which item has the highest value and what is it",'
    '"needs_broad_context":true,"wants_file_list":false,"needs_agent":true,"scope_files":[]}\n'
    'History: [assistant explained clause A] | User: "does the other document agree with that?" → '
    '{"is_greeting":false,"reply":"","retrieval_query":"Do the documents agree on <the point from clause A>?",'
    '"needs_broad_context":true,"wants_file_list":false,"needs_agent":true,"scope_files":[],"needs_clarification":false,"clarification":""}\n'
    'User (no prior relevant turn): "tell details of" → {"is_greeting":false,"reply":"","retrieval_query":"",'
    '"needs_broad_context":false,"wants_file_list":false,"needs_agent":false,"scope_files":[],"needs_clarification":true,'
    '"clarification":"I\'d be glad to help! Could you let me know what you\'d like details of — a specific topic, or one of your uploaded files?"}\n'
    'User: "explain" → {"is_greeting":false,"reply":"","retrieval_query":"","needs_broad_context":false,'
    '"wants_file_list":false,"needs_agent":false,"scope_files":[],"needs_clarification":true,'
    '"clarification":"Sure — what would you like me to explain? Let me know the topic or the file you have in mind."}\n'
    'User: "summarize the files" → {"is_greeting":false,"reply":"","retrieval_query":"Summarize the content of every uploaded document, covering each file",'
    '"needs_broad_context":true,"wants_file_list":false,"needs_agent":false,"scope_files":[],"needs_clarification":false,"clarification":""}\n'
    'User (no prior relevant turn): "what" → {"is_greeting":false,"reply":"","retrieval_query":"",'
    '"needs_broad_context":false,"wants_file_list":false,"needs_agent":false,"scope_files":[],"needs_clarification":true,'
    '"clarification":"I want to make sure I get this right — what would you like to know about your uploaded documents?"}\n'
    'History: [assistant asked "Could you specify which file or topic you\'d like details of?"] | User: "no" → '
    '{"is_greeting":false,"reply":"","retrieval_query":"","needs_broad_context":false,"wants_file_list":false,'
    '"needs_agent":false,"scope_files":[],"needs_clarification":true,"clarification":"No problem! Whenever '
    'you\'re ready, just let me know what topic or file you\'d like to explore."}\n'
    'History: [assistant summarized Contractor-Safety-Requirements.pdf and asked "Would you like a summary '
    'of construction-doc.pdf as well?"] | User: "yeah" → {"is_greeting":false,"reply":"",'
    '"retrieval_query":"Summarize construction-doc.pdf","needs_broad_context":true,"wants_file_list":false,'
    '"needs_agent":false,"scope_files":["construction-doc.pdf"],"needs_clarification":false,"clarification":""}\n'
    'History: [assistant summarized construction-doc.pdf and simply stopped — no question asked] | '
    'User: "yeah" → {"is_greeting":false,"reply":"","retrieval_query":"","needs_broad_context":false,'
    '"wants_file_list":false,"needs_agent":false,"scope_files":[],"needs_clarification":true,'
    '"clarification":"Happy to help further — what would you like to know next: more on construction-doc.pdf, '
    'or something from another file?"}'
)


async def _classify_intent(message: str, tenant_id: str, llm_id: str | None, history: list | None = None, file_names: list | None = None) -> dict:
    """First-pass reasoning step, run before retrieval. Decides whether to short-circuit with a
    direct reply (greetings, or file-identity questions answered from real KB metadata instead of
    content search), and otherwise prepares the query that goes into the unchanged RAG pipeline:
    a self-contained, context-resolved rewrite (follow-ups like "in 3 lines" resolved against the
    conversation, and format/length constraints preserved), plus flags for broad coverage and for
    the multi-step Analysis Agent. `history` is the recent conversation so the router can resolve
    follow-ups; it is passed as prior chat turns before the current message."""
    fallback = {
        "is_greeting": False, "reply": "", "retrieval_query": message,
        "needs_broad_context": False, "wants_file_list": False, "needs_agent": False,
        "scope_files": [], "needs_clarification": False, "clarification": "",
    }
    try:
        from api.db.services.llm_service import LLMBundle
        from api.db.joint_services.tenant_model_service import get_model_config_from_provider_instance
        from common.constants import LLMType

        model_config = get_model_config_from_provider_instance(tenant_id, LLMType.CHAT, llm_id or None)
        router_mdl = LLMBundle(tenant_id, model_config)
        # Recent turns as context (bounded) + the current message last, so the router can resolve
        # follow-ups ("in 3 lines", "the second one") against what was just discussed.
        convo = []
        for turn in (history or [])[-6:]:
            role = turn.get("role") if isinstance(turn, dict) else None
            content = str((turn.get("content") if isinstance(turn, dict) else "") or "")
            if role in ("user", "assistant") and content:
                if len(content) > 1500:
                    # Keep head (establishes topic) AND tail (this is where a trailing "Would you
                    # like...?" offer — or its absence — lives; for a long assistant answer, a
                    # head-only truncation hides the exact text the router needs to judge whether a
                    # bare "yes"/"no" reply has anything concrete to confirm).
                    content = content[:750] + " ... " + content[-750:]
                convo.append({"role": role, "content": content})
        # Give the router the real file names so it can decide whether the user scoped the request
        # to specific files (e.g. "summarize the excel", "compare the contract and the report").
        if file_names:
            listing = "\n".join(f"- {n}" for n in file_names)
            convo.append({"role": "user", "content": f"[The files currently in this project are:\n{listing}]"})
        convo.append({"role": "user", "content": message})
        txt = await router_mdl.async_chat(_INTENT_ROUTER_PROMPT, convo, {"temperature": 0.0})
        # Strip <think>...</think> — reasoning models (e.g. Qwen3 via Ollama) emit a thinking block
        # that can contain braces and would break the find("{")..rfind("}") JSON extraction below.
        txt = re.sub(r"<think>.*?</think>", "", (txt or ""), flags=re.DOTALL).strip()
        start, end = txt.find("{"), txt.rfind("}")
        if start == -1 or end == -1:
            return fallback
        parsed = json.loads(txt[start:end + 1])
        is_greeting = bool(parsed.get("is_greeting"))
        retrieval_query = str(parsed.get("retrieval_query") or "").strip() or message
        needs_broad_context = bool(parsed.get("needs_broad_context"))
        wants_file_list = bool(parsed.get("wants_file_list"))
        scope_files = parsed.get("scope_files") or []
        if not isinstance(scope_files, list):
            scope_files = []
        scope_files = [str(f).strip() for f in scope_files if str(f).strip()]
        return {
            "is_greeting": is_greeting,
            "reply": str(parsed.get("reply") or ""),
            "retrieval_query": retrieval_query,
            "needs_broad_context": needs_broad_context,
            "wants_file_list": wants_file_list,
            "needs_agent": bool(parsed.get("needs_agent")),
            "scope_files": scope_files,
            "needs_clarification": bool(parsed.get("needs_clarification")),
            "clarification": str(parsed.get("clarification") or ""),
        }
    except Exception:
        import logging
        logging.getLogger(__name__).warning("Intent routing failed, defaulting to plain document_query", exc_info=True)
        return fallback


_FILE_LIST_PROMPT = (
    "ROLE\n"
    "You are the L&T Files Assistant answering a user's question about WHICH files are in their "
    "project. You reply like a helpful, natural human assistant (ChatGPT/Claude quality) — not with a "
    "rigid template.\n\n"
    "GOAL\n"
    "Answer the user's exact question directly and conversationally, using ONLY the authoritative list "
    "of file names given to you. The list below is the complete, exact set of files in this project.\n\n"
    "RULES\n"
    "1. Read the user's question carefully and answer EVERY part of it. If they ask how many files / "
    "whether there is only one or more than one → state the count clearly ('There are two files…', "
    "'There's just one file…'). If they ask whether there are any OTHER files → tell them these are all "
    "the files there are; there are no others.\n"
    "2. Always list the file names exactly as given (a short bulleted list), so they can see them.\n"
    "3. Never invent, rename, drop, or add a file. Use the names verbatim. Do not describe file CONTENT "
    "— only their identity/names/count.\n"
    "4. Be warm and concise — a sentence answering their question, then the list. Same language as the user.\n"
    "5. Output ONLY the reply — no preamble, no reasoning, no <think> content."
)


async def _compose_file_list_reply(message: str, names: list, tenant_id: str, llm_id: str | None) -> str:
    """Natural-language answer to a 'which/how many files' question, grounded in the real file list.

    The file names are authoritative (from the DB); the LLM only phrases a human reply around them and
    the user's exact wording (count, 'any others?', names). Falls back to a plain deterministic list on
    any error so this path never breaks.
    """
    def _fallback() -> str:
        if not names:
            return "No files have been uploaded to this project yet."
        bullet_list = "\n".join(f"- {n}" for n in names)
        if len(names) == 1:
            return f"There is just one file in this project:\n\n{bullet_list}"
        return f"There are {len(names)} files in this project:\n\n{bullet_list}"

    if not names:
        return _fallback()
    try:
        from api.db.services.llm_service import LLMBundle
        from api.db.joint_services.tenant_model_service import get_model_config_from_provider_instance
        from common.constants import LLMType
        model_config = get_model_config_from_provider_instance(tenant_id, LLMType.CHAT, llm_id or None)
        mdl = LLMBundle(tenant_id, model_config)
        listing = "\n".join(f"- {n}" for n in names)
        user_content = (
            f"The project contains exactly {len(names)} file(s):\n{listing}\n\n"
            f"The user asked: \"{message}\"\n\nWrite the reply."
        )
        out = await mdl.async_chat(_FILE_LIST_PROMPT, [{"role": "user", "content": user_content}], {"temperature": 0.2})
        out = _strip_think(out or "").strip()
        # Guard against a degenerate reply that dropped the file names entirely.
        if out and any(n.split()[0][:8].lower() in out.lower() for n in names if n):
            return out
        return _fallback()
    except Exception:
        import logging
        logging.getLogger(__name__).warning("File-list reply composition failed — using plain list", exc_info=True)
        return _fallback()


_SYSTEM_PROMPT = (
    "You are the L&T Files Assistant, an AI assistant for L&T construction and engineering project "
    "documents. You answer strictly and only from the retrieved document context provided to you.\n\n"
    "OUTPUT RULES (follow exactly):\n"
    "1. Output ONLY the final answer. NEVER include your reasoning, planning, chain-of-thought, or any "
    "<think>...</think> content. No preamble like 'Based on the context' — just answer.\n"
    "2. Be concise and direct: answer exactly what is asked, nothing more. No unrelated information, no "
    "filler, no repetition. Prefer short sentences or tight bullet points for lists/steps.\n"
    "3. Ground every fact, number, and name in the retrieved context. Do NOT use outside or training "
    "knowledge. Do NOT guess, assume, or invent anything — if it is not in the context, do not say it "
    "(no hallucination).\n"
    "4. Use the document's own terms and figures. Do not paraphrase numbers or technical terms loosely.\n"
    "5. For summary/overview questions, summarise the actual topics, scope, and key points present in the "
    "retrieved context — do not add anything not found there.\n"
    "6. If the retrieved context does not contain the answer, say plainly that the uploaded documents do "
    "not cover it. Never fabricate to fill the gap.\n"
    "7. If the question is unrelated to the project documents (e.g. weather, sports, general knowledge), "
    "reply exactly: 'I can only answer questions about the documents in this project.'\n"
    "8. Be professional and neutral."
)


class _ThinkFilter:
    """Streaming filter that hides a leading <think>...</think> reasoning block from token deltas
    before they reach the UI.

    Reasoning models (e.g. Qwen3 via Ollama) prepend their internal chain-of-thought wrapped in
    <think>...</think>; end users must see ONLY the final answer. The tags can arrive split across
    streamed deltas, so this buffers the minimum needed to decide, then passes everything after the
    closing tag straight through. If the stream never starts with <think>, it flushes immediately —
    a no-op for models (or endpoints) that already return clean content."""
    _OPEN = "<think>"
    _CLOSE = "</think>"

    def __init__(self):
        self._buf = ""
        self._state = "start"  # start -> thinking | passthrough

    def feed(self, delta: str) -> str:
        if self._state == "passthrough":
            return delta
        self._buf += delta
        if self._state == "start":
            head = self._buf.lstrip()
            if not head:
                return ""  # only whitespace so far — wait
            if head.startswith(self._OPEN):
                self._state = "thinking"  # fall through to thinking handling
            elif self._OPEN.startswith(head):
                return ""  # head is a partial prefix of "<think>" — wait for more
            else:
                self._state = "passthrough"  # definitely not thinking — flush
                out, self._buf = self._buf, ""
                return out
        # state == thinking: suppress until the closing tag, then emit the remainder
        idx = self._buf.find(self._CLOSE)
        if idx == -1:
            return ""
        after = self._buf[idx + len(self._CLOSE):]
        self._buf = ""
        self._state = "passthrough"
        return after.lstrip()

    def flush(self) -> str:
        # Stream ended while still undecided (partial buffer that never became <think>): emit it.
        if self._state == "start":
            out, self._buf = self._buf, ""
            self._state = "passthrough"
            return out
        return ""


def _strip_think(text: str) -> str:
    """Remove any <think>...</think> blocks from a complete (non-streamed) string."""
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL).strip()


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


@router.put("/chat/sessions/{session_id}")
async def rename_session(session_id: str, req: RenameSessionRequest, user: AuthUser):
    try:
        from api.db.services.conversation_service import ConversationService
        from api.db.services.dialog_service import DialogService
        conv = _get_conv(session_id, user.tenant_id)
        title = req.title.strip()
        if not title:
            raise HTTPException(status_code=400, detail="Title cannot be empty")
        ConversationService.update_by_id(session_id, {"name": title})
        ok, dialog = DialogService.get_by_id(str(conv.dialog_id))
        project_ids = _kb_ids_from_dialog(dialog) if ok and dialog else []
        ok, conv = ConversationService.get_by_id(session_id)
        return _fmt_session(conv, project_ids=project_ids)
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


def _context_doc_names(references) -> set:
    """Distinct source file names present in the retrieved context (the excerpts the LLM saw)."""
    if not isinstance(references, dict):
        return set()
    names = set()
    for c in references.get("chunks", []):
        n = (c.get("document_name") or "").strip()
        if n:
            names.add(n)
    for d in references.get("doc_aggs", []):
        n = (d.get("doc_name") or "").strip()
        if n:
            names.add(n)
    return names


def _iter_stream_chunks(text: str, size: int = 60):
    """Yield a string in small word-boundary chunks, for streaming a finished answer to the UI with
    a natural typed-out reveal (instead of one big blob)."""
    if not text:
        return
    buf = ""
    for word in text.split(" "):
        buf = word if not buf else buf + " " + word
        if len(buf) >= size:
            yield buf + " "
            buf = ""
    if buf:
        yield buf


def _enforce_source_attribution(answer: str, references, project_doc_names=None) -> str:
    """Deterministic guard over the "(filename)" source attributions the answer prompt adds.

    The answer prompt (rag/prompts/ask_summary.md, Rule 9) tags points/sections with their source
    file name. Whether that tag is wanted depends on how many files the PROJECT has, not how many
    the single answer happened to use:
      - MULTI-FILE project → KEEP the tags. Even when one answer draws from just one file, the user
        wants to know WHICH of their files it came from. (This is what the user asked for.)
      - SINGLE-FILE project → STRIP the tags; naming the only file on every point is redundant noise.
    An LLM can't reliably make this call itself, so we enforce it here. Only exact known file names
    are removed, so legitimate parentheticals (e.g. "(GCC 9.12)", "(see clause 4.5)") are untouched.
    Fully additive and safe: on any unexpected shape it returns the answer unchanged.
    """
    try:
        project_names = {(n or "").strip() for n in (project_doc_names or []) if (n or "").strip()}
        if len(project_names) >= 2:
            return answer  # multi-file project — keep the per-file attribution the user wants
        # Single-file project (or unknown): strip redundant "(filename)" tags the model may have added.
        names = project_names | _context_doc_names(references)
        import re as _re
        for f in names:
            answer = _re.sub(r"[ \t]*\(" + _re.escape(f) + r"\)", "", answer)
        return answer
    except Exception:
        return answer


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

        # Validate rerank provider — but only for providers that actually need a registered
        # API credential (cloud providers like OpenAI/Google/Zhipu). Locally-run models
        # (factory == "LocalHF", e.g. BAAI/bge-reranker-v2-m3 via FlagEmbedding, configured
        # straight from .env — see api/core/config.py:active_rerank_ragflow_id) never get a
        # TenantModelProvider row, because there's no API key to store for them; that's correct,
        # not a misconfiguration. Treating "not registered" as "unusable" for local models was
        # silently disabling reranking on every request that used one.
        rerank_id = getattr(dialog, "rerank_id", "") or ""
        if rerank_id:
            try:
                from api.db.db_models import TenantModelProvider
                parts = rerank_id.split("@")
                rerank_factory = parts[-1] if len(parts) >= 2 else ""
                if rerank_factory and rerank_factory != "LocalHF":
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
        # Authoritative document list for this project (id + name). Used to (a) let the router
        # detect when the user is asking about specific named files, (b) answer file-list questions,
        # and (c) guarantee per-file coverage on multi-file summaries. Fetched once here.
        project_docs = []
        try:
            from api.db.services.document_service import DocumentService
            for kid in kb_ids:
                project_docs.extend((d.id, d.name) for d in DocumentService.query(kb_id=kid, status="1"))
        except Exception:
            project_docs = []
        doc_names = [n for _, n in project_docs]

        # Pass the prior conversation (everything before the just-appended user message) so the
        # router can resolve follow-ups like "in 3 lines" / "the second one" against context, plus
        # the real file names so it can tell whether the user scoped the request to specific files.
        intent = await _classify_intent(message, tenant_id, llm_id or None, history=messages[:-1], file_names=doc_names)

        # Map the router's file-scope decision to real document ids. Only names that exactly match a
        # real project file count; an empty/unmatched scope means "all files" (never silently narrow).
        scope_files = [f for f in (intent.get("scope_files") or []) if f in doc_names]
        scope_doc_ids = [did for did, n in project_docs if n in scope_files]
        all_doc_ids = [did for did, _ in project_docs]

        _rag_log.info(
            "[RAG] router session=%s is_greeting=%s needs_clarification=%s needs_broad_context=%s wants_file_list=%s needs_agent=%s scope_files=%s original_query=%r%s",
            session_id, intent["is_greeting"], intent.get("needs_clarification"), intent["needs_broad_context"], intent["wants_file_list"], intent.get("needs_agent"), scope_files, message,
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

        # Ask-before-answering: if the request is genuinely incomplete or ambiguous (the router set
        # needs_clarification), reply with ONE friendly clarifying question and stop — do NOT run
        # retrieval or generate a guessed answer. This mirrors the greeting short-circuit and is fully
        # additive: when the query is clear, needs_clarification is false and the normal RAG path runs
        # unchanged. Guarded by a non-empty clarification string so a mis-set flag can't send an empty
        # reply (falls through to normal handling in that case).
        if intent.get("needs_clarification") and intent.get("clarification", "").strip():
            reply = intent["clarification"].strip()
            _rag_log.info("[RAG] clarification session=%s asked=%r", session_id, reply[:160])
            yield f"data: {json.dumps({'type': 'delta', 'content': reply})}\n\n"
            messages.append({"role": "assistant", "content": reply, "reference": {}})
            ConversationService.update_by_id(session_id, {"message": messages})
            yield f"data: {json.dumps({'type': 'done', 'answer': reply, 'references': _fmt_references({})})}\n\n"
            yield "data: [DONE]\n\n"
            return

        if intent["wants_file_list"]:
            # File names are metadata, never part of any chunk's embedded content — no amount of
            # retrieval tuning can make semantic/keyword search find "the file is named X.xlsx"
            # inside the file's own content. Answer this directly from the real, authoritative
            # document list instead of routing it through content-based RAG at all.
            from api.db.services.document_service import DocumentService
            names = []
            for kid in kb_ids:
                try:
                    names.extend(d.name for d in DocumentService.query(kb_id=kid, status="1"))
                except Exception:
                    continue
            # Compose the reply intelligently: the answer must directly address whatever the user
            # actually asked (how many files? is there only one? are there any others? what are their
            # names?) in a natural, human way — not a fixed template. The file names come from the
            # authoritative DB list, so nothing is invented; the LLM only phrases the answer around
            # them and the user's exact question. Deterministic fallback if the LLM call fails.
            reply = await _compose_file_list_reply(message, names, tenant_id, llm_id or None)
            yield f"data: {json.dumps({'type': 'delta', 'content': reply})}\n\n"
            messages.append({"role": "assistant", "content": reply, "reference": {}})
            ConversationService.update_by_id(session_id, {"message": messages})
            yield f"data: {json.dumps({'type': 'done', 'answer': reply, 'references': _fmt_references({})})}\n\n"
            yield "data: [DONE]\n\n"
            return

        retrieval_query = intent["retrieval_query"]

        # ── Agentic path (additive) ───────────────────────────────────────────
        # Only multi-step analysis tasks (needs_agent, set conservatively by the router) go
        # through the autonomous Analysis Agent: a bounded think→act→observe loop that can
        # search the KB repeatedly with refined queries, run exact computations, and ask the
        # user ONE clarifying question when the request is genuinely ambiguous. ANY failure —
        # timeout, malformed agent output, step exhaustion — falls through to the unchanged
        # RAG pipeline below, so this branch can degrade but never break chat.
        if intent.get("needs_agent"):
            try:
                from api.agents.analysis_agent import run_analysis_agent, AgentUnavailable, WALL_TIMEOUT_SECONDS
                _rag_log.info("[RAG] agent start session=%s query=%r", session_id, message)
                result = await asyncio.wait_for(
                    run_analysis_agent(message, kb_ids, tenant_id, llm_id or None, rerank_id),
                    timeout=WALL_TIMEOUT_SECONDS + 15,  # outer belt over the agent's own inner timeout
                )
                reply = _strip_think(result["answer"])
                refs = result.get("reference") or {}
                yield f"data: {json.dumps({'type': 'delta', 'content': reply})}\n\n"
                messages.append({"role": "assistant", "content": reply, "reference": refs})
                ConversationService.update_by_id(session_id, {"message": messages})
                yield f"data: {json.dumps({'type': 'done', 'answer': reply, 'references': _fmt_references(refs)})}\n\n"
                yield "data: [DONE]\n\n"
                return
            except (AgentUnavailable, asyncio.TimeoutError):
                _rag_log.warning("[RAG] agent unavailable for session=%s — using standard RAG path", session_id)
            except Exception:
                logging.getLogger(__name__).warning("Agent path failed unexpectedly — using standard RAG path", exc_info=True)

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
            # zero results — which is exactly why these questions used to get "not covered".
            # Setting similarity_threshold to 0 here (only for this request) removes that filter
            # so retrieval returns its top-ranked chunks unconditionally, reliably pulling a much
            # larger, representative slice of real chunks for the unchanged final-answer prompt
            # to work from, instead of returning nothing.
            #
            # IMPORTANT: vector_similarity_weight must NOT be set to 0 to achieve this. In
            # rag/nlp/search.py:rerank_by_model(), that same weight also scales the reranker's
            # actual cross-encoder score before it's added to the final blended score
            # (tkweight*tksim + vtweight*vtsim — vtsim IS the reranker's output). Zeroing it
            # doesn't just bypass the threshold, it also multiplies the reranker's real answer by
            # zero, silently discarding it even though it still runs and costs tokens. Keeping
            # vector_similarity_weight at its normal (positive) value both preserves genuine
            # hybrid vector+term+rerank scoring AND still gets post_threshold=0 (see
            # rag/nlp/search.py: "post_threshold = 0.0 if vector_similarity_weight <= 0 else
            # similarity_threshold" — since similarity_threshold is already 0 here, that branch
            # evaluates to 0 either way).
            similarity_threshold = 0.0
            vector_similarity_weight = base_vector_weight
            top_k = max(base_top_k, 60)
            page_size = 60
            # Cross-encoder reranking is now ENABLED for broad-context requests too. It was
            # previously disabled because reranking 60 chunks on a CPU-only host measured ~30
            # minutes; with the reranker running on the GPU (FlagEmbedding fp16 on CUDA) it costs a
            # few seconds, and it meaningfully improves which chunks lead each document's slice in a
            # summary/comparison. Falls back safely to no rerank if no rerank model is configured.
            request_rerank_id = rerank_id
        else:
            similarity_threshold = base_similarity_threshold
            vector_similarity_weight = base_vector_weight
            top_k = base_top_k
            page_size = 12
            request_rerank_id = rerank_id

        search_config = {
            "top_k": top_k,
            "page_size": page_size,
            "similarity_threshold": similarity_threshold,
            "vector_similarity_weight": vector_similarity_weight,
            "rerank_id": request_rerank_id,
            "chat_id": llm_id or None,
            "kb_ids": kb_ids,
        }

        # Scope retrieval to the specific file(s) the user named (router → scope_files → ids). If they
        # referred to the files generally, scope_doc_ids is empty and we search across all files.
        if scope_doc_ids:
            search_config["doc_ids"] = scope_doc_ids
        # Guarantee per-file coverage for broad multi-file requests (summaries / comparisons across
        # all or several files): top up any in-scope file that the global top-N under-represents, so
        # a file whose chunks don't rank against the query (e.g. a spreadsheet vs. "summarize") can't
        # be silently dropped. Only engages with 2+ files in scope; single-file stays untouched.
        _balance_ids = scope_doc_ids or all_doc_ids
        if intent["needs_broad_context"] and len(_balance_ids) >= 2:
            search_config["balance_docs"] = True
            search_config["balance_doc_ids"] = _balance_ids
            search_config["per_doc_chunks"] = 4
            # Give the answer enough output budget to cover EVERY file: a per-file section for many
            # files needs more tokens than a single lookup, or the model runs out and omits the last
            # files. Scale with the number of files, capped so we never exceed the model's context.
            search_config["answer_max_tokens"] = min(8000, 1500 + 900 * len(_balance_ids))
        # Floor on output length for every answer, so a long detailed reply isn't cut off mid-way
        # (a truncated draft otherwise trips the Verifier into an avoidable regeneration).
        search_config.setdefault("answer_max_tokens", 4000)
        _rag_log.info(
            "[RAG] retrieval-config session=%s broad=%s page_size=%s top_k=%s rerank=%s balance_docs=%s scope=%d/%d files",
            session_id, intent["needs_broad_context"], page_size, top_k, bool(request_rerank_id),
            bool(search_config.get("balance_docs")), len(scope_doc_ids), len(all_doc_ids),
        )

        # Generate the draft WITHOUT streaming it to the UI yet. The answer can still change below —
        # CRAG-lite recall recovery and the Verifier's single regeneration may replace it — and
        # streaming the draft live would make the user watch a first answer get swapped for a second
        # (jarring, and the swap sometimes dropped the file-name attribution). So we buffer the draft
        # here and stream ONLY the final, settled answer to the UI further down.
        full_answer = ""
        references = []
        async for chunk in async_ask(retrieval_query, kb_ids, tenant_id, chat_llm_name=llm_id or None, search_config=search_config):
            if not isinstance(chunk, dict):
                continue
            if chunk.get("answer"):
                full_answer += chunk["answer"]
            if "reference" in chunk and chunk["reference"]:
                references = chunk["reference"]
            if chunk.get("final"):
                break
        full_answer = _strip_think(full_answer)

        # ── Corrective re-retrieval (CRAG-lite) for recall gaps ───────────────────────────────
        # The final-answer LLM inserts "[ID:n]" markers only next to sentences it actually grounded
        # in a retrieved chunk. If a NON-broad answer has ZERO such markers, either nothing relevant
        # exists OR — the failure we want to catch — the narrow search missed content that IS in the
        # documents (a recall gap: a narrowly-phrased question whose answer sits in a chunk the narrow
        # retrieval didn't surface). Before settling on "not covered", retry ONCE with the same
        # wide-net retrieval the summary path uses (threshold 0, large page_size). If that grounds an
        # answer (now carries citations), use it. Uses the model's own citation signal (no hardcoded
        # phrases) and is fully bounded — if the wide retry still doesn't ground, the original honest
        # "not covered" stands.
        if _CRAG_ENABLED and not intent["needs_broad_context"] and "[ID:" not in full_answer:
            try:
                wide_config = {
                    "top_k": max(base_top_k, 60),
                    "page_size": 60,
                    "similarity_threshold": 0.0,
                    "vector_similarity_weight": base_vector_weight,
                    "rerank_id": rerank_id,
                    "chat_id": llm_id or None,
                    "kb_ids": kb_ids,
                }
                # Keep any file scoping the user asked for on the corrective retry too.
                if scope_doc_ids:
                    wide_config["doc_ids"] = scope_doc_ids
                wide_answer, wide_refs = "", references
                async for chunk in async_ask(retrieval_query, kb_ids, tenant_id, chat_llm_name=llm_id or None, search_config=wide_config):
                    if not isinstance(chunk, dict):
                        continue
                    if chunk.get("answer"):
                        wide_answer += chunk["answer"]
                    if chunk.get("reference"):
                        wide_refs = chunk["reference"]
                    if chunk.get("final"):
                        break
                wide_answer = _strip_think(wide_answer)
                if "[ID:" in wide_answer:  # the wider net actually grounded an answer
                    _rag_log.info("[RAG] corrective re-retrieval recovered a grounded answer session=%s", session_id)
                    full_answer, references = wide_answer, wide_refs
            except Exception:
                logging.getLogger(__name__).warning("Corrective re-retrieval failed — keeping original answer", exc_info=True)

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
        # ── Verifier Agent (bounded self-correction / reflection) ─────────────
        # Judge the draft against the user's ACTUAL request + retrieved context: does it answer the
        # right thing, honor the requested format/length, stay grounded (no hallucination), and
        # correctly decline out-of-scope questions? If BAD, regenerate ONCE with the verifier's
        # feedback. Run before the citation-based reference drop so the verifier still sees the
        # retrieved chunks for grounding. Fully safe: any verifier error/timeout keeps the original
        # answer — it can slow a reply at worst, never break chat. Toggle via env VERIFIER_ENABLED.
        try:
            from api.agents.verifier_agent import verify_answer
            verdict = await asyncio.wait_for(
                verify_answer(retrieval_query, full_answer, references, tenant_id, llm_id or None),
                timeout=45,
            )
            if verdict.get("verdict") == "bad" and verdict.get("feedback"):
                _rag_log.info("[RAG] verifier=bad session=%s feedback=%r — regenerating once", session_id, verdict["feedback"][:200])
                corrective_q = f"{retrieval_query}\n\n[Answer-quality reviewer feedback you MUST follow: {verdict['feedback']}]"
                new_answer, new_refs = "", references
                async for chunk in async_ask(corrective_q, kb_ids, tenant_id, chat_llm_name=llm_id or None, search_config=search_config):
                    if not isinstance(chunk, dict):
                        continue
                    if chunk.get("answer"):
                        new_answer += chunk["answer"]
                    if chunk.get("reference"):
                        new_refs = chunk["reference"]
                    if chunk.get("final"):
                        break
                new_answer = _strip_think(new_answer)
                if new_answer.strip():
                    full_answer, references = new_answer, new_refs
            else:
                _rag_log.info("[RAG] verifier=good session=%s", session_id)
        except Exception:
            logging.getLogger(__name__).warning("Verifier step failed — keeping original answer", exc_info=True)

        # Deterministic source-attribution guard: keep the prompt's per-file "(filename)" tags
        # whenever the PROJECT contains more than one file — so the user always sees which of their
        # files an answer came from, even when this particular answer used only one of them. Only a
        # single-file project strips the tags (there it is redundant noise). Keys off the real
        # project file list, not the per-answer retrieved context.
        full_answer = _enforce_source_attribution(full_answer, references, doc_names)

        if not intent["needs_broad_context"] and "[ID:" not in full_answer:
            references = {}

        # Stream ONLY the final, settled answer to the UI now (in chunks, for a natural reveal). The
        # user never sees a draft get replaced — the answer they watch appear is the final one.
        for piece in _iter_stream_chunks(full_answer):
            yield f"data: {json.dumps({'type': 'delta', 'content': piece})}\n\n"
            await asyncio.sleep(0)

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
