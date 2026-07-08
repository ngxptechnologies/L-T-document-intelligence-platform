# Backend — L&T Files Assistant

FastAPI backend using RAGFlow's RAG pipeline internally.

## Folder Structure

```
backend/
├── api/
│   ├── core/
│   │   ├── config.py      # Pydantic settings — all .env config
│   │   ├── auth.py        # JWT + bcrypt auth
│   │   └── deps.py        # FastAPI Depends (AuthUser, AdminUser)
│   ├── db/
│   │   ├── init_db.py     # Peewee DB init (SQLite/MySQL/PostgreSQL)
│   │   └── services/      # RAGFlow DB services (unchanged)
│   ├── routes/
│   │   ├── auth.py        # /auth/login|logout|me|password
│   │   ├── users.py       # /users CRUD
│   │   ├── projects.py    # /projects CRUD + /stats
│   │   ├── documents.py   # /documents upload (DWG→PDF) + status
│   │   ├── chat.py        # /chat/sessions + SSE streaming
│   │   ├── search.py      # /search hybrid + /chunks
│   │   ├── reports.py     # /reports Word/PDF export
│   │   ├── models.py      # /models LLM config + test
│   │   └── system.py      # /health + /status + /parsers
│   └── main.py            # FastAPI app entry point
├── rag/                   # RAGFlow — DO NOT MODIFY
├── deepdoc/               # RAGFlow DeepDoc — DO NOT MODIFY
├── agent/                 # RAGFlow agents — DO NOT MODIFY
├── common/                # RAGFlow common utils — DO NOT MODIFY
├── docker/
│   └── docker-compose-lt.yml   # ES + Redis
├── .env                   # Local config (gitignored)
└── .env.example           # Config template
```

## Run (Development)

```bash
# 1. Infrastructure
cd docker && docker compose -f docker-compose-lt.yml up -d

# 2. Install deps
pip install uv
uv pip install --system -r requirements.txt

# 3. Start
cd ..   # back to backend/
PYTHONPATH=. uvicorn api.main:app --reload --port 8000
```

API docs: http://localhost:8000/docs

## Run (Production)

```bash
PYTHONPATH=. uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers 4
```

Or with Docker (backend container only):
```bash
cd ..   # repo root
docker build -f Dockerfile.lt -t lt-assistant .
docker run -p 8000:8000 --env-file backend/.env lt-assistant
```

### Full stack in one command (recommended)

`docker-compose.prod.yml` (repo root) starts the entire application — Elasticsearch, Redis,
MySQL, MinIO, backend API, task_executor worker, and the frontend — replacing the 4 separate
terminals used in local dev (vite, `docker-compose-lt.yml`, task_executor, uvicorn). This is
also what you run on a deployment server; the same file works unchanged.

```bash
cd ..   # repo root
docker compose -f docker-compose.prod.yml up -d --build   # first run / after code changes
docker compose -f docker-compose.prod.yml up -d           # subsequent restarts (no rebuild)
```

Then open **http://localhost** (frontend, served by nginx) — not port 5173, that's only the
Vite dev server used in local dev.

To stop (keeps all data — uploaded docs, DB, indexed chunks — in named volumes):
```bash
docker compose -f docker-compose.prod.yml down
```

View logs:
```bash
docker logs -f lt_backend
# task_executor runs as 3 parallel replicas (task_executor-1/2/3) — follow all via compose:
docker compose -f docker-compose.prod.yml logs -f task_executor
docker compose -f docker-compose.prod.yml logs -f   # all services, interleaved
```

> **GPU / local LLM:** the prod compose grants the NVIDIA GPU to `backend` + `task_executor`
> and reaches host-run **Ollama** at `host.docker.internal:11434`. The chat LLM is chosen by
> `LLM_PROVIDER=local` (`OLLAMA_MODEL`); embeddings, reranker, and deepdoc OCR run on the GPU.
> `grep "\[DEVICE\]"` in the logs confirms GPU vs CPU. See the root README's *GPU Acceleration* section.

Deploying to a real server uses this same file — just populate `backend/.env` with production
secrets/API keys and put a reverse proxy (or Cloudflare Tunnel) in front for HTTPS/a real domain.

## Environment Variables

See [.env.example](.env.example) for all available settings.

Key variables:
- `LLM_PROVIDER` — `local` (Ollama, GPU) | `openai` | `groq` | `gemini` — single source of truth for the chat model
- `OLLAMA_MODEL` / `OLLAMA_BASE_URL` — model name (e.g. `qwen3.6:35b-a3b`) and Ollama endpoint (host)
- `OLLAMA_KEEP_ALIVE` — keep the model warm (e.g. `1h`, `-1`, `30m`) so chats don't cold-start
- `EMBEDDING_PROVIDER` / `RERANK_PROVIDER` — `bge` = local `BAAI/bge-*` on GPU (in-process)
- `AGENT_RERANK` — `1` to enable reranking inside the analysis agent (fast on GPU)
- `DB_TYPE` (a.k.a. `LT_DB_TYPE`) — `sqlite` | `mysql` | `postgresql`
- `ADMIN_USERNAME` / `ADMIN_PASSWORD` — default admin credentials
- `JWT_SECRET_KEY` — **change this in production**
- `ES_HOST` — Elasticsearch URL
- `REDIS_URL` — Redis URL

## Task Queue (Document Parsing)

Documents are parsed asynchronously via Redis Streams:
1. Upload endpoint saves file + DB record, pushes to `te.0.common` stream
2. RAGFlow's `task_executor.py` worker consumes from the stream
3. Parser runs (PDF layout, OCR, chunking, embedding, ES indexing)
4. Document status updates to `done` or `failed`

Run the worker separately (local dev — single worker):
```bash
PYTHONPATH=. python -m rag.svr.task_executor
```

In production (`docker-compose.prod.yml`) the worker runs as **3 replicas** so several document
page-batches parse in parallel. Each replica gets a unique Redis consumer name (`-i $(hostname)`)
and its own GPU-loaded models, and they share one consumer group so tasks are distributed, not
duplicated. Tune the count via `deploy.replicas` on the `task_executor` service.
