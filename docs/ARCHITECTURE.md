# AURA Architecture

## Overview

AURA is a single-process, local-first AI assistant backend with a React frontend (AuraHUD). The architecture emphasizes:

- **Single coherent reasoning system** — Not a multi-agent framework; one Orchestrator coordinates everything
- **Local-first inference** — Ollama runs models on your GPU; no cloud API keys required
- **Explicit tool/skill boundaries** — Tools are registered, matched by regex, and executed in chains
- **Scoped skills** — Secretary/Researcher/Advisor are prompt+tool whitelists, not separate models

## Component Diagram

```mermaid
graph TD
    Client[Client: AuraHUD / curl] --> API[FastAPI: /chat, /route, /ws]
    API --> Orchestrator[Orchestrator.handle_stream]
    
    Orchestrator --> Planning[Planning Step<br/>Dense Model]
    Orchestrator --> Skills[Skill Execution]
    Orchestrator --> ToolMatch[ToolRegistry.match]
    Orchestrator --> Memory[RAG Retrieval]
    Orchestrator --> Router[Router.score]
    Orchestrator --> Generation[Model Generation]
    
    Skills --> Secretary[Secretary Skill<br/>memory_search, reminder_*]
    Skills --> Researcher[Researcher Skill<br/>web_search, local_search]
    Skills --> Advisor[Advisor Skill<br/>reasoning only]
    
    ToolMatch --> Tools[Tool Implementations]
    Tools --> ReminderTools[Reminder Add/List/Complete/Update]
    Tools --> SearchTools[Web/Local/File Search]
    Tools --> SystemTools[System Monitor]
    Tools --> CodeTools[Code Executor]
    Tools --> MemoryTools[Memory Search/Write]
    Tools --> AppTools[App Control]
    Tools --> ClaudeTools[Claude Delegation (optional)]
    
    Memory --> FAISS[FAISS Vector Store]
    Memory --> Embedder[Sentence Transformers]
    
    Router --> DenseModel[Dense Model<br/>qwen3:8b]
    Router --> MoEModel[MoE Model<br/>qwen3:14b]
    Router --> Hybrid[Hybrid: MoE→Dense]
    
    Generation --> Ollama[Ollama HTTP API]
    
    Orchestrator --> EventBus[EventBus<br/>WebSocket fan-out]
    EventBus --> HUD[AuraHUD WebSocket]
```

## Core Modules

### `config/settings.py`
Centralized Pydantic Settings with `AURA_` env prefix. All runtime knobs:
- Model tags, context windows, sampling params
- Routing thresholds (moe_threshold, hybrid_threshold, memory_score_floor)
- VRAM ledger (total, safety_margin, per-model allocations)
- Server config (host, port, CORS)
- Optional Claude delegation env vars (`AURA_CLAUDE_*`) are read by `claude_agent` directly

### `core/orchestrator.py` — The Brain
Single entry point: `handle_stream(query, session, pre_context) → AsyncIterator[str]`

**Flow:**
1. **Clarification check** — Resume paused tool chains
2. **Identity fast-path** — Keyword match for "who are you"/"what can you do" → single dense call
3. **Planning** — Dense model classifies into skill plan (researcher/secretary/advisor)
4. **Skill execution** — Run each skill with scoped tools/memory
5. **Tool routing** — `ToolRegistry.match()` by regex triggers
6. **Memory retrieval** — RAG chunks above `memory_score_floor`
7. **Routing decision** — Weighted score → dense/moe/hybrid
8. **Generation** — Stream tokens from chosen model
9. **Session update** — Record turn, update sticky state

### `core/router.py` — Weighted Routing
Four signals blended:
```
score = 0.4*complexity + 0.3*multi_step + 0.2*memory_need + 0.1*tool_need
```
- **complexity** — Reasoning verb density + length + question marks
- **multi_step** — Enumerations, "then", conditionals, multiple '?'
- **memory_need** — `MEMORY_TRIGGER_RE` match
- **tool_need** — `TOOL_HINT_RE` match

Thresholds from settings:
- `< moe_threshold` → dense
- `moe_threshold ≤ score < hybrid_threshold` → moe
- `≥ hybrid_threshold` → hybrid

Session stickiness: if `sticky_reasoning()` and score would drop below moe_threshold, pin to moe_threshold.

### `core/session.py` — Conversation State
Per-session `Session` with:
- `history: list[Turn]` — role, text, route, timestamp
- `state: SessionState` — mode (chat/reasoning/tool_chain), step_count, active_tool_chain
- `debug_flags` — force_moe, disable_tools, disable_rag
- `pending_clarification` — pause→clarify→resume state machine
- `clarification_history` — resolved clarification audit trail

`SessionStore` — in-process dict keyed by session_id.

### `core/events.py` — EventBus
Async pub/sub for real-time telemetry:
- `subscribe()` → asyncio.Queue per WebSocket
- `emit(step, message, route, data, confidence)` → agent_step events
- Steps: routing, planning, tool, model, memory, token, done, error
- Capability status tracking (active/idle) for HUD orb

