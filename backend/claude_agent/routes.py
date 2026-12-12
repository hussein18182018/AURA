"""
claude_agent/routes.py — HUD-facing REST surface for the Claude session
registry: list sessions, open one interactively, continue one headlessly.
Mounted in main.py as `claude_router`.
"""
from __future__ import annotations

from pathlib import Path
from fastapi import APIRouter
from pydantic import BaseModel

from claude_agent import sessions as registry
from claude_agent.runner import open_interactive_session, run_claude_headless_streaming

router = APIRouter(prefix="/claude")


@router.get("/sessions")
async def list_sessions():
    return {"sessions": registry.list_all()}


@router.get("/sessions/{session_id}")
async def get_session(session_id: str):
    rec = registry.get(session_id)
    if rec is None:
        return {"error": "not found"}
    return rec


@router.post("/sessions/{session_id}/open")
async def open_session(session_id: str):
    rec = registry.get(session_id)
    if rec is None:
        return {"ok": False, "error": "session not found"}
    ok, detail = open_interactive_session(session_id, Path(rec["workspace"]))
    return {"ok": ok, "detail": detail}


@router.post("/sessions/open-last")
async def open_last_session():
    rec = registry.most_recent()
    if rec is None:
        return {"ok": False, "error": "no sessions recorded"}
    ok, detail = open_interactive_session(rec["session_id"], Path(rec["workspace"]))
    return {"ok": ok, "detail": detail, "session_id": rec["session_id"]}


class ContinueRequest(BaseModel):
    prompt: str


@router.post("/sessions/{session_id}/continue")
async def continue_session(session_id: str, req: ContinueRequest):
    rec = registry.get(session_id)
    if rec is None:
        return {"ok": False, "error": "session not found"}
    result = await run_claude_headless_streaming(Path(rec["workspace"]), req.prompt, resume=session_id)
    key = result.session_id or session_id
    if result.ok:
        registry.update_fields(key, status="completed", result=result.text)
    else:
        registry.update_fields(key, status="failed", error=result.error)
    return {"ok": result.ok, "text": result.text, "error": result.error, "session_id": key}