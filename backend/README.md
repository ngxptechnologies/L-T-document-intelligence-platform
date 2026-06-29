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
uv pip install --system fastapi[all] uvicorn[standard] pydantic-settings \
    python-jose[cryptography] passlib[bcrypt] peewee redis \
    elasticsearch litellm python-docx python-multipart httpx

# 3. Start
cd ..   # back to backend/
PYTHONPATH=. uvicorn api.main:app --reload --port 8000
```

API docs: http://localhost:8000/docs

## Run (Production)

```bash
PYTHONPATH=. uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers 4
```

Or with Docker:
```bash
cd ..   # repo root
docker build -f Dockerfile.lt -t lt-assistant .
docker run -p 8000:8000 --env-file backend/.env lt-assistant
```

## Environment Variables

See [.env.example](.env.example) for all available settings.

Key variables:
- `LLM_PROVIDER` — `local` | `openai` | `groq` | `gemini`
- `DB_TYPE` — `sqlite` | `mysql` | `postgresql`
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

Run the worker separately:
```bash
PYTHONPATH=. python rag/svr/task_executor.py
```
