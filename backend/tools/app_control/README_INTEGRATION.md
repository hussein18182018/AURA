# App Control — integration steps

## 1. Where each file goes

```
AURA/
├── tools/
│   ├── app_control/
│   │   ├── __init__.py          (empty file — just create it)
│   │   ├── apps.yaml
│   │   ├── registry.py
│   │   └── executor.py
│   │
│   └── implementations/
│       └── app_control_tool.py   <- auto-discovered by tools/registry.py
```

Copy `apps.yaml`, `registry.py`, `executor.py` into a new `tools/app_control/`
folder (add an empty `__init__.py` there too), and copy `app_control_tool.py`
into your existing `tools/implementations/`. Nothing else needs to change —
`ToolRegistry._discover()` in `tools/registry.py` already walks every module
under `tools/implementations/` and auto-registers any `Tool` subclass it
finds, so `AppControlTool` becomes available the next time the backend
restarts, with zero orchestrator changes.

## 2. One small addition to `core/response_formatter.py`

So the app-control result renders as a clean confirmation instead of the
model re-paraphrasing raw success/failure JSON, add this next to the
existing `_format_reminder_*` functions:

```python
def _format_app_control(data: dict) -> Optional[str]:
    app = data.get("app", "the app")
    action = data.get("action", "action")
    if data.get("success"):
        return _wrap_aura(f"\u2713 {data.get('message', f'{action} succeeded for {app}')}")
    return _wrap_aura(f"\u2717 {data.get('message', f'Could not {action} {app}')}")
```

And register it in `_FORMATTERS`:

```python
_FORMATTERS = {
    ...,
    "app_control_result": _format_app_control,
}
```

## 3. Dependencies

```
pip install pyyaml psutil --break-system-packages
# optional, needed only for `focus`:
pip install pywin32 --break-system-packages
```

`psutil` is already a dependency elsewhere in this repo (`system_monitor.py`,
`websocket.py`), so it's likely already installed.

## 4. Verify

- `GET /system/capabilities` — `app_control` should show up in `tools.items`
  with `status: "ready"` (or list any missing executables by name, so a
  wrong path in `apps.yaml` is visible instead of silently failing later).
- Try `"open brave"`, `"open steam"`, `"open claude code"` in chat.
- Try `"close steam"` while it's running.
- Try `"focus brave"` (needs pywin32; without it you'll get an honest
  "pywin32 isn't installed" message, not a silent no-op).

## 5. What's deliberately NOT built yet (Phase 2+)

- **`youtube_music: search` / `play`** — actually finding and playing a
  specific song needs either UI automation of the desktop app or a
  Playwright-driven browser flow (search the page, click the first result).
  That's a meaningfully bigger and more fragile piece than "launch an exe" —
  build and test it as its own follow-up once basic open/close/focus is
  confirmed working on your machine.
- **Adapters folder** (`adapters/base.py`, `brave.py`, etc. from your
  original sketch) — not needed yet. `executor.py`'s four generic actions
  (open/open_url/close/focus) cover every app in `apps.yaml` today. Add a
  per-app adapter only when an app needs logic none of those four generic
  actions can express (e.g. Steam's `open_game`) — YAGNI until then.
- **Valorant's anti-cheat driver** may block `psutil`/`pywin32` from seeing
  or focusing its window while a match is running — untested, worth
  verifying before relying on `focus`/`close` for it specifically.
