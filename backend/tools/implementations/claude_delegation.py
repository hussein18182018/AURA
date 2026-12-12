"""
tools/implementations/claude_delegation.py — ClaudeDelegationTool.

REWRITTEN: delegation, status, "open last session", and "continue" all
go through claude_agent.runner's documented headless-streaming / resume
functions — see that module's docstring for the doc citations. No
console-window automation of any kind is reachable from this tool.
"""
from __future__ import annotations

import asyncio
import re
from typing import Optional

from core.session import Session
from tools.base_tool import Tool, ToolResult

_DELEGATE_RE = re.compile(r"\b(?:use|have|get|ask)\s+claude(?:\s+code)?\s+to\b", re.I)
_STATUS_RE = re.compile(
    r"\b(?:show|what'?s|check)\b.{0,20}\bclaude\b.{0,20}\b(delegat\w*|task\w*|status)\b"
    r"|\bclaude\b.{0,10}\b(delegat\w*|task\w*)\b.{0,10}\bstatus\b", re.I,
)
_OPEN_LAST_RE = re.compile(r"\bopen\b.{0,15}\b(?:last|latest|most recent)\b.{0,15}\bclaude\b.{0,10}\bsession\b", re.I)
_CONTINUE_RE = re.compile(r"\bcontinue\b.{0,15}\bclaude\b.{0,15}\b(?:task|session)\b\s*[:\-]?\s*(.*)", re.I | re.S)


def _broadcast(event: dict) -> None:
    try:
        from claude_agent.app_ref import get_app
        app = get_app()
        if app is None:
            print("[Claude Delegation] app_ref not set — skipping HUD broadcast, delegation still runs", flush=True)
            return
        from api.websocket import broadcast_event
        loop = asyncio.get_event_loop()
        loop.create_task(broadcast_event(app, event))
    except Exception as e:  # noqa: BLE001
        print(f"[Claude Delegation] broadcast failed (non-fatal): {e}", flush=True)


def _event_to_progress(event: dict) -> Optional[dict]:
    """Translate one raw Claude stream-json event into a compact
    claude.task_progress payload. Deliberately conservative: only
    surfaces events with genuine signal (init, tool use, text deltas'
    presence, errors) — never fabricates a stage."""
    etype = event.get("type")
    if etype == "system" and event.get("subtype") == "init":
        return {"stage": "Working", "last_action": f"Session started (model resolution per Claude Code defaults)"}
    if etype == "assistant":
        content = event.get("message", {}).get("content", [])
        for block in content:
            if block.get("type") == "tool_use":
                return {"stage": "Working", "last_action": f"Using {block.get('name', 'a tool')}"}
        return {"stage": "Working", "last_action": "Generating response"}
    if etype == "system" and event.get("subtype") == "api_retry":
        return {"stage": "Working", "last_action": f"Retrying API call (attempt {event.get('attempt')})"}
    return None


async def _run_headless_and_report(spec, prompt: str, session: Session, task_id: str, title: str) -> None:
    from claude_agent.delegate import AURA_PROJECT_ROOT as _ROOT
    from claude_agent import sessions as registry
    from claude_agent.runner import run_claude_headless_streaming

    registry.upsert(registry.ClaudeSessionRecord(
        session_id=task_id,  # placeholder key until Claude assigns the real id — see rekey() below
        task_id=task_id, name=title, title=title, prompt=prompt,
        workspace=str(spec.dir_path), status="starting", stage="Starting", last_action="Starting",
    ))
    _broadcast({
        "type": "claude.task_started", "task": title, "session_id": task_id,
        "task_dir": str(spec.dir_path), "stage": "Starting", "title": title,
    })

    real_session_id: Optional[str] = None

    def on_event(event: dict):
        nonlocal real_session_id
        sid = event.get("session_id")
        if sid and real_session_id is None:
            real_session_id = sid
            registry.rekey(task_id, sid)
            _broadcast({"type": "claude.task_rekey", "old_id": task_id, "new_id": sid})
            _broadcast({"type": "claude.task_progress", "session_id": sid,
                        "stage": "Working", "last_action": "Session established"})
        progress = _event_to_progress(event)
        if progress:
            key = real_session_id or task_id
            registry.update_fields(key, status="working", last_event=event.get("type"), **progress)
            _broadcast({"type": "claude.task_progress", "session_id": key, **progress})

    result = await run_claude_headless_streaming(spec.dir_path, prompt, on_event=on_event)

    key = result.session_id or real_session_id or task_id
    # Authoritative file metadata: inspect the task's own workspace directory
    try:
        from claude_agent.sessions import scan_workspace_files
        files = scan_workspace_files(str(spec.dir_path))
    except Exception:
        files = []
    if result.ok:
        registry.update_fields(
            key, status="completed", result=result.text, error=None,
            cost_usd=result.cost_usd, duration_ms=result.duration_ms, num_turns=result.num_turns,
            stage="Completed", last_action="Task completed",
            files=files, files_changed=len(files),
        )
        session.claude_last_task = {"session_id": key, "task": prompt, "ok": True, "text": result.text, "error": None}
        _broadcast({"type": "claude.task_result", "ok": True, "text": result.text, "session_id": key, "stage": "Completed", "last_action": "Task completed", "files": files, "files_changed": len(files)})
    else:
        err_short = (result.error or "Claude delegation failed.")[:200]
        registry.update_fields(key, status="failed", error=result.error, stage="Failed", last_action=err_short, files=files, files_changed=len(files))
        session.claude_last_task = {"session_id": key, "task": prompt, "ok": False, "text": "", "error": result.error}
        _broadcast({"type": "claude.task_result", "ok": False, "text": result.error or "Claude delegation failed.", "session_id": key, "stage": "Failed", "last_action": err_short, "files": files, "files_changed": len(files)})


