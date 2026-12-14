# App Control — current integration notes

App control is fully integrated into standalone AURA; no manual setup
steps remain. This note records how the pieces fit together so future
changes keep the same boundaries.

## Layout

```
backend/tools/
├── app_control/
│   ├── apps.yaml        # allowlist: apps + aliases + permitted actions
│   ├── registry.py      # AppRegistry: the single validation point
│   ├── executor.py      # the only module that touches the OS
│   └── README_INTEGRATION.md  (this file)
└── implementations/
    └── app_control_tool.py   # auto-discovered by tools/registry.py
```

`ToolRegistry._discover()` registers any `Tool` subclass under
`tools/implementations/`, so `AppControlTool` needs no wiring. Its
trigger patterns are built from `apps.yaml` aliases at startup —
adding an app (or alias) to `apps.yaml` is enough for AURA to
recognize "open/close/focus \<app\>".

## Flow and safety boundary

```
chat → Orchestrator → ToolRegistry.match() → AppControlTool
     → AppRegistry (app exists? action allowed for that app?)
     → executor.perform(app, action) → OS
```

- The model never supplies a shell command. `AppControlTool` resolves
  the app by alias and the action by phrase, `AppRegistry` rejects
  unknown apps (`AppNotFoundError`) and disallowed actions
  (`ActionNotAllowedError`), and only then does `executor.py` act.
- Results render through the `app_control_result` formatter in
  `backend/core/response_formatter.py`.
- `GET /system/capabilities` surfaces `app_control` status, including
  allowlisted apps whose executable path does not exist on this
  machine (`AppRegistry.missing_executables()`).

## Claude Code entry

`claude_code` in `apps.yaml` intentionally has **no** `executable` or
`command`: "open Claude Code" is special-cased in `AppControlTool` to
`claude_agent.runner.open_interactive_session()` against the most
recent managed Claude session. Do not add a bare launch command for
it — that would spawn an unmanaged process outside the session
registry. See `docs/SECURITY.md`.

## Dependencies

`PyYAML` and `psutil` (both in `requirements.txt`). The `focus`
action additionally uses `pywin32` on Windows when available and
degrades to an honest error without it; `pywin32` is not a hard
dependency.

## Deliberately not built

- **`youtube_music` search/play:** `apps.yaml` allows only `open` /
  `open_url` for YouTube Music. Finding and playing a specific song
  would need desktop UI automation or a browser-automation flow; it
  is intentionally not faked with a one-line action.
- **Per-app adapters:** the generic `open` / `open_url` / `close` /
  `focus` actions cover every allowlisted app today. Add a per-app
  adapter only when an app needs logic none of those can express.
- **Game anti-cheat windows (e.g. VALORANT):** process/window focus
  operations may be blocked while a match is running; treat
  `focus`/`close` for such apps as best-effort.
