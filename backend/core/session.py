"""
Per-conversation state. Kept in-process in a dict keyed by session_id
(swap for Redis if you need multi-worker deployment).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Literal, Optional

Mode = Literal["chat", "reasoning", "tool_chain"]


@dataclass
class Turn:
    role: Literal["user", "assistant"]
    text: str
    route: Optional[str] = None
    ts: float = field(default_factory=time.time)


@dataclass
class SessionState:
    mode: Mode = "chat"
    step_count: int = 0
    last_route: Optional[str] = None
    active_tool_chain: Optional[str] = None  # tool name mid-chain, if any


class Session:
    def __init__(self, session_id: str):
        self.session_id = session_id
        self.history: list[Turn] = []
        self.state = SessionState()
        self.debug_flags = {
            "force_moe": False,
            "disable_tools": False,
            "disable_rag": False,
        }
        self.pending_clarification: Optional[dict] = None
        self.clarification_history: dict[str, dict] = {}
        self.last_resolved_clarification: Optional[dict] = None

    def add_turn(self, role: str, text: str, route: Optional[str] = None) -> None:
        self.history.append(Turn(role=role, text=text, route=route))
        if role == "assistant":
            self.state.last_route = route

    def recent_context(self, max_turns: int = 6) -> list[Turn]:
        return self.history[-max_turns:]

    def enter_reasoning_mode(self) -> None:
        self.state.mode = "reasoning"
        self.state.step_count += 1

    def enter_tool_chain(self, tool_name: str) -> None:
        self.state.mode = "tool_chain"
        self.state.active_tool_chain = tool_name

    def complete_task(self) -> None:
        self.state.mode = "chat"
        self.state.step_count = 0
        self.state.active_tool_chain = None

    def sticky_reasoning(self) -> bool:
        """If we're mid multi-step reasoning, stay in MoE rather than thrash."""
        return self.state.mode == "reasoning" and self.state.step_count > 0


class SessionStore:
    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}

    def get_or_create(self, session_id: str) -> Session:
        if session_id not in self._sessions:
            self._sessions[session_id] = Session(session_id)
        return self._sessions[session_id]
