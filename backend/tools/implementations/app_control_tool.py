"""
tools/implementations/app_control_tool.py — AppControlTool.

Lets AURA open/close/focus a small, explicitly-registered set of desktop
applications (see tools/app_control/apps.yaml) instead of ever generating
and running an arbitrary shell command. Auto-discovered by
tools/registry.py's ToolRegistry._discover() the same way every other
tool in tools/implementations/ is — no orchestrator changes needed.

    AURA /chat -> Orchestrator -> ToolRegistry.match() -> AppControlTool
        -> AppRegistry (validate app + action) -> executor.perform()
        -> Windows

Trigger patterns are built FROM the registry at construction time, so
adding an app to apps.yaml is enough to make AURA recognize
"open/close/focus <app>" — no Python edits required for a new app.

---- claude_code special case (added this pass) ----

`claude_code` is registered in apps.yaml purely so "open Claude Code" /
"open Claude" / "open Claude terminal" resolve to a known app and don't
fall through as unrecognized. But its "open" action does NOT go through
executor.perform() like every other app — that generic path would launch
a bare, unmanaged `claude` process via subprocess, completely outside
claude_agent's session registry (claude_agent/sessions.py). That means no
session_id capture, no HUD claude.task_* events, and no way to later
--resume it — a second, invisible way to start Claude alongside the
managed ClaudeDelegationTool path.

Instead, "open Claude Code" here reuses the EXACT SAME managed mechanism
ClaudeDelegationTool's own "open last Claude session" phrase already
uses: claude_agent.sessions.most_recent() + claude_agent.runner.
open_interactive_session(). This is deliberately not "start a brand new
session" — no code path for that exists yet (every session currently
gets created via a headless delegation call first) — so "open Claude
Code" means "give me an interactive window into the most recent managed
session," same as saying "open my last Claude session." If no session
exists yet, the user is told to delegate a task first rather than a
bare terminal silently spawning outside the registry.
"""
from __future__ import annotations

import re
from typing import Optional

from core.session import Session
from tools.base_tool import Tool, ToolResult
from tools.app_control.registry import AppRegistry, ActionNotAllowedError
from tools.app_control import executor

# canonical action -> phrases that indicate it. Order matters for the
# parse below (longer/more specific phrases should be checked first).
_ACTION_PHRASES = {
    "close": ["close", "quit", "exit"],
    "focus": ["focus", "switch to", "bring up", "bring to front"],
    "open": ["open", "launch", "start"],
}
_PHRASE_TO_ACTION = {
    phrase: action for action, phrases in _ACTION_PHRASES.items() for phrase in phrases
}

# Must match the key used for this app in apps.yaml.
_CLAUDE_CODE_APP_KEY = "claude_code"


class AppControlTool(Tool):
    name = "app_control"
    description = (
        "Opens, closes, or focuses a small set of explicitly registered "
        "desktop apps (tools/app_control/apps.yaml) — never runs an "
        "arbitrary command."
    )

    def __init__(self):
        self.registry = AppRegistry.load()
        self.trigger_patterns = self._build_trigger_patterns()

    def _build_trigger_patterns(self) -> list[str]:
        aliases = self.registry.all_aliases()
        if not aliases:
            return []
        action_alt = "|".join(re.escape(p) for p in _PHRASE_TO_ACTION)
        app_alt = "|".join(re.escape(a) for a in sorted(aliases, key=len, reverse=True))
        # e.g. \b(?:open|launch|...)\b[^.?!\n]{0,40}\b(?:brave|steam|...)\b
        return [rf"\b(?:{action_alt})\b[^.?!\n]{{0,40}}\b(?:{app_alt})\b"]

    @property
    def status(self) -> str:
        missing = self.registry.missing_executables()
        if missing:
            return f"ready ({len(missing)} app(s) not found on this machine: {', '.join(missing)})"
        return "ready"

    def _parse(self, query: str) -> tuple[Optional[str], str]:
        low = query.lower()
        action = "open"  # default — "AURA, Brave" alone should just open it
        for phrase, canon in sorted(_PHRASE_TO_ACTION.items(), key=lambda kv: -len(kv[0])):
            if re.search(rf"\b{re.escape(phrase)}\b", low):
                action = canon
                break
        app_key = self.registry.resolve_alias(low)
        return app_key, action

    async def _open_claude_code(self) -> ToolResult:
        """Managed alternative to executor.perform() for claude_code's
        "open" action — see the module docstring for why this exists.
        Reuses claude_agent's own registry/runner, exactly like
        ClaudeDelegationTool's "open last session" phrase does, so App
        Control can never create a Claude process the session registry
        doesn't know about."""
        from claude_agent import sessions as registry
        from claude_agent.runner import open_interactive_session
        from pathlib import Path

        rec = registry.most_recent()
        if rec is None:
            return ToolResult(
                output=(
                    "There's no Claude session to open yet. Say something like "
                    "\"use Claude to...\" to start one first."
                ),
                status="error",
                needs_summary=False,
                data={
                    "type": "app_control_result", "success": False,
                    "app": _CLAUDE_CODE_APP_KEY, "action": "open",
                    "error": "no_session",
                },
                response_type="app_control_result",
            )

        ok, detail = open_interactive_session(rec["session_id"], Path(rec["workspace"]))
        if not ok:
            return ToolResult(
                output=f"Couldn't open Claude Code: {detail}",
                status="error",
                needs_summary=False,
                data={
                    "type": "app_control_result", "success": False,
                    "app": _CLAUDE_CODE_APP_KEY, "action": "open",
                    "error": "launch_failed", "message": detail,
                },
                response_type="app_control_result",
            )

        return ToolResult(
            output=f"Opened Claude Code — session \"{rec.get('title') or rec.get('name')}\" in {rec['workspace']}.",
            needs_summary=False,
            data={
                "type": "app_control_result", "success": True,
                "app": _CLAUDE_CODE_APP_KEY, "action": "open",
                "message": f"Opened session {rec['session_id']}.",
            },
            response_type="app_control_result",
        )

    async def run(
        self, query: str, session: Session, input_data: Optional[dict] = None
    ) -> ToolResult:
        app_key, action = self._parse(query)

        if app_key is None:
            return ToolResult(
                output="I don't recognize that app — it isn't in the registry yet.",
                status="error",
                needs_summary=False,
                data={"type": "app_control_result", "success": False, "error": "app_not_registered"},
                response_type="app_control_result",
            )

        app = self.registry.get(app_key)

        try:
            self.registry.check_action_allowed(app_key, action)
        except ActionNotAllowedError as e:
            return ToolResult(
                output=str(e),
                status="error",
                needs_summary=False,
                data={
                    "type": "app_control_result", "success": False,
                    "app": app_key, "action": action, "error": "action_not_allowed",
                },
                response_type="app_control_result",
            )

        # claude_code's "open" never touches the generic executor — see
        # _open_claude_code()'s docstring. Every other app/action is
        # unaffected and still goes through executor.perform() exactly
        # as before.
        if app_key == _CLAUDE_CODE_APP_KEY and action == "open":
            return await self._open_claude_code()

        result = await executor.perform(app, action)

        return ToolResult(
            output=result["message"],
            status="ok" if result["success"] else "error",
            needs_summary=False,
            data={"type": "app_control_result", **result, "app": app_key, "action": action},
            response_type="app_control_result",
        )