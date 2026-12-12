import asyncio
from typing import Optional

import pytest

from core.session import Session
from tools.base_tool import Tool, ToolResult
from tools.registry import ToolRegistry


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class _EchoTool(Tool):
    name = "fake_echo"
    description = "Echoes the query or chained input."
    trigger_patterns = [r"\becho\b"]

    async def run(self, query: str, session: Session, input_data: Optional[dict] = None) -> ToolResult:
        payload = (input_data or {}).get("payload", query)
        return ToolResult(output=f"echo:{payload}", data={"payload": payload}, needs_summary=False)


class _FailTool(Tool):
    name = "fake_fail"
    description = "Always fails with an error result."
    trigger_patterns = [r"\bfail\b"]

    async def run(self, query: str, session: Session, input_data: Optional[dict] = None) -> ToolResult:
        return ToolResult(output="boom", status="error", needs_summary=False)


class _RaisingTool(Tool):
    name = "fake_raise"
    description = "Always raises."
    trigger_patterns = [r"\braise\b"]

    async def run(self, query: str, session: Session, input_data: Optional[dict] = None) -> ToolResult:
        raise RuntimeError("kaboom")


class _ChainStartTool(Tool):
    name = "fake_chain_start"
    description = "Starts a chain into fake_echo."
    trigger_patterns = [r"\bchainstart\b"]

    async def run(self, query: str, session: Session, input_data: Optional[dict] = None) -> ToolResult:
        return ToolResult(
            output="start",
            data={"payload": "from-start"},
            needs_summary=False,
            requires_followup=True,
            next_tool="fake_echo",
        )


class _LoopTool(Tool):
    name = "fake_loop"
    description = "Chains back into itself."
    trigger_patterns = [r"\bloop\b"]

    async def run(self, query: str, session: Session, input_data: Optional[dict] = None) -> ToolResult:
        return ToolResult(
            output="loop",
            needs_summary=False,
            requires_followup=True,
            next_tool="fake_loop",
        )


def _registry() -> ToolRegistry:
    reg = ToolRegistry.__new__(ToolRegistry)
    reg._tools = {}
    for tool in (_EchoTool(), _FailTool(), _RaisingTool(), _ChainStartTool(), _LoopTool()):
        reg._tools[tool.name] = tool
    return reg


def test_register_and_lookup():
    reg = _registry()
    tool = reg.get("fake_echo")
    assert tool is not None
    assert tool.name == "fake_echo"
    assert {t.name for t in reg.all()} == {
        "fake_echo", "fake_fail", "fake_raise", "fake_chain_start", "fake_loop",
    }


def test_get_missing_returns_none():
    assert _registry().get("no_such_tool") is None


def test_get_empty_name_returns_none():
    assert _registry().get("") is None


def test_match_returns_triggering_tool_case_insensitive():
    tool = _registry().match("Please ECHO this back")
    assert tool is not None
    assert tool.name == "fake_echo"


def test_match_no_match_returns_none():
    assert _registry().match("a perfectly ordinary sentence") is None


def test_match_empty_query_returns_none():
    assert _registry().match("") is None


def test_match_from_respects_whitelist():
    reg = _registry()
    assert reg.match_from("echo this", ["fake_echo"]).name == "fake_echo"
    assert reg.match_from("echo this", ["fake_fail"]) is None


def test_match_from_unknown_allowed_name_returns_none():
    assert _registry().match_from("echo this", ["missing_tool"]) is None
    assert _registry().match_from("echo this", []) is None


def test_run_chain_failing_tool_returns_error_result():
    reg = _registry()
    results = _run(reg.run_chain(reg.get("fake_fail"), "please fail", Session("r1")))
    assert len(results) == 1
    assert results[0].status == "error"
    assert results[0].output == "boom"


def test_run_chain_raising_tool_propagates():
    reg = _registry()
    with pytest.raises(RuntimeError):
        _run(reg.run_chain(reg.get("fake_raise"), "please raise", Session("r2")))


def test_run_chain_follows_next_tool_with_input_data():
    reg = _registry()
    results = _run(reg.run_chain(reg.get("fake_chain_start"), "chainstart", Session("r3")))
    assert [r.output for r in results] == ["start", "echo:from-start"]


def test_run_chain_loop_guard_terminates():
    reg = _registry()
    results = _run(reg.run_chain(reg.get("fake_loop"), "loop", Session("r4")))
    assert len(results) == 1
    assert results[0].output == "loop"
