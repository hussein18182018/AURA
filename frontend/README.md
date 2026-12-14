# AURA Frontend

React + Vite + Three.js UI for the AURA local-first assistant.

- `src/AuraHUD.jsx` — main chat HUD: Three.js orbital/core visualization,
  SSE-streamed chat (`POST /chat`), live telemetry over WebSocket
  (`ws://localhost:8000/ws`), system/memory status panels, browser
  microphone input with speech recognition, text-to-speech output, and
  optional voice transcription via `POST /voice/transcribe`.
- `src/Workspace.jsx` — workspace view for notes, reminders, and tasks
  backed by the backend `/workspace` API (local SQLite).
- `src/App.jsx` / `src/main.jsx` — app shell and entry point switching
  between the HUD and the workspace.

## Prerequisites

- Node.js 18+ and npm
- The AURA backend running (`uvicorn api.main:app` from `backend/`,
  default `http://localhost:8000`) for any API-backed functionality

## Install

```bash
npm ci
```

This installs the exact dependency versions from `package-lock.json`.

## Development

```bash
npm run dev
```

Vite serves the app at `http://localhost:5173` (the backend's default
CORS allowlist includes this origin).

## Production build

```bash
npm run build
npm run preview
```

`npm run build` outputs to `dist/`; `npm run preview` serves that
build locally for a smoke test. Note the bundle is large (Three.js);
Vite warns about chunk size — this is expected and non-fatal.

## Lint

```bash
npm run lint
```

## Configuration

There are no frontend environment variables. The backend address is
hardcoded for local development:

- `API_BASE = "http://localhost:8000"` and `WS_URL =
  "ws://localhost:8000/ws"` in `src/AuraHUD.jsx`
  (Workspace uses the same backend origin).

If you run the backend on a different host/port, update those
constants (and the backend CORS/`AURA_HOST`/`AURA_PORT` settings
accordingly).

See the repository root `README.md` and `docs/INSTALLATION.md` for the
full setup.
