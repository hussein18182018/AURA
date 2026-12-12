from __future__ import annotations

import json
import re

from typing import Optional

from fastapi import APIRouter, Request, UploadFile, File, Form, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
import httpx

router = APIRouter()

from pathlib import Path
from uuid import uuid4

@router.post("/voice/transcribe")
async def voice_transcribe(file: UploadFile = File(...)):
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return {"text": "", "error": "faster-whisper is not installed on the backend"}

    raw = await file.read()
    tmp_dir = Path(".aura/tmp")
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = tmp_dir / f"voice_{uuid4().hex}.wav"
    tmp_path.write_bytes(raw)
    try:
        import os

        model_name = os.environ.get("AURA_WHISPER_MODEL", "base")
        model = WhisperModel(model_name, device="cpu", compute_type="int8")
        segments, _info = model.transcribe(str(tmp_path), language="en")
        text = " ".join(seg.text.strip() for seg in segments).strip()
        return {"text": text}
    finally:
        tmp_path.unlink(missing_ok=True)


class ChatRequest(BaseModel):
    session_id: str
    query: str
    stream: bool = True
    context: Optional[str] = None  # pre-retrieved memory context (bridges /memory/index → /chat)


class RunToolRequest(BaseModel):
    session_id: str
    tool: str
    args: dict = {}


class MemorySearchRequest(BaseModel):
    query: str
    k: int = 5


class DebugFlagsRequest(BaseModel):
    session_id: str
    force_moe: Optional[bool] = None
    disable_tools: Optional[bool] = None
    disable_rag: Optional[bool] = None


# ---- Problem 5: clean handling when the LLM backend (Ollama) is
# unreachable ----
# dense_model.py / moe_model.py raise httpx.HTTPError (ConnectError,
# ReadTimeout, HTTPStatusError, etc.) directly out of their streaming
# async generators when Ollama can't be reached. Nothing upstream of this
# file previously caught that, so it propagated as an unhandled exception
# mid-SSE-stream -- an ugly ASGI traceback server-side, and an abruptly
# terminated stream client-side (no done frame, which is
# exactly the kind of incomplete stream the HUD reader would have to guess about). This does not change
# anything about Ollama itself or model configuration -- it only ensures
# a connection failure surfaces as a normal, complete answer (a clear
# error sentence) instead of a crash.
_LLM_UNAVAILABLE_MESSAGE = (
    "I can't reach my reasoning engine right now. Please make sure Ollama "
    "is running, then try again."
)


# ---- /chat : streams tokens via Server-Sent Events ----
@router.post("/chat")
async def chat(req: ChatRequest, request: Request):
    orchestrator = request.app.state.orchestrator
    session = request.app.state.sessions.get_or_create(req.session_id)

    async def sse():
        parts: list[str] = []
        try:
            async for token in orchestrator.handle_stream(req.query, session, pre_context=req.context):
                parts.append(token)
                # SSE frame; the HUD's fetch-stream reader parses `data: ...\n\n`
                safe = token.replace("\n", "\\n")
                yield f"data: {safe}\n\n"
        except httpx.HTTPError as e:
            # LLM backend (Ollama) unreachable mid-stream. Whatever tokens
            # were already yielded above cannot be un-sent, but we stop
            # cleanly here instead of letting the exception crash the
            # ASGI response, and give the user an actual explanation
            # instead of a silently truncated answer.
            print(f"[CHAT] LLM connection error: {e}", flush=True)
            fallback = _LLM_UNAVAILABLE_MESSAGE if not parts else f" [{_LLM_UNAVAILABLE_MESSAGE}]"
            parts.append(fallback)
            safe = fallback.replace("\n", "\\n")
            yield f"data: {safe}\n\n"
        except Exception as e:  # noqa: BLE001
            # Any other unexpected failure during generation: same
            # discipline -- never let it become an unhandled ASGI crash
            # mid-stream. Logged in full server-side for real debugging.
            print(f"[CHAT] unexpected error during generation: {e!r}", flush=True)
            fallback = "Something went wrong generating a response. Please try again."
            parts.append(fallback)
            yield f"data: {fallback}\n\n"

        yield "event: done\ndata: {}\n\n"

    if req.stream:
        return StreamingResponse(sse(), media_type="text/event-stream")

    # non-streaming callers get the joined text
    try:
        parts = [tok async for tok in orchestrator.handle_stream(req.query, session, pre_context=req.context)]
        text = "".join(parts)
    except httpx.HTTPError as e:
        print(f"[CHAT] LLM connection error (non-streaming): {e}", flush=True)
        text = _LLM_UNAVAILABLE_MESSAGE
    except Exception as e:  # noqa: BLE001
        print(f"[CHAT] unexpected error during generation (non-streaming): {e!r}", flush=True)
        text = "Something went wrong generating a response. Please try again."
    return {"text": text}


