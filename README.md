# L&T Files Assistant

On-premise AI assistant for L&T construction project documents.
Built on [RAGFlow](https://github.com/infiniflow/ragflow) — uses its full RAG pipeline (hybrid BM25+vector search, GraphRAG, reranking) unchanged.

```
backend/   ← FastAPI + RAGFlow pipeline (Python)
frontend/  ← React + Vite + TypeScript + Tailwind
```

**Runs 100% locally at $0 cost, GPU-accelerated:** the LLM (Ollama, e.g. `qwen3.6:35b-a3b`),
embeddings (`BAAI/bge-m3`), reranker (`BAAI/bge-reranker-v2-m3`), and deepdoc OCR/layout/table
recognition all run on an NVIDIA GPU. No external API calls are required.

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

### Recommended: full stack in one command (GPU-accelerated)

Runs everything — Elasticsearch, Redis, MySQL, MinIO, the backend API, 3 parallel document-parsing
workers, and the frontend — in Docker, with the GPU wired into the backend and workers.

**Prerequisites**
- Docker Desktop with the **NVIDIA GPU** enabled (WSL2 backend). Verify: `docker run --rm --gpus all nvidia/cuda:12.4.0-base-ubuntu22.04 nvidia-smi`
- **[Ollama](https://ollama.com) running on the host** (it auto-starts in the background) with the model pulled:
  ```bash
  ollama pull qwen3.6:35b-a3b
  # optional: keep the model warm so chats don't cold-start
  setx OLLAMA_KEEP_ALIVE 1h    # Windows (restart Ollama after)
  ```
- `backend/.env` present (copy from `backend/.env.example`); set `LLM_PROVIDER=local` and `OLLAMA_MODEL=qwen3.6:35b-a3b`.

```bash
docker compose -f docker-compose.prod.yml up -d --build   # first run / after code changes
docker compose -f docker-compose.prod.yml up -d           # subsequent restarts (no rebuild)
```
Then open **http://localhost** (frontend). The containers reach host-run Ollama via
`host.docker.internal:11434`. To stop (data persists in named volumes): `docker compose -f docker-compose.prod.yml down`.

> Ollama runs **natively on the host, not in Docker** — this gives it direct, reliable GPU access.
> The Docker containers only make HTTP calls to it. See [GPU Acceleration](#gpu-acceleration) below.

---

## Manual (local dev, without the prod compose)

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

## Voice chat (optional — Speech-to-Text + Text-to-Speech)

The chat supports **talking to the assistant**. Tap the 🎤 mic in the chat composer, speak, and the
reply comes back **as voice** — while a typed question still replies as text, exactly as before.

- **Flow:** speech → **STT** → the **exact same** chat pipeline (intent router → analysis/verifier
  agents → RAG, unchanged) → answer text → **TTS** → spoken reply. Voice only wraps the pipeline; it
  changes nothing about retrieval or answering.
- **Models:** STT = **Qwen3-ASR-1.7B** (`Qwen/Qwen3-ASR-1.7B`, via the `qwen-asr` package);
  TTS = **Piper** (local ONNX voice, no transformers dependency). Both run locally on the GPU and download from
  Hugging Face on first use. **English now** (`VOICE_LANG=en`); the language is a parameter, so more
  can be enabled later (Qwen3-ASR supports 52 languages/dialects).
- **Additive & safe:** voice is **off unless its packages are installed**. Without them, the
  `/voice/*` endpoints report unavailable and the mic button is hidden — the rest of the app is
  completely unaffected.

**Enable it:**

```bash
# Build the backend image with voice deps (installs ffmpeg + qwen-asr/Qwen3-ASR + Piper, and
# pre-downloads the Piper voice):
docker compose -f docker-compose.prod.yml build --build-arg INSTALL_VOICE=true backend
docker compose -f docker-compose.prod.yml up -d backend
# (local dev: pip install -r backend/requirements-voice.txt  + install ffmpeg)
```

Voice settings in `backend/.env`: `VOICE_ENABLED` (default `1`), `STT_MODEL`, `TTS_MODEL`,
`VOICE_LANG` (default `en`), `VOICE_DEVICE` (`auto`/`cuda`/`cpu`). Endpoints: `GET /api/v1/voice/status`,
`POST /api/v1/voice/transcribe`, `POST /api/v1/voice/synthesize`.

**Per-project voice picker:** each project can choose its own TTS voice (picked at creation, or
changed later from the project's Documents page). Four curated Piper voices ship pre-downloaded
(`Dockerfile.lt` under `INSTALL_VOICE=true` — see `backend/api/services/voice_service.py:VOICE_CATALOG`):

| Name | Gender | Piper voice ID |
|------|--------|-----------------|
| Leo  | Male   | `en_US-ryan-medium` |
| Noah | Male   | `en_GB-alan-medium` |
| Aira | Female | `en_US-lessac-high` |
| Eva  | Female | `en_GB-cori-medium` |

A project with no voice chosen keeps using the global `TTS_MODEL` default. `GET /api/v1/voice/catalog`
lists the catalog (each flagged `available` based on whether its files are actually present); the
`knowledgebase` table's `voice_id` column stores a project's choice.

## Configuration Settings

### LLM Provider
Set the `LLM_PROVIDER` in `backend/.env`:

| Value    | Model                                   | Required env var / prereq          |
|----------|-----------------------------------------|------------------------------------|
| `local`  | **Ollama on GPU** (e.g. `qwen3.6:35b-a3b`, set via `OLLAMA_MODEL`) | Ollama running on host; **free, no API cost** |
| `openai` | GPT-4o-mini (configurable)              | `OPENAI_API_KEY`                   |
| `groq`   | llama-3.3-70b (configurable)            | `GROQ_API_KEY`                     |
| `gemini` | Gemini 1.5 Flash                        | `GEMINI_API_KEY`                   |

`LLM_PROVIDER` is the single source of truth for the chat model — the intent router, the analysis
agent, and the standard RAG path all use it. For `local`, the chat model resolves to
`OLLAMA_MODEL` served by Ollama at `OLLAMA_BASE_URL`.

### Database
Set the `DB_TYPE` in `backend/.env`:

| Value        | Use case              |
|--------------|-----------------------|
| `sqlite`     | Development (default) |
| `mysql`      | Production (used by the prod compose) |
| `postgresql` | Production            |

---

## GPU Acceleration

Every model runs on the NVIDIA GPU (verified on an RTX 6000 Ada, 48 GB VRAM):

| Component | Runs on | How |
|-----------|---------|-----|
| **LLM** (chat / router / agent) | GPU via **Ollama** (native host process) | `LLM_PROVIDER=local`, containers reach it at `host.docker.internal:11434` |
| **Embedding** (`bge-m3`) | GPU (in-process, fp16) | FlagEmbedding auto-detects CUDA |
| **Reranker** (`bge-reranker-v2-m3`) | GPU (in-process, fp16) | `RERANK_PROVIDER=bge`, `AGENT_RERANK=1` |
| **deepdoc** OCR / layout / table | GPU (onnxruntime CUDA) | CUDA-12 libs bundled in `Dockerfile.lt` |

Key points:
- **Ollama is NOT dockerized** — it runs as a native host process for direct GPU access. `docker-compose.prod.yml` grants the GPU to the `backend` and `task_executor` containers via an NVIDIA `deploy` reservation, and adds `host.docker.internal` so they can reach Ollama.
- **onnxruntime-gpu** needs CUDA 12 while torch ships CUDA 13; `Dockerfile.lt` installs the CUDA-12 runtime libs and sets `LD_LIBRARY_PATH` so deepdoc OCR uses the GPU (≈10× faster parsing).
- **Parallel parsing**: the prod compose runs **3 `task_executor` replicas** (each with a unique Redis consumer name via `$(hostname)`), so multiple document page-batches parse simultaneously (~3× throughput).
- **Device visibility**: `grep "\[DEVICE\]"` in the logs shows exactly which model is on GPU vs CPU.
- **Ollama keep-alive**: `OLLAMA_KEEP_ALIVE` in `backend/.env` (e.g. `1h`, `-1`, `30m`) keeps the model resident so chats don't cold-start; the app forwards it per request for the Ollama provider.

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
