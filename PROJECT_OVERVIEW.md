# L&T Files Assistant — Project Overview

A fully local, GPU-accelerated document intelligence platform. Upload project documents, chat
with them, and get accurate, grounded answers with source attribution.

## Supported File Types

PDF, Word (DOCX), Excel (XLSX/CSV), PowerPoint (PPT), Images (JPG, PNG)

## Architecture at a Glance

```
React Frontend  →  FastAPI Backend  →  RAG Pipeline  →  Elasticsearch (chunks/vectors)
                         │                                  Redis (task queue)
                         │                                  MySQL (metadata)
                         │                                  MinIO (file storage)
                         ▼
                  Ollama (local LLM)  +  GPU (embedding / rerank / OCR)
```

- **Frontend**: React 18.3 + Vite, TypeScript, Tailwind CSS
- **Backend**: FastAPI (Python), async
- **Document engine**: Elasticsearch — stores text chunks + vector embeddings, powers hybrid search
- **Task queue**: Redis — background document parsing/embedding jobs (multiple parallel workers)
- **Metadata store**: MySQL — projects, documents, users, chat sessions
- **File storage**: MinIO — original uploaded files
- **All inference runs locally** — no external API calls, no per-token cost

## Models

| Role | Model | Runs on |
|---|---|---|
| LLM (chat/reasoning) | `qwen3.6:35b-a3b` via Ollama | GPU |
| Embedding | `BAAI/bge-m3` (FlagEmbedding) | GPU (fp16) |
| Reranker | `BAAI/bge-reranker-v2-m3` (cross-encoder) | GPU (fp16) |
| OCR / Layout / Table detection | DeepDoc (ONNX models) | GPU (onnxruntime-gpu) |

All three (LLM, embedding, reranker) are swappable via `.env` — the same code path also supports
OpenAI, Groq, or Gemini if a cloud provider is ever preferred.

## Document Ingestion Pipeline

1. **Upload** → file stored in MinIO, parse job queued in Redis.
2. **Parse (DeepDoc)** → format-specific parser (PDF/DOCX/XLSX/PPT/image) extracts raw content.
   - **PDF/scanned docs**: vision pipeline — Layout Recognizer (ONNX) detects page regions,
     Table Structure Recognizer (ONNX) reconstructs tables, OCR (ONNX det+rec models) extracts text
     from images/scans.
3. **Chunk** → content split into overlapping token-sized chunks.
4. **Embed** → each chunk vectorized with `bge-m3` (GPU).
5. **Index** → chunk text + vector stored in Elasticsearch.

Multiple task-executor workers run in parallel (multi-core + GPU), so large/multi-file uploads
parse concurrently instead of one at a time.

## RAG Pipeline (Hybrid Retrieval)

For every chat question, retrieval combines **three signals**, not just plain vector search:

1. **Vector similarity** — semantic match via embedding cosine similarity.
2. **BM25 / full-text (term) similarity** — keyword/lexical match.
3. **Cross-encoder reranking** — `bge-reranker-v2-m3` re-scores the top candidates for precision.

The final score is a weighted blend of vector + term similarity, refined by the reranker. This
hybrid approach catches both "meaning" matches (vector) and exact-term matches (BM25) that pure
vector search alone would miss.

Retrieval is tuned per query type:
- **Specific lookups** → narrow, precision-reranked (small chunk set).
- **Summaries / "all files" / comparisons** → wide net (threshold relaxed, larger chunk set), with
  guaranteed per-file coverage so no uploaded file is silently omitted, regardless of file type.

## End-to-End Chat Flow (Step by Step)

Every message the user sends goes through this exact sequence:

```
User message
    │
    ▼
① Intent Router  (LLM call #1 — cheap, fast, decides everything below)
    │
    ├─ greeting / "who are you" ────────────► reply directly, done (no retrieval)
    ├─ "which files are uploaded?" ─────────► answer from real file list, done (no retrieval)
    ├─ needs_agent = true ──────────────────► ② Analysis Agent
    └─ normal document question ────────────► ③ RAG Retrieval + Answer Generation
                                                      │
                                                      ▼
                                              ④ CRAG-lite (only if answer looks ungrounded)
                                                      │
                                                      ▼
                                              ⑤ Verifier Agent (checks the draft)
                                                      │
                                          bad ◄───────┴───────► good
                                           │                      │
                            regenerate once with feedback         │
                                           │                      │
                                           ▼                      ▼
                                    final answer streamed to the user
```

Only the **final, settled answer** is streamed to the UI — nothing the user sees gets replaced
mid-stream, even though the answer may have been regenerated once behind the scenes.

## Agents — Names & Purpose

There are **three distinct agents**, each with a narrow, well-defined job. None of them use
hardcoded keywords or sample questions — every decision is the LLM reasoning over the actual
message and context.

### ① Intent Router
*File: `api/routes/chat.py` — `_classify_intent()`*

Runs first, on every message, before any retrieval happens. One LLM call that reads the current
message **plus recent conversation history** and returns a structured decision:

| Field | What it decides |
|---|---|
| `is_greeting` | Pure small talk or "who are you" — answered directly from persona, skips retrieval entirely |
| `retrieval_query` | The self-contained search query — resolves follow-ups like "in 3 lines" or "the second one" against the conversation, and preserves any format/length the user asked for |
| `needs_broad_context` | True for summaries/overviews/comparisons that need many chunks, not just a few |
| `wants_file_list` | True only when the user asks about file *identity* (names/count), not content |
| `scope_files` | Which specific file(s) the user named or clearly pointed at (e.g. "the excel file", "the contract") — empty means "all files" |
| `needs_agent` | True only for genuinely multi-step questions (ranking, counting, cross-document comparison, computation) |