# ---- /route : dry-run the router, no generation ----
@router.post("/route")
async def route(req: ChatRequest, request: Request):
    orchestrator = request.app.state.orchestrator
    session = request.app.state.sessions.get_or_create(req.session_id)
    return await orchestrator.dry_run_route(req.query, session)


# ---- /run-tool : directly invoke a named tool ----
@router.post("/run-tool")
async def run_tool(req: RunToolRequest, request: Request):
    orchestrator = request.app.state.orchestrator
    session = request.app.state.sessions.get_or_create(req.session_id)
    tool = orchestrator.tools.get(req.tool)
    if tool is None:
        return {"status": "error", "output": f"Unknown tool: {req.tool}"}
    query = req.args.get("query", "")
    results = await orchestrator.tools.run_chain(tool, query, session)
    return {"results": [r.to_dict() for r in results]}


# ---- /memory/search ----
@router.post("/memory/search")
async def memory_search(req: MemorySearchRequest, request: Request):
    orchestrator = request.app.state.orchestrator
    chunks = orchestrator.rag.retrieve(req.query, k=req.k)
    return {"results": [c.to_dict() for c in chunks]}


# ---- /memory/index : upload + index a document ----
@router.post("/memory/index")
async def memory_index(
    request: Request,
    file: UploadFile = File(...),
    source: Optional[str] = Form(None),
    query: Optional[str] = Form(None),
):
    from memory.rag import MEMORY_TRIGGER_RE

    orchestrator = request.app.state.orchestrator
    raw = await file.read()
    memory_intent = bool(query and MEMORY_TRIGGER_RE.search(query))
    result = orchestrator.ingest_attachment(
        raw, file.filename or "file", source=source, memory_intent=memory_intent
    )
    print(
        f"[ATTACHMENT FLOW]\n"
        f"upload_success={result['status'] == 'success'}\n"
        f"source={result['source']}\n"
        f"chunks={result['chunks_indexed']}\n"
        f"vectors_before={result['vectors_before']}\n"
        f"vectors_after={result['vectors_after']}",
        flush=True,
    )
    return result


@router.get("/memory/sources")
async def memory_sources(request: Request):
    orchestrator = request.app.state.orchestrator
    return {"sources": orchestrator.rag.indexed_sources()}


# ---- /memory/stats : real vector-store statistics ----
@router.get("/memory/stats")
async def memory_stats(request: Request):
    orchestrator = request.app.state.orchestrator
    rag = orchestrator.rag
    store = rag.store
    has_faiss = hasattr(store, "_index") and store._index is not None
    if has_faiss:
        ntotal = store._index.ntotal
        print(f"[DEBUG /memory/stats] FAISS index loaded, index.ntotal={ntotal}", flush=True)
    else:
        ntotal = store._vectors.shape[0] if hasattr(store, "_vectors") else 0
        print(f"[DEBUG /memory/stats] numpy fallback, vectors={ntotal}", flush=True)
    print(f"[DEBUG /memory/stats] metadata entries={len(store.all_meta())}", flush=True)
    s = rag.stats()
    print(f"[DEBUG /memory/stats] response: {s}", flush=True)
    return s


# ---- /memory/list : structured list of indexed documents ----
@router.get("/memory/list")
async def memory_list(request: Request):
    orchestrator = request.app.state.orchestrator
    result = orchestrator.rag.list_memories()
    print(f"[DEBUG /memory/list] count={len(result)} sources={[m['doc'] for m in result]}", flush=True)
    return {"memories": result}


# ---- /memory/debug : full diagnostic state ----
@router.get("/memory/debug")
async def memory_debug(request: Request):
    orchestrator = request.app.state.orchestrator
    rag = orchestrator.rag
    store = rag.store
    metas = store.all_meta()
    sources = store.list_sources()
    last_sync = max((m.timestamp for m in metas), default="")
    result = {
        "faiss_vectors": store.ntotal(),
        "metadata_entries": len(metas),
        "documents": len(sources),
        "embedding_dimension": store.dim,
        "last_sync": last_sync,
        "status": "healthy" if store.ntotal() == len(metas) else "unhealthy",
    }
    print(f"[DEBUG /memory/debug] {result}", flush=True)
    return result


# ---- /memory/rebuild : clear index and re-index all documents from knowledge dir ----
@router.post("/memory/rebuild")
async def memory_rebuild(request: Request):
    orchestrator = request.app.state.orchestrator
    result = orchestrator.rag.rebuild()
    return result


# ---- /memory/sync : incremental sync, only re-index changed files ----
@router.post("/memory/sync")
async def memory_sync(request: Request):
    orchestrator = request.app.state.orchestrator
    result = orchestrator.rag.sync()
    print(f"[DEBUG /memory/sync] response: {result}", flush=True)
    return result


# ---- /system/metrics ----
@router.get("/system/metrics")
async def system_metrics(request: Request):
    orchestrator = request.app.state.orchestrator
    from tools.implementations.system_monitor import SystemMonitorTool

    tool = orchestrator.tools.get("system_monitor") or SystemMonitorTool()
    result = await tool.run("system stats", session=None, input_data=None)
    return {**result.data, "model_manager": orchestrator.manager.metrics()}


def _display_name(name: str) -> str:
    if not name:
        return name
    return " ".join(part.capitalize() for part in name.replace("-", "_").split("_") if part)


def _display_status(raw_status: str) -> str:
    if not raw_status:
        return "Unknown"
    return raw_status[0].upper() + raw_status[1:]


_READY_STATUSES = {"ready", "online", "active"}


# ---- /system/capabilities ----
@router.get("/system/capabilities")
async def system_capabilities(request: Request):
    orchestrator = request.app.state.orchestrator

    from skills.registry import all_skills

    tools = []
    for tool in orchestrator.tools.all():
        raw_status = getattr(tool, "status", "ready")
        tools.append({
            "name": tool.name,
            "description": tool.description,
            "status": raw_status,
            "display_name": _display_name(tool.name),
            "purpose": tool.description,
            "display_status": _display_status(raw_status),
        })

    skills = []
    for skill in all_skills():
        tool_statuses = []
        tool_names = []
        for tname in skill.allowed_tools:
            tool = orchestrator.tools.get(tname)
            raw_status = getattr(tool, "status", "offline") if tool else "offline: not registered"
            tool_statuses.append({
                "name": tname,
                "status": raw_status,
            })
            tool_names.append(tname)

        skill_raw_status = "ready" if (
            not tool_statuses or all(t["status"] in _READY_STATUSES for t in tool_statuses)
        ) else "degraded"

        skills.append({
            "name": skill.name,
            "description": skill.description,
            "allowed_tools": tool_statuses,
            "memory_namespace": skill.memory_namespace,
            "purpose": skill.description,
            "tools": tool_names,
            "status": skill_raw_status,
            "display_status": _display_status(skill_raw_status),
        })

    events = orchestrator.events
    automation_status = events.capability_status
    automation_orb = "green" if events.capability_active else "red"

    return {
        "automation": {
            "orb": automation_orb,
            "status": automation_status,
        },
        "tools": {
            "count": len(tools),
            "registered": len(tools),
            "items": tools,
        },
        "skills": {
            "count": len(skills),
            "loaded": len(skills),
            "items": skills,
        },
    }


# ---- debug controls (force MoE / disable tools / disable RAG) ----
@router.post("/session/debug-flags")
async def set_debug_flags(req: DebugFlagsRequest, request: Request):
    session = request.app.state.sessions.get_or_create(req.session_id)
    for key in ("force_moe", "disable_tools", "disable_rag"):
        val = getattr(req, key)
        if val is not None:
            session.debug_flags[key] = val
    return {"debug_flags": session.debug_flags}
