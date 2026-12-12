# Changelog

All notable changes to AURA are recorded here. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versioning is
ad-hoc (`pyproject.toml` version) until a first tagged release.

## [Unreleased]

- Documentation: added `docs/INSTALLATION.md`, `docs/TESTING.md`,
  `docs/SECURITY.md`, `CONTRIBUTING.md`, and this changelog.
- Tests: added `tests/unit/` (router, tool registry, approval policy,
  settings, RAG temp-store, API validation) with negative cases and
  provider mocking.
- Fixed README backend start command (`uvicorn api.main:app`; there is
  no `python -m api.main` entry point).

## [0.2.0] — Standalone release cleanup

Initial GitHub-ready standalone tree derived from the personal AURA
working project. The original project was not modified.

### Added

- FastAPI backend (`backend/api/`): `/chat` SSE streaming, `/route`
  dry-run routing, `/run-tool`, memory/RAG management endpoints,
  `/system/metrics`, `/system/capabilities`, `/system/health`,
  `/session/debug-flags`, workspace notes/reminders/tasks API,
  optional `POST /voice/transcribe` (faster-whisper, opt-in), and a
  generic `/ws` WebSocket for HUD events.
- Weighted model routing (dense/MoE/hybrid) in `backend/core/router.py`
  driven by `config/settings.py` thresholds; VRAM ledger in
  `backend/models/manager.py`.
- Tool system with auto-discovery (`backend/tools/registry.py`):
  reminders, memory search/write, web/local search, file reader,
  system monitor, code executor, app control (allowlist-based), and
  optional Claude Code delegation.
- Markdown skill loader/resolver (`backend/skills/`) alongside the
  built-in secretary/researcher/advisor Python skills.
- React/Vite frontend (`frontend/`): AuraHUD (Three.js core, streaming
  chat, browser mic/TTS) and Workspace (notes/reminders/tasks).
- Offline evaluation suite (`evals/`) and regression tests (`tests/`).
- `frontend/package-lock.json` for reproducible `npm ci` installs.

### Removed / excluded from this release

- Companion-device (BMO/ESP32) code, assets, and UI wiring — the
  release is the computer-side application only; voice is browser
  mic/TTS plus optional local transcription.
- Job-search/career tools, formatters, markdown document skills, and
  their tests.
- Local runtime data (reminders DB, FAISS indexes, caches, venvs) and
  machine-specific absolute paths; Claude workspace roots are now
  environment-configurable (`AURA_CLAUDE_WORKSPACE`, `AURA_CLAUDE_EXE`,
  …) with safe defaults.
- Personal sample data in persona files was replaced with generic
  sample values.

### Known limitations

- `code_executor` fails closed on Windows (`preexec_fn` unsupported);
  see `docs/SECURITY.md`.
- Single-user, no authentication; backend binds `0.0.0.0:8000` by
  default — see `docs/SECURITY.md` before exposing it anywhere.
- No open-source license has been chosen yet (see README).
