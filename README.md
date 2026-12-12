# AURA — Adaptive Unified Reasoning Agent

A personal, local-first AI assistant running on your hardware. AURA combines conversation, reasoning, long-term memory, tool use, and browser-based voice input/output.

## ✨ Features (Implemented)

- **Multi-model routing** — Automatic selection between fast dense model, reasoning MoE model, and hybrid (MoE draft + dense refine) based on query complexity
- **Local-first LLMs** — Runs on Ollama with local models (qwen3:8b, qwen3:14b, or your preferred tags); no cloud API keys required
- **Long-term memory (RAG)** — Semantic search over indexed documents with FAISS; incremental sync and rebuild endpoints
- **Tool execution** — Extensible tool registry with chaining support; built-in tools for reminders, web search, file reading, system monitoring, code execution, and memory management
- **Skill-based planning** — Secretary (memory/reminders), Researcher (web/local search), Advisor (reasoning/recommendations) skills with tool whitelists
- **Session management** — Per-conversation state with reasoning-mode stickiness, clarification flow (pause→ask→resume), and debug flags
- **WebSocket streaming** — Real-time token streaming via SSE; live telemetry events for HUD visualization
- **Browser voice** — Optional microphone transcription (`POST /voice/transcribe`, via optional `faster-whisper`) and browser text-to-speech output
- **Claude Code delegation (optional)** — Explicit "Use Claude to…" tool for coding/file tasks via a locally installed Claude Code CLI (configure with `AURA_CLAUDE_EXE`; see `.env.example`)
- **Workspace** — Local notes, reminders, and scheduled tasks via the `/workspace` API
- **System monitoring** — Real-time GPU/CPU/RAM/VRAM metrics via `/system/metrics`

## 🏗 Architecture Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                        AURA Backend                             │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────────────────┐  │
│  │   FastAPI   │  │  WebSocket  │  │      Orchestrator       │  │
│  │   REST API  │  │   /ws       │  │  (core/orchestrator.py) │  │
│  └──────┬──────┘  └──────┬──────┘  └───────────┬─────────────┘  │
│         │                │                     │                │
│         ▼                ▼                     ▼                │
│  ┌─────────────────────────────────────────────────────────┐    │
│  │                    Core Components                      │    │
│  │  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌────────────┐  │    │
│  │  │  Dense   │ │   MoE    │ │  Router  │ │   Memory   │  │    │
│  │  │  Model   │ │  Model   │ │          │ │   (RAG)    │  │    │
│  │  └──────────┘ └──────────┘ └──────────┘ └────────────┘  │    │
│  │  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌────────────┐  │    │
│  │  │  Tool    │ │  Skills  │ │ Session  │ │   Model    │  │    │
│  │  │ Registry │ │(Sec/Res/ │ │  Store   │ │  Manager   │  │    │
│  │  │          │ │  Adv)    │ │          │ │  (VRAM)    │  │    │
│  │  └──────────┘ └──────────┘ └──────────┘ └────────────┘  │    │
│  └─────────────────────────────────────────────────────────┘    │
└─────────────────────────────────────────────────────────────────┘
                              │
                    ┌─────────┴
                    ▼
            ┌───────────────┐
            │  AuraHUD      │
            │  (React/Vite) │
            └───────────────┘
```

### Request Flow

1. **HTTP POST `/chat`** or **WebSocket** → `Orchestrator.handle_stream()`
2. **Planning** (optional) — Dense model classifies intent into skill plan
3. **Skill execution** — Runs scoped tools/memory per skill whitelist
4. **Tool routing** — `ToolRegistry.match()` selects tool by regex triggers
5. **Memory retrieval** — RAG retrieves relevant chunks above score floor
6. **Model routing** — Weighted score (complexity, multi-step, memory, tool) → dense/moe/hybrid
7. **Generation** — Stream tokens from chosen model path
8. **Response formatting** — Structured tool results rendered via `response_formatter.py`

## 🛠 Technology Stack

| Layer | Technology |
|-------|------------|
| Backend | Python 3.11+, FastAPI, Uvicorn |
| LLMs | Ollama (local), qwen3:8b (dense), qwen3:14b (MoE) |
| Embeddings | sentence-transformers/all-MiniLM-L6-v2 |
| Vector Store | FAISS (CPU) with numpy fallback |
| Frontend | React 19, Vite, Three.js, Lucide React |
| Real-time | WebSocket + SSE |
| Tools | duckduckgo-search, pynvml, psutil, pypdf, python-docx |

## 📋 Prerequisites

- **Python 3.11+**
- **Node.js 18+** (for frontend)
- **Ollama** running locally with models pulled:
  ```bash
  ollama pull qwen3:8b
  ollama pull qwen3:14b
  ollama pull sentence-transformers/all-MiniLM-L6-v2  # (handled by sentence-transformers lib)
  ```
- **NVIDIA GPU** (tested on RTX 3060 12GB) for local model inference
- **Windows 10/11** (primary), Linux/macOS (should work with path adjustments)

## ⚙️ Installation & Setup

### 1. Clone & Configure

```bash
git clone <your-repo-url> aura
cd aura

