from typing import Optional
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import router
from core.session import Session, SessionStore
from tools.base_tool import Tool, ToolResult
from tools.registry import ToolRegistry


class _EchoTool(Tool):
    name = "fake_echo"
    description = "Echoes the query."
    trigger_patterns = [r"\becho\b"]

    async def run(self, query: str, session: Session, input_data: Optional[dict] = None) -> ToolResult:
        return ToolResult(output=f"echo:{query}", needs_summary=False)


class _FakeRAG:
    def retrieve(self, query, k=5, namespace=None):
        return [
            SimpleNamespace(
                to_dict=lambda: {
                    "source": "notes.md",
                    "text": "remembered text",
                    "score": 0.91,
                    "used": True,
                }
            )
        ]


class _FakeOrchestrator:
    def __init__(self):
        registry = ToolRegistry.__new__(ToolRegistry)
        registry._tools = {}
        echo = _EchoTool()
        registry._tools[echo.name] = echo
        self.tools = registry
        self.rag = _FakeRAG()

    async def handle_stream(self, query, session, pre_context=None):
        if "boom" in query:
            raise httpx.ConnectError(
                "refused", request=httpx.Request("POST", "http://localhost:11434/api/chat")
            )
        yield "hello "
        yield "world"

    async def dry_run_route(self, query, session):
        return {"route": "dense", "score": 0.0, "signals": {}}


@pytest.fixture()
def client():
    app = FastAPI()
    app.include_router(router)
    app.state.orchestrator = _FakeOrchestrator()
    app.state.sessions = SessionStore()
    return TestClient(app, raise_server_exceptions=False)


def test_chat_streaming_returns_sse_frames(client):
    resp = client.post("/chat", json={"session_id": "api-1", "query": "hi"})
    assert resp.status_code == 200
    assert "data: hello " in resp.text
    assert "event: done" in resp.text


def test_chat_non_streaming_returns_joined_text(client):
    resp = client.post("/chat", json={"session_id": "api-2", "query": "hi", "stream": False})
    assert resp.status_code == 200
    assert resp.json() == {"text": "hello world"}


def test_chat_llm_unreachable_returns_fallback_text(client):
    resp = client.post("/chat", json={"session_id": "api-3", "query": "boom", "stream": False})
    assert resp.status_code == 200
    assert "can't reach my reasoning engine" in resp.json()["text"]


def test_chat_missing_query_is_422(client):
    resp = client.post("/chat", json={"session_id": "api-4"})
    assert resp.status_code == 422


def test_chat_missing_session_id_is_422(client):
    resp = client.post("/chat", json={"query": "hi"})
    assert resp.status_code == 422


def test_route_missing_fields_is_422(client):
    resp = client.post("/route", json={})
    assert resp.status_code == 422


def test_run_tool_unknown_tool_returns_error_payload(client):
    resp = client.post("/run-tool", json={"session_id": "api-5", "tool": "nope", "args": {}})
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "error"
    assert "Unknown tool: nope" in body["output"]


def test_run_tool_known_tool_executes(client):
    resp = client.post(
        "/run-tool",
        json={"session_id": "api-6", "tool": "fake_echo", "args": {"query": "ping"}},
    )
    assert resp.status_code == 200
    results = resp.json()["results"]
    assert results[0]["output"] == "echo:ping"


def test_run_tool_missing_tool_field_is_422(client):
    resp = client.post("/run-tool", json={"session_id": "api-7", "args": {}})
    assert resp.status_code == 422


def test_debug_flags_are_applied(client):
    resp = client.post(
        "/session/debug-flags",
        json={"session_id": "api-8", "force_moe": True, "disable_rag": True},
    )
    assert resp.status_code == 200
    flags = resp.json()["debug_flags"]
    assert flags["force_moe"] is True
    assert flags["disable_rag"] is True
    assert flags["disable_tools"] is False


def test_debug_flags_invalid_bool_is_422(client):
    resp = client.post(
        "/session/debug-flags",
        json={"session_id": "api-9", "force_moe": "not-a-bool"},
    )
    assert resp.status_code == 422


def test_debug_flags_missing_session_is_422(client):
    resp = client.post("/session/debug-flags", json={"force_moe": True})
    assert resp.status_code == 422


def test_memory_search_returns_results(client):
    resp = client.post("/memory/search", json={"query": "budget", "k": 3})
    assert resp.status_code == 200
    results = resp.json()["results"]
    assert results[0]["source"] == "notes.md"
    assert results[0]["used"] is True


def test_memory_search_missing_query_is_422(client):
    resp = client.post("/memory/search", json={})
    assert resp.status_code == 422
