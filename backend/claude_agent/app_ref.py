"""
claude_agent/app_ref.py — process-wide FastAPI app reference for code
paths that need to broadcast Claude progress events over the HUD WebSocket
fan-out (api/websocket.py: broadcast_event) but are not themselves
constructed with `app` in hand.

ToolRegistry._discover() (tools/registry.py) instantiates every Tool
subclass with zero constructor arguments, so ClaudeDelegationTool has no
way to reach `app.state`. This module is the single explicit exception:
main.py's lifespan calls set_app(app) once at startup. If it is never
called, delegation still runs — it just cannot broadcast claude.task_*
progress events, so the Claude panel will not light up for
tool-triggered delegations.
"""
from __future__ import annotations

from typing import Optional

_app = None


def set_app(app) -> None:
    global _app
    _app = app


def get_app() -> Optional[object]:
    return _app