# Backend
cd backend
python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux/macOS
source .venv/bin/activate

pip install -r ../requirements.txt

# Frontend
cd ../frontend
npm install
```

### 2. Environment Configuration

```bash
# Copy template and customize
cp .env.example .env

# Edit .env with your settings (optional - defaults work for local Ollama)
# AURA_OLLAMA_HOST=http://localhost:11434
# AURA_DENSE_MODEL=qwen3:8b
# AURA_MOE_MODEL=qwen3:14b
```

### 3. Start Services

**Terminal 1 — Backend:**
```bash
cd backend
uvicorn api.main:app --host 0.0.0.0 --port 8000
# Server at http://localhost:8000, WebSocket at ws://localhost:8000/ws
```

**Terminal 2 — Frontend (dev):**
```bash
cd frontend
npm run dev
# Vite dev server at http://localhost:5173
```

**Terminal 2 (alt) — Frontend (production build):**
```bash
cd frontend
npm run build
npm run preview
```

### 4. Verify

- Open http://localhost:5173 (or 3000) → AuraHUD loads
- Check http://localhost:8000/system/health → all components green
- Try a chat message in the HUD

## 🔌 Model Provider Configuration

AURA uses Ollama by default. To use different models:

```bash
# Via environment variables (in .env)
AURA_DENSE_MODEL=llama3.1:8b
AURA_MOE_MODEL=llama3.1:70b  # requires more VRAM
AURA_OLLAMA_HOST=http://localhost:11434
```

The router automatically selects between dense/moe/hybrid based on query complexity. Adjust thresholds in `.env`:

```bash
AURA_MOE_THRESHOLD=0.6      # >= this → MoE
AURA_HYBRID_THRESHOLD=0.85  # >= this → Hybrid (MoE draft + Dense refine)
```

## 🧪 Running Tests

```bash
# From repo root
cd backend

# Install test dependencies
pip install pytest pytest-asyncio pytest-mock

# Run all tests
pytest ../tests -v

# Run specific test file
pytest ../tests/test_reminders.py -v

# Run with coverage (optional)
pytest ../tests --cov=. --cov-report=term-missing
```

### Test Structure

```
tests/
├── test_reminders.py        # Reminder lifecycle regression tests
├── test_workspace.py        # Workspace notes/reminders/tasks
└── test_skills_md.py        # Markdown skill loader tests
```

## 📊 Evaluation Suite

```bash
# Run deterministic offline evaluation
cd evals
python run_evals.py

# Results saved to evals/results/eval_<timestamp>.json
```

### Evaluation Categories

| Category | Description | Method |
|----------|-------------|--------|
| **Routing** | Dense/MoE/Hybrid selection, incl. `force_moe` flag | `Router.score()` with default thresholds |
| **Tool Selection** | Correct tool matched for a query (and no-match greeting) | `ToolRegistry.match()` trigger validation |
| **Tool Execution** | Reminder add/list/complete lifecycle | Real reminder logic on a temporary DB |
| **Skill Resolution** | Lookup by name/task type; missing skill → `None` | `skills.resolver` |
| **Error Handling** | Missing tool/skill lookups return `None` gracefully | Registry/resolver null checks |

> **Note:** Live-model evaluations require running Ollama and are separate from the default offline suite. See `docs/EVALUATION.md` for details.

## 📚 Documentation

- [Architecture](docs/ARCHITECTURE.md) — Component structure, request lifecycle, design decisions
- [Evaluation](docs/EVALUATION.md) — Offline evaluation methodology and categories

## ⚠️ Known Limitations

| Area | Limitation |
|------|------------|
| **Multi-user** | Single-process in-memory session store; no auth/multi-tenancy |
| **GPU support** | VRAM ledger tuned for RTX 3060 12GB; adjust `config/settings.py` for other cards |
| **Persistence** | FAISS index and reminders DB are local files; no distributed sync |
| **Web search** | duckduckgo-search is best-effort; no paid API fallback |
| **Claude delegation** | Optional; requires a local `claude` CLI (PATH or `AURA_CLAUDE_EXE`) with valid auth |
| **Frontend** | Single-page AuraHUD + Workspace; no mobile/responsive optimization |

## 🔒 Security Notes

- **No cloud credentials required** — All LLM inference runs locally via Ollama
- **Tool execution** — Tools run with your user permissions; code executor has timeout/memory limits but no sandbox
- **Approval flow** — Clarification-required tools pause for user confirmation before ambiguous or destructive actions
- **Data privacy** — Conversation history, memory index, and reminders stay on your machine
- **Network** — Backend binds to `0.0.0.0:8000` by default; restrict via firewall or `AURA_HOST=127.0.0.1` for local-only

## 📄 License

This is a **personal learning/portfolio project**. No open-source license is granted at this time. See `LICENSE` decision pending.

---

**AURA v0.2.0** — Built for local-first AI assistance. Not a commercial product.