This single decision drives everything downstream: which retrieval config to use, whether to
scope to specific files, whether to hand off to the Analysis Agent, and whether to skip retrieval
altogether for small talk.

### ② Analysis Agent
*File: `api/agents/analysis_agent.py` — `run_analysis_agent()`*

Handles questions a single retrieval pass can't answer alone: "which item has the highest value?",
"how many X are there across all files?", "does document A agree with document B?". Implements the
**ReAct pattern** (think → act → observe → decide) in a bounded loop:

1. **THINK** — breaks the question into the next concrete step.
2. **ACT** — picks exactly one action per turn:
   - `kb_search` — search the knowledge base with a refined query
   - `compute` — run an exact calculation (sum/average/max/min/count/difference) over extracted records, in code, not by asking the LLM to do arithmetic
   - `clarify` — ask the user one question if the request is genuinely ambiguous
   - `final` — give the complete answer, citing which documents it came from
3. **OBSERVE** — the tool's result feeds back into the next THINK step.

Guardrails: max 5 steps, 110-second wall-clock timeout, every observation truncated to a fixed
character budget. Any failure or timeout falls back to the standard RAG path below — this agent
can only add capability, never break chat.

### ③ RAG Answer Generation (not a separate agent — the core pipeline)
*Files: `api/db/services/dialog_service.py`, `rag/prompts/ask_summary.md`*

The default path for ordinary document questions:

1. **Retrieve** — hybrid search (vector + BM25 + rerank, see below) pulls the most relevant chunks.
2. **Balance coverage** (multi-file summaries only) — tops up any under-represented file with its
   own small retrieval, so a file whose content doesn't rank highly for the query (e.g. a
   spreadsheet vs. a "summarize" request) is never silently dropped.
3. **Generate** — the LLM answers strictly from the retrieved excerpts, matching the requested
   format (brief vs. detailed, bullets vs. table vs. paragraph), and attaches the source file name
   to each part of the answer whenever the project has more than one file.

### ④ Corrective Re-Retrieval ("CRAG-lite")
*File: `api/routes/chat.py` — inline in `_stream_chat()`*

Not a separate agent — a safety net. If a narrow question's answer comes back with zero grounding
signal, it's retried once with a wider net (lower similarity threshold, more chunks) before
settling on "not covered in your documents." Catches cases where the narrow search missed content
that genuinely exists in the documents.

### ⑤ Verifier Agent
*File: `api/agents/verifier_agent.py` — `verify_answer()`*

The last checkpoint before an answer reaches the user. A dedicated LLM call reviews the **draft
answer** against the **user's actual question** and the **retrieved context**, checking five things:

1. **Relevance & completeness** — does it answer everything the user actually asked, including
   every sub-question?
2. **Format/length** — did the user ask for "3 lines" / "a table" / "briefly", and does the draft
   match it?
3. **Grounding** — is every fact, number, and name in the draft actually present in the retrieved
   context (catches hallucination)?
4. **Honest decline** — if the topic isn't in the documents, does the draft say so instead of
   fabricating an answer?
5. **Multi-file coverage** — if the user asked about all their files and the context spans several,
   does the draft actually cover all of them?

If the verdict is **bad**, the pipeline regenerates the answer **once** with the verifier's specific
feedback attached to the prompt (e.g. "the draft invents a 24-hour reporting deadline not present
in the context — remove it"). Any verifier error or timeout is treated as "good" — this agent can
slow an answer down but never break or block the chat.

## Voice Chat (optional)

The chat can be spoken to and can speak back — the mic button in the composer records the user, and
if the question came by voice the answer is played back as speech.

- **Pipeline is unchanged:** speech → STT → the **same** router/agents/verifier/RAG flow → answer
  text → TTS → spoken reply. Voice is a thin wrapper (`api/services/voice_service.py`,
  `api/routes/voice.py`); it never alters retrieval or answering.
- **Models (local, GPU):** STT = **Qwen3-ASR-1.7B** (via the `qwen-asr` package); TTS = **Piper**
  (local ONNX voice, no transformers dependency). English now (`VOICE_LANG=en`); language is a
  parameter for later.
- **Additive & safe:** the heavy voice packages are optional and lazy-loaded. If they aren't
  installed, `/voice/*` reports unavailable, the mic button is hidden, and everything else is
  unaffected. Enable by building the backend image with `--build-arg INSTALL_VOICE=true`.
- **Frontend:** ChatGPT-style mic + recording bar (waveform + timer), a "Transcribing…" state, and a
  "Speaking…" indicator with a stop control ([ChatPage.tsx](frontend/src/pages/ChatPage.tsx)).

## Key Guarantees

- **No hallucination**: answers are grounded strictly in retrieved document excerpts; the model
  declines gracefully when a topic isn't covered.
- **No hardcoded queries/keywords**: routing and agent decisions are all LLM-reasoned, not
  pattern-matched.
- **Source attribution**: multi-file projects get the source file name attached to each answer.
- **$0 inference cost, fully on-prem**: LLM, embedding, reranking, and OCR all run locally on GPU.
