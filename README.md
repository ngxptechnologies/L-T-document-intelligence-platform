# L&T Files Assistant

On-premise AI assistant for L&T construction project documents.
Built on [RAGFlow](https://github.com/infiniflow/ragflow) — uses its full RAG pipeline (hybrid BM25+vector search, GraphRAG, reranking) unchanged.

```
backend/   ← FastAPI + RAGFlow pipeline (Python)
frontend/  ← React + Vite + TypeScript + Tailwind
```

## Quick Start

### 1. Start infrastructure (Docker)

```bash
cd backend/docker
docker compose -f docker-compose-lt.yml up -d
# Starts: Elasticsearch (port 9200) + Redis (port 6379)
```

### 2. Backend

```bash
cd backend

# Configure environment
cp .env.example .env
# Edit .env — set ADMIN_PASSWORD, LLM_PROVIDER, any API keys

# Install Python dependencies
pip install uv
uv pip install --system fastapi[all] uvicorn[standard] pydantic-settings \
    python-jose[cryptography] passlib[bcrypt] peewee redis \
    elasticsearch litellm python-docx python-multipart httpx

# Run (development)
PYTHONPATH=. uvicorn api.main:app --reload --port 8000
```

API docs → http://localhost:8000/docs

### 3. Frontend

```bash
cd frontend
npm install
npm run dev
```

App → http://localhost:5173
Login → `admin` / `lt_admin_2024!` (change in `backend/.env`)

---

## LLM Provider

Set `LLM_PROVIDER` in `backend/.env`:

| Value    | Model                        | Required env var         |
|----------|------------------------------|--------------------------|
| `local`  | Ollama (llama3.2 default)    | Ollama running locally   |
| `openai` | GPT-4o-mini (configurable)   | `OPENAI_API_KEY`         |
| `groq`   | llama-3.1-70b (configurable) | `GROQ_API_KEY`           |
| `gemini` | Gemini 1.5 Flash             | `GEMINI_API_KEY`         |

## Database

Set `DB_TYPE` in `backend/.env`:

| Value        | Use case              |
|--------------|-----------------------|
| `sqlite`     | Development (default) |
| `mysql`      | Production            |
| `postgresql` | Production            |

## Supported File Types

PDF, DOCX, XLSX, PPTX, TXT, MD, CSV, HTML, PNG, JPG, **DWG, DXF** (CAD files auto-converted to PDF via LibreOffice)

## Architecture

```
React frontend → FastAPI (backend/) → RAGFlow pipeline (rag/, deepdoc/, agent/)
                       │
                Elasticsearch   ← hybrid BM25 + dense vector search
                Redis           ← document parse task queue
                SQLite/MySQL    ← metadata (users, projects, documents, sessions)
```

## API Endpoints (40 total)

| Group        | Endpoints                                                      |
|--------------|----------------------------------------------------------------|
| Auth         | POST /login, POST /logout, GET /me, PUT /password             |
| Users        | CRUD /users                                                    |
| Projects     | CRUD /projects, GET /stats                                     |
| Documents    | Upload (DWG auto-convert), list, status, reparse, download    |
| Chat         | Sessions CRUD + SSE streaming messages                        |
| Search       | POST /search (hybrid), GET /chunks                            |
| Reports      | POST /generate, GET /session/{id} — Word/PDF export           |
| Models       | GET providers/active/embedding/rerank, POST /test             |
| System       | GET /health, /status, /info, /parsers, POST /reindex          |

Full interactive docs: http://localhost:8000/docs
