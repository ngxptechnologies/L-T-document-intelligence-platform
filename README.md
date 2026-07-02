# L&T Files Assistant

On-premise AI assistant for L&T construction project documents.
Built on [RAGFlow](https://github.com/infiniflow/ragflow) — uses its full RAG pipeline (hybrid BM25+vector search, GraphRAG, reranking) unchanged.

```
backend/   ← FastAPI + RAGFlow pipeline (Python)
frontend/  ← React + Vite + TypeScript + Tailwind
```

---

## Screenshots

### 1. Login Page
![Login Page](docs/assets/login.png)

### 2. Projects Dashboard
![Projects Dashboard](docs/assets/projects.png)

### 3. Chat Workspace
![Chat Workspace](docs/assets/chat.png)

---

## Quick Start

### 1. Start Infrastructure (Docker)

To run the required database, search engine, and task queue:
```bash
cd backend/docker
docker compose -f docker-compose-lt.yml up -d elasticsearch redis mysql
# Starts: Elasticsearch (port 9200) + Redis (port 6379) + MySQL (port 3306)
```

### 2. Backend Setup & Run

Navigate to the `backend` folder and follow these steps to configure and run the services:

```bash
cd backend

# Configure environment variables
# Copy .env.example to .env if you haven't already
cp .env.example .env
# Edit .env — set ADMIN_PASSWORD, LLM_PROVIDER, database credentials, and API keys

# Install Python dependencies
pip install -r requirements.txt
```

#### Run the API Server
* **On Windows (PowerShell)**:
  ```powershell
  $env:PYTHONPATH="."
  uvicorn api.main:app --reload --port 8000
  ```
* **On Linux / macOS**:
  ```bash
  PYTHONPATH=. uvicorn api.main:app --reload --port 8000
  ```

Interactive API documentation will be available at → http://localhost:8000/docs

#### Run the Task Executor (Required for document parsing/chunking)
* **On Windows (PowerShell)**:
  ```powershell
  $env:PYTHONPATH="."
  python -m rag.svr.task_executor
  ```
* **On Linux / macOS**:
  ```bash
  PYTHONPATH=. python -m rag.svr.task_executor
  ```

---

### 3. Frontend Setup & Run

To run the user interface:
```bash
cd frontend
npm install
npm run dev
```

* App will be running at → http://localhost:5173
* Login credentials (default): `admin` / `admin@123` (change in `backend/.env`)

---

## Configuration Settings

### LLM Provider
Set the `LLM_PROVIDER` in `backend/.env`:

| Value    | Model                        | Required env var         |
|----------|------------------------------|--------------------------|
| `local`  | Ollama (llama3.2 default)    | Ollama running locally   |
| `openai` | GPT-4o-mini (configurable)   | `OPENAI_API_KEY`         |
| `groq`   | llama-3.1-70b (configurable) | `GROQ_API_KEY`           |
| `gemini` | Gemini 1.5 Flash             | `GEMINI_API_KEY`         |

### Database
Set the `DB_TYPE` in `backend/.env`:

| Value        | Use case              |
|--------------|-----------------------|
| `sqlite`     | Development (default) |
| `mysql`      | Production            |
| `postgresql` | Production            |

---

## Supported File Types

* **Standard Documents**: PDF, DOCX, XLSX, PPTX, TXT, MD, CSV, HTML, EPUB
* **Media & Audio**: PNG, JPG, JPEG, GIF, WAV, MP3, AAC, FLAC, MP4, AVI, MKV
* **CAD Files**: **DWG, DXF** (automatically converted to PDF via LibreOffice integration)
* **Emails**: EML, MSG

---

## Architecture

```
React frontend → FastAPI (backend/) ──→ RAGFlow pipeline (rag/, deepdoc/, agent/)
                       │
                 Elasticsearch   ← hybrid BM25 + dense vector search
                 Redis           ← document parse task queue
                 MySQL / SQLite  ← metadata (users, projects, documents, sessions)
```

---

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