### `core/fusion.py` — Hybrid Generation
`hybrid_stream()`:
1. MoE generates full draft (non-streamed)
2. Dense refines draft → streams final tokens
3. User sees only Dense stream; draft included in trace

### `core/response_formatter.py` — Structured Output
Maps `ToolResult.response_type` → user-facing strings:
- `reminder_created/list/completed/updated/select/need_title`
- `app_control_result`
- `clarification_required`
Returns `None` for unrecognized types → model summarization fallback.

## Model Layer

### `models/dense_model.py` & `moe_model.py`
Thin async wrappers around Ollama `/api/chat` streaming:
- `_build_messages()` — system prompt + recent history + context + user query
- `stream()` — yields tokens as they arrive
- `generate()` — collects full response
- Explicit sampling params (temperature, top_p) from settings
- `DenseModel.refine()` — used in hybrid mode

### `models/manager.py` — VRAM Ledger
Logical VRAM tracker for RTX 3060 12GB:
- Dense + embedding always resident
- MoE loads on demand, unloads after `moe_idle_unload_seconds`
- Priority queue: dense=10, embedding=9, moe=7
- Warm-loads MoE with 1-token ping
- Falls back to reduced footprint if VRAM full

### `models/embeddings.py`
SentenceTransformer wrapper (`all-MiniLM-L6-v2`, 384-dim). Used by RAG.

## Tool System

### `tools/base_tool.py` — Interface
```python
class Tool(ABC):
    name: str
    description: str
    trigger_patterns: list[str]  # regexes
    
    async def run(query, session, input_data) -> ToolResult
```

`ToolResult`:
- `output: str` — human-readable
- `data: dict` — structured payload
- `needs_summary: bool` — False = output is final
- `status: ok|error|clarification_required`
- `requires_followup/next_tool` — for chaining
- `response_type` — for formatter lookup

### `tools/registry.py` — Discovery & Execution
- Auto-discovers `Tool` subclasses in `tools/implementations/`
- `match(query)` — first tool whose trigger_patterns match
- `match_from(query, allowed_names)` — skill-scoped matching
- `run_chain(tool, query, session)` — executes tool, follows `requires_followup` links

### Built-in Tools (`tools/implementations/`)
| Tool | Triggers | Purpose |
|------|----------|---------|
| `reminder_add/list/complete/update` | "remind me", "add reminder", "show reminders" | Reminder CRUD |
| `due_today` | (internal) | Background poll |
| `memory_search` | "search my notes", "what did I say" | RAG retrieval |
| `memory_write` | "remember this", "save this" | Index into RAG |
| `web_search` | "search web", "find price", "latest news" | duckduckgo-search |
| `local_search` | "search my docs" | RAG + file indexing chain |
| `file_reader` | file paths in query | PDF/CSV/TXT parsing |
| `system_monitor` | "system stats", "gpu", "vram" | psutil + pynvml |
| `code_executor` | "run code", "execute python" | Subprocess with limits |
| `app_control` | "open notepad", "close chrome" | Windows app launch/close |
| `claude_delegation` | "use claude to..." | Optional Claude Code CLI delegation |

## Skill System

### `skills/base_skill.py` — Contract
```python
@dataclass
class Skill:
    name: str
    description: str          # for planner
    system_prompt: str        # merged with persona
    allowed_tools: list[str]  # tool names from registry
    memory_namespace: str|None  # scopes RAG retrieval
```

### Python Skills (`skills/*.py`)
| Skill | Tools | Namespace | Purpose |
|-------|-------|-----------|---------|
| `secretary` | memory_search/write, reminder_* | secretary | Memory, reminders, preferences |
| `researcher` | web_search, local_search | research | External/current facts |
| `advisor` | (none) | None | Reasoning over gathered facts |

### Markdown Skills (`skills/md/**/SKILL.md`)
Discovered at startup via `skills/loader.py`. Same contract, defined in Markdown frontmatter + body.

### `skills/planner.py` — Intent Classification
Single dense-model call with `PLANNER_SYSTEM_PROMPT` → structured plan:
```json
[{"skill": "researcher"}, {"skill": "secretary"}]
```
Deduped at runtime. Short-circuits if single formatted tool result.

## Memory / RAG

### `memory/rag.py` — Retrieval-Augmented Generation
- `index_document(text, source, namespace)` → chunks → embed → FAISS add
- `retrieve(query, k, namespace)` → cosine search → `RetrievedChunk(score, used, reason)`
- `used = score >= memory_score_floor` (default 0.35)
- `build_context_block(chunks, max_chunks)` → `[MEMORY CONTEXT]` block for prompts
- `rebuild()` — clear + re-index `knowledge_dir`
- `sync()` — incremental by mtime

### `memory/vector_store.py` — FAISS Wrapper
- `VectorStore(dim, path)` — persists index + metadata (numpy + JSON)
- `add(vectors, metas)`, `search(qvec, k)`, `ntotal()`, `list_sources()`
- Sync state tracking for incremental updates
- Falls back to brute-force numpy if FAISS unavailable