class ClaudeDelegationTool(Tool):
    name = "claude_delegation"
    description = (
        "Delegates a coding/file task to Claude Code programmatically "
        "(claude -p, streamed), reports delegation status, opens the "
        "last Claude session interactively, or continues an existing "
        "session with a follow-up prompt."
    )
    trigger_patterns = [_DELEGATE_RE.pattern, _STATUS_RE.pattern, _OPEN_LAST_RE.pattern, _CONTINUE_RE.pattern]

    async def run(self, query: str, session: Session, input_data: Optional[dict] = None) -> ToolResult:
        from claude_agent.delegate import TaskSpec, create_task_dir, build_prompt, write_context
        from claude_agent import sessions as registry
        from claude_agent.runner import open_interactive_session, run_claude_headless_streaming
        from pathlib import Path

        if _OPEN_LAST_RE.search(query):
            rec = registry.most_recent()
            if rec is None:
                return ToolResult(output="No Claude sessions recorded yet.", needs_summary=False)
            ok, detail = open_interactive_session(rec["session_id"], Path(rec["workspace"]))
            if not ok:
                return ToolResult(output=f"Couldn't open the session: {detail}", needs_summary=False, status="error")
            return ToolResult(
                output=f"Opened \"{rec['name']}\" (session {rec['session_id']}) interactively in {rec['workspace']}. "
                       f"You can type directly into that window now.",
                needs_summary=False,
            )

        continue_match = _CONTINUE_RE.search(query)
        if continue_match:
            rec = registry.most_recent()
            if rec is None:
                return ToolResult(output="No Claude session to continue.", needs_summary=False)
            follow_up = continue_match.group(1).strip() or "Continue."
            result = await run_claude_headless_streaming(
                Path(rec["workspace"]), follow_up, resume=rec["session_id"],
            )
            key = result.session_id or rec["session_id"]
            if result.ok:
                registry.update_fields(key, status="completed", result=result.text)
                return ToolResult(output=result.text or "Done.", needs_summary=False)
            registry.update_fields(key, status="failed", error=result.error)
            return ToolResult(output=f"Continuation failed: {result.error}", needs_summary=False, status="error")

        is_status = bool(_STATUS_RE.search(query)) and not bool(_DELEGATE_RE.search(query))
        if is_status:
            task = getattr(session, "claude_last_task", None)
            if task is None:
                return ToolResult(output="No Claude delegation started in this session yet.", needs_summary=False)
            if task["ok"] is None:
                line = f"Delegation \"{task['task']}\" (session {task['session_id']}) is still running."
            elif task["ok"]:
                line = f"Delegation \"{task['task']}\" (session {task['session_id']}) completed:\n\n{task['text']}"
            else:
                line = f"Delegation \"{task['task']}\" (session {task['session_id']}) failed:\n\n{task['error']}"
            return ToolResult(output=line, needs_summary=False)

        # ---- new delegation ----
        task_text = _DELEGATE_RE.sub("", query, count=1).strip() or query
        spec = TaskSpec(mode="build", task_text=task_text)
        create_task_dir(spec)
        prompt = build_prompt(spec)
        write_context(spec, prompt)
        from claude_agent.sessions import generate_title as _gen_title
        title = _gen_title(task_text)
        # Use the UUID session_id as placeholder key (stable, unique); slug is just for the dir name
        placeholder_id = spec.session_id
        session.claude_last_task = {"session_id": placeholder_id, "task": task_text, "ok": None, "text": "", "error": None}
        asyncio.create_task(_run_headless_and_report(spec, prompt, session, placeholder_id, title))

        return ToolResult(
            output=f"Delegating to Claude Code: \"{task_text}\"\n\nWorkspace: {spec.dir_path}\n"
                   f"Watch the Claude panel for progress — this streams live, no manual typing required.",
            needs_summary=False,
        )