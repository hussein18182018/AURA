"""
Tool interface. Tools are discovered by registry.py (drop a subclass in
tools/implementations/ and it's auto-registered — the orchestrator never
needs to change). Results support chaining: a tool can flag
requires_followup + next_tool, and the orchestrator will invoke the next
tool with this result's data before synthesizing a final answer.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Literal, Optional

from core.session import Session


@dataclass
class ToolResult:
    output: str
    data: dict[str, Any] = field(default_factory=dict)
    needs_summary: bool = True
    status: Literal["ok", "error", "clarification_required"] = "ok"
    requires_followup: bool = False
    next_tool: Optional[str] = None
    response_type: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "output": self.output,
            "data": self.data,
            "needs_summary": self.needs_summary,
            "status": self.status,
            "requires_followup": self.requires_followup,
            "next_tool": self.next_tool,
            "response_type": self.response_type,
        }


class Tool(ABC):
    name: str
    description: str
    trigger_patterns: list[str] = []

    @property
    def status(self) -> str:
        """Human-readable readiness status for capability reporting."""
        return "ready"

    @abstractmethod
    async def run(self, query: str, session: Session, input_data: Optional[dict] = None) -> ToolResult:
        """input_data is populated when this tool is invoked as a chain follow-up."""
        ...
