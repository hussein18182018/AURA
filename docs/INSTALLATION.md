# Installation

AURA is a local-first application: a Python/FastAPI backend plus a
React/Vite frontend. LLM inference runs on your own machine via
[Ollama](https://ollama.com); no cloud API keys are required for the
core features.

## Prerequisites

| Requirement | Notes |
|-------------|-------|
| Python 3.11+ | Backend runtime |
| Node.js 18+ and npm | Frontend build/dev server |
| Ollama | Required for chat generation. Pull the default models (see below) |
| GPU (optional) | Developed/tested on Windows 11 with an NVIDIA RTX 3060 12GB (`pynvml` is used for VRAM telemetry). CPU-only works but model loading/generation will be much slower |

## 1. Backend

From the repository root:

```bash
cd backend
python -m venv .venv

# Windows (PowerShell/CMD)
.venv\Scripts\activate
# Windows (Git Bash)
source .venv/Scripts/activate
# Linux/macOS
source .venv/bin/activate

pip install -r ../requirements.txt
```

For development/testing, install the dev requirements instead (this
includes the runtime requirements plus `pytest`), from the repository
root:

```bash
pip install -r requirements-dev.txt
```

Optional lint/type tooling (`ruff`, `mypy`) is declared in the
`[project.optional-dependencies] dev` group in `pyproject.toml`
(`pip install -e ".[dev]"`) and is not needed to run the app or tests.

Dependency notes: `pydantic`/`pydantic-settings` are used directly
(request models in `backend/api/`, `Settings` in
`backend/config/settings.py`), and `faiss-cpu` is used directly by
`backend/memory/vector_store.py` — all three are genuine runtime
dependencies, not transitive-only.

Note: the first RAG/embeddings use downloads the
`sentence-transformers/all-MiniLM-L6-v2` model (handled by the
`sentence-transformers` library), so the first run needs network access.

## 2. Configuration

Copy the template and adjust as needed:

```bash
cp .env.example .env
```

All settings are environment variables prefixed with `AURA_` (see
`backend/config/settings.py`); defaults work for a local Ollama on
`http://localhost:11434` with models `qwen3:8b` (dense) and `qwen3:14b`
(MoE):

```bash
ollama pull qwen3:8b
ollama pull qwen3:14b
```

Optional integrations (voice transcription via `faster-whisper`, and
Claude Code delegation) are **disabled unless configured** — see the
comments in `.env.example` (`AURA_WHISPER_MODEL`, `AURA_CLAUDE_EXE`).

> Never commit your real `.env`; it is covered by `.gitignore`.

## 3. Run the backend

From the `backend/` directory:

```bash
uvicorn api.main:app --host 0.0.0.0 --port 8000
```

- REST/SSE API: `http://localhost:8000`
- WebSocket: `ws://localhost:8000/ws`
- Health check: `GET /system/health` (reports backend, Ollama, FAISS,
  and orchestrator status; components report `false` rather than
  crashing when Ollama or the embedding model is unavailable)

There is no `python -m api.main` entry point — use `uvicorn` as above.

## 4. Run the frontend

From the repository root:

```bash
cd frontend
npm ci          # reproducible install from package-lock.json
npm run dev     # Vite dev server at http://localhost:5173
```

Production build:

```bash
npm run build
npm run preview
```

## 5. Verify

1. Open `http://localhost:5173` — the AuraHUD should load.
2. Visit `http://localhost:8000/system/health` — expect `"backend": true`
   (and `"ollama": true` once Ollama is running with the models pulled).
3. Send a chat message in the HUD.

## Troubleshooting

- **`/chat` replies that the reasoning engine is unreachable** — Ollama
  is not running or the configured models are not pulled. Check
  `ollama list` and `AURA_OLLAMA_HOST` in `.env`.
- **Frontend loads but WebSocket will not connect** — make sure the
  backend is running on port 8000 and no firewall is blocking it.
- **Bindings/security** — the backend binds `0.0.0.0:8000` by default
  with no authentication. For local-only use set `AURA_HOST=127.0.0.1`
  (see `docs/SECURITY.md`).
- **`code_executor` tool errors on Windows** — this is a known
  limitation documented in `docs/SECURITY.md`; the tool fails closed
  with an error instead of running code.
