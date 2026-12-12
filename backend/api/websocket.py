from __future__ import annotations

import asyncio
import json
from typing import Optional

import psutil
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

router = APIRouter()


def get_hud_clients(app) -> set[WebSocket]:
    if not hasattr(app.state, "hud_clients"):
        app.state.hud_clients = set()
    return app.state.hud_clients


def get_hud_client_locks(app) -> dict[WebSocket, asyncio.Lock]:
    if not hasattr(app.state, "hud_client_locks"):
        app.state.hud_client_locks = {}
    return app.state.hud_client_locks


async def send_system_metrics(websocket: WebSocket):
    while True:
        data = {
            "type": "system_metrics",
            "cpu": psutil.cpu_percent(),
            "ram": psutil.virtual_memory().percent,
        }
        await websocket.send_json(data)
        await asyncio.sleep(2)


async def broadcast_event(app, data: dict, exclude: Optional[WebSocket] = None):
    """Send a raw JSON event to every connected HUD client.

    Used for namespaced, non-EventBus events such as claude.task_* progress
    updates. Normal orchestrator activity travels through each connection's
    EventBus subscription in ws_stream below.
    """
    clients = get_hud_clients(app)
    locks = get_hud_client_locks(app)
    dead = []

    for client in list(clients):
        if client is exclude:
            continue
        lock = locks.setdefault(client, asyncio.Lock())
        try:
            async with lock:
                await client.send_json(data)
        except Exception:
            dead.append(client)

    for client in dead:
        clients.discard(client)
        locks.pop(client, None)


@router.websocket("/ws")
async def ws_stream(websocket: WebSocket):
    await websocket.accept()

    app = websocket.app
    orchestrator = app.state.orchestrator
    queue = orchestrator.events.subscribe()

    hud_clients = get_hud_clients(app)
    hud_client_locks = get_hud_client_locks(app)
    send_lock = hud_client_locks.setdefault(websocket, asyncio.Lock())
    hud_clients.add(websocket)

    async def safe_send_json(payload: dict) -> None:
        async with send_lock:
            await websocket.send_json(payload)

    async def sender():
        try:
            while True:
                event = await queue.get()
                await safe_send_json(event)
        except asyncio.CancelledError:
            pass
        except Exception:
            pass

    send_task = asyncio.create_task(sender())

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                data = json.loads(raw)
            except (TypeError, ValueError):
                continue

            msg_type = data.get("type", "")
            if msg_type in {"hud.hello", "ping"}:
                hud_clients.add(websocket)
                continue
    except WebSocketDisconnect:
        pass
    finally:
        send_task.cancel()
        try:
            await send_task
        except asyncio.CancelledError:
            pass
        except Exception:
            pass

        orchestrator.events.unsubscribe(queue)
        hud_clients.discard(websocket)
        hud_client_locks.pop(websocket, None)