### `memory/chunking.py` — Text Chunking
Token-aware chunking with overlap (default 500/50 tokens).

### `memory/extraction.py` — Document Text Extraction
PDF (pypdf), DOCX (python-docx), TXT/MD, HTML (bs4), CSV, RTF, YAML.

### `memory/reminders.py` — SQLite Reminders
- `reminders` table (id, text, due_date, time_str, completed, created_at)
- `workspace_reminder_meta` — companion table for priority, tags, recurrence, snooze
- `ReminderService` — CRUD + due_today polling

## Persona System

### `persona/behavior.py` — Prompt Builders
- `build_persona_prompt()` — Full prompt for normal requests
- `build_identity_prompt()` — Scoped prompt for identity questions
- Loads: `identity.json`, `personality.json`, `style.json`, `preferences.json`, `user_context.json`
- `_CAPABILITY_LINES` — Explicit capability statement (corrects model's "I lack access" hedging)

### Persona Data Files
| File | Purpose |
|------|---------|
| `identity.json` | Name, role, purpose, capabilities, limitations, goals |
| `personality.json` | Tone, verbosity, humor, response_diversity |
| `style.json` | Name, tone, address_style, verbosity, confidence_style |
| `preferences.json` | user_name, units, currency, detail_level |
| `user_context.json` | Structured user profile (location, role, tech_stack) |

## Frontend Communication

### REST Endpoints (`api/routes.py`)
| Endpoint | Purpose |
|----------|---------|
| `POST /chat` | SSE token stream |
| `POST /route` | Dry-run router |
| `POST /run-tool` | Direct tool invocation |
| `POST /memory/search/index/rebuild/sync` | RAG management |
| `GET /memory/stats/list/sources/debug` | Diagnostics |
| `GET /system/metrics` | GPU/CPU/RAM + VRAM ledger |
| `GET /system/capabilities` | Tool/skill registry status |
| `POST /session/debug-flags` | Toggle force_moe/disable_tools/disable_rag |
| `GET /system/health` | Component health check |

### WebSocket (`api/websocket.py`)
- `/ws` — Single endpoint for all real-time events
- `agent_step` events from EventBus (routing, tool, model, memory, token, done)
- Raw HUD events via `broadcast_event()` (e.g. `claude.task_*` progress/results)
- HUD registration via `hud.hello` message; `ping` keepalive

### Frontend (AuraHUD)
- React + Vite + Three.js orbital core visualization
- Connects to `/ws` for live telemetry
- Streams `/chat` via fetch + ReadableStream (SSE)
- Workspace tab for notes/reminders/tasks (local SQLite via `/workspace` API)

## Design Decisions

| Decision | Rationale |
|----------|-----------|
| Single Orchestrator, not multi-agent | 12GB VRAM can't fit multiple resident models; prompt scoping is cheaper |
| Regex tool matching, not LLM function calling | Deterministic, no hallucination, works with any model |
| FAISS CPU, not GPU | Index fits in RAM; GPU FAISS adds complexity for marginal gain |
| SQLite for reminders/sessions | Zero-config, portable, sufficient for single-user |
| WebSocket + SSE, not pure WS | SSE simpler for streaming tokens; WS for bidirectional events |
| Scoped skills via tool whitelist | Prevents tool misuse; clear capability boundaries |
| Clarification flow (pause→ask→resume) | Safe execution for destructive/ambiguous tools |
| VRAM ledger (logical) | Ollama owns GPU memory; ledger prevents OOM by gating loads |

## Data Flow Summary

```
User Query
    │
    ▼
Orchestrator.handle_stream()
    │
    ├─► Clarification? ──► Resume tool chain
    │
    ├─► Identity fast-path? ──► Dense.stream() ──► Done
    │
    ├─► Planning (dense) ──► Skill plan
    │       │
    │       ├─► For each skill:
    │       │     ├─► Scoped memory retrieval
    │       │     ├─► match_from(allowed_tools) → tool
    │       │     └─► run_chain() → ToolResult(s)
    │       │
    │       └─► Single formatted result? ──► Return immediately
    │
    ├─► Tool match (global) ──► run_chain() → result
    │       └─► Formatted? ──► Return
    │       └─► needs_summary? ──► Dense summarizes
    │
    ├─► Memory retrieval (RAG) ──► context block
    │
    ├─► Router.score() ──► dense | moe | hybrid
    │
    └─► Generation ──► Stream tokens ──► Done
```

## Extension Points

1. **New Tool** — Drop `Tool` subclass in `tools/implementations/`; auto-discovered
2. **New Skill** — Python: add to `skills/registry.py`; Markdown: add `SKILL.md` under `skills/md/`
3. **New Model Provider** — Implement `stream()`/`generate()` interface; wire in Orchestrator
4. **New Memory Namespace** — Add to skill's `memory_namespace`; RAG filters automatically
5. **New Response Formatter** — Add to `_FORMATTERS` dict in `response_formatter.py`