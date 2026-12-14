# Changelog

This file tracks the main changes I've made to AURA. I follow the [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) format, and version numbers currently follow `pyproject.toml` until I create the first tagged release.

## [Unreleased]

- Post-publication cleanup: removed the boot/loading sound asset
  (license/source unverifiable) and its playback code; the loading
  screen animation is unchanged. Removed unused frontend assets
  (`hero.png`, `react.svg`, `vite.svg`, `flora_online.png`).
- Added `requirements-dev.txt` (runtime requirements + `pytest`) for a
  reproducible fresh-clone test workflow; updated installation/testing
  docs to match.
- Replaced the frontend template `README.md` with AURA-specific docs;
  rewrote `backend/tools/app_control/README_INTEGRATION.md` to describe
  the current integrated app-control design; generalized
  `memory/docs/aura_hardware.md` into a reference-configuration note
  without machine-specific details.
- Added GitHub Actions CI (`.github/workflows/ci.yml`): backend tests +
  offline evaluations on Python 3.11, frontend `npm ci` + build on
  Node 20.
- Added unit tests covering the router, tool registry, approval policy, settings, temporary RAG storage, and API validation, including error cases and mocked providers.
- Added `docs/INSTALLATION.md`, `docs/TESTING.md`, `docs/SECURITY.md`, `CONTRIBUTING.md`, and this changelog to make the project easier to set up, test, and contribute to.
- Corrected the backend startup command in the README to use `uvicorn api.main:app`, since `api.main` doesn't provide a `python -m` entry point.

## [0.2.0] — Standalone release cleanup

This release prepares AURA for its first public GitHub release. I separated the computer-side application from my original personal project and cleaned up the repository for other people to install, run, and explore. The original working project remains unchanged.

### Added

- **Backend:** FastAPI endpoints for streaming chat (`/chat`), routing previews (`/route`), tool execution, memory and RAG management, system health and metrics, session debugging, and workspace notes, reminders, and tasks. Added an optional `/voice/transcribe` endpoint using faster-whisper, along with a WebSocket endpoint for HUD events.
- **Model routing:** Weighted routing for dense, MoE, and hybrid models, with configurable thresholds in `config/settings.py` and a VRAM tracking system in `backend/models/manager.py`.
- **Tools:** An auto-discovered tool registry supporting reminders, memory operations, web and local search, file reading, system monitoring, code execution, allowlist-based app control, and optional Claude Code delegation.
- **Skills:** A Markdown skill loader and resolver, alongside built-in Python skills for secretary, researcher, and advisor tasks.
- **Frontend:** A React/Vite interface with AuraHUD, a Three.js-based core, streaming chat, browser microphone and text-to-speech support, and a workspace for managing notes, reminders, and tasks.
- **Evaluation and testing:** An offline evaluation suite in `evals/` and regression tests in `tests/`.
- **Frontend installation:** Added `frontend/package-lock.json` to support reproducible installs with `npm ci`.

### Removed / excluded

- Removed the BMO/ESP32 companion-device code, assets, and UI integration. This release focuses on the computer-side application, using the browser for microphone and text-to-speech features, with optional local speech transcription.
- Left out the job-search and career tools, formatters, Markdown document skills, and their associated tests to keep this release focused on AURA's core functionality.
- Excluded local runtime data, including reminder databases, FAISS indexes, caches, and virtual environments, along with machine-specific absolute paths.
- Made Claude Code workspace settings configurable through environment variables such as `AURA_CLAUDE_WORKSPACE` and `AURA_CLAUDE_EXE`, with safe defaults.
- Replaced personal sample data in persona files with generic examples.

### Known limitations

- The `code_executor` tool fails closed on Windows because its current implementation relies on `preexec_fn`, which isn't supported there. See `docs/SECURITY.md` for details.
- AURA is currently designed for single-user use and has no authentication. The backend binds to `0.0.0.0:8000` by default, so review `docs/SECURITY.md` before exposing it to a network.
- I haven't chosen an open-source license yet. Until I add one, check the README before assuming the project can be reused or redistributed.
