from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from api.routes import router as http_router
from api.workspace import router as workspace_router, migrate as migrate_workspace, run_due_tasks
from api.websocket import router as ws_router
from claude_agent.routes import router as claude_router
from claude_agent.app_ref import set_app
from config.settings import get_settings
from core.orchestrator import Orchestrator
from core.session import SessionStore
from memory.reminders import get_due_reminders, complete_reminder


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.orchestrator = Orchestrator()
    app.state.sessions = SessionStore()
    migrate_workspace()
    set_app(app)

    async def _poll_reminders():
        from api.workspace import db as ws_db

        await asyncio.sleep(2)
        while True:
            try:
                due = get_due_reminders()
                for r in due:
                    app.state.orchestrator.events.emit(
                        "reminder_due",
                        f"Reminder: {r.text}",
                        route="reminder",
                        data={
                            "reminders": [
                                {"id": r.id, "text": r.text, "due_date": r.due_date, "time_str": r.time_str}
                            ],
                            "reminder_id": r.id,
                            "text": r.text,
                        },
                    )
                    try:
                        complete_reminder(r.id)
                        now = datetime.now(timezone.utc).isoformat()
                        with ws_db() as conn:
                            conn.execute(
                                "INSERT OR IGNORE INTO workspace_reminder_meta(reminder_id, updated_at) VALUES(?,?)",
                                (r.id, now),
                            )
                            conn.execute(
                                "UPDATE workspace_reminder_meta SET completed_at=?, updated_at=? WHERE reminder_id=?",
                                (now, now, r.id),
                            )
                            conn.execute(
                                "INSERT INTO workspace_activity(item_type,item_id,action,detail,created_at) VALUES(?,?,?,?,?)",
                                ("reminder", str(r.id), "completed", r.text, now),
                            )
                    except Exception:
                        pass
                run_due_tasks(app.state._workspace_request)
            except Exception:
                pass
            await asyncio.sleep(15)

    app.state._workspace_request = type("WorkspaceRequest", (), {"app": app})()
    poll_task = asyncio.create_task(_poll_reminders())

    yield

    if poll_task:
        poll_task.cancel()
        try:
            await poll_task
        except asyncio.CancelledError:
            pass

    await app.state.orchestrator.manager.unload_moe()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="AURA", version="0.2.0", lifespan=lifespan)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(http_router)
    app.include_router(workspace_router)
    app.include_router(ws_router)
    app.include_router(claude_router)

    @app.get("/")
    def root():
        return {
            "status": "online",
            "agent": "AURA",
            "version": "0.2.0",
            "docs": "/docs"
        }

    @app.get("/system/health")
    async def system_health(request: Request):
        orchestrator: Orchestrator | None = getattr(request.app.state, "orchestrator", None)
        orchestrator_ok = orchestrator is not None

        ollama_ok = False
        ollama_host = getattr(settings, "ollama_host", "http://localhost:11434")
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                r = await client.get(f"{ollama_host}/api/tags")
                ollama_ok = r.status_code == 200
        except Exception:
            ollama_ok = False

        faiss_ok = False
        try:
            if orchestrator is not None:
                orchestrator.rag.retrieve("health check")
                faiss_ok = True
        except Exception:
            faiss_ok = False

        return {
            "backend": True,
            "ollama": ollama_ok,
            "faiss": faiss_ok,
            "orchestrator": orchestrator_ok,
        }

    return app


app = create_app()
