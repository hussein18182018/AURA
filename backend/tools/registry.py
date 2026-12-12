"""
Discovers Tool subclasses under tools/implementations/ at startup and
exposes match() for the router and get()/run_chain() for the orchestrator.
"""
from __future__ import annotations

import importlib
import inspect
import pkgutil
import re
from typing import Optional

from core.session import Session
from tools.base_tool import Tool, ToolResult

from memory.reminders import init_db


class ToolRegistry:
    def __init__(self):
        self._tools: dict[str, Tool] = {}
        init_db()
        self._discover()

    def _discover(self):
        """Auto-discover Tool subclasses under tools/implementations/."""
        import tools.implementations as pkg

        for _, modname, _ in pkgutil.iter_modules(pkg.__path__):
            module = importlib.import_module(f"tools.implementations.{modname}")
            for _, obj in inspect.getmembers(module, inspect.isclass):
                if issubclass(obj, Tool) and obj is not Tool and not inspect.isabstract(obj):
                    instance = obj()
                    self._tools[instance.name] = instance

    def get(self, name: str) -> Optional[Tool]:
        return self._tools.get(name)

    def all(self) -> list[Tool]:
        return list(self._tools.values())

    def match(self, query: str) -> Optional[Tool]:
        """First tool whose trigger_patterns regex-match the query."""
        for tool in self._tools.values():
            for pattern in tool.trigger_patterns:
                if re.search(pattern, query, re.I):
                    return tool
        return None

    def match_from(
        self, query: str, allowed_names: list[str]
    ) -> Optional[Tool]:
        """Like match() but only considers tools whose name is in
        *allowed_names*.  Used by the orchestrator's skill layer to
        restrict tool access to a skill's allowed_tools whitelist."""
        for name in allowed_names:
            tool = self._tools.get(name)
            if tool is None:
                continue
            for pattern in tool.trigger_patterns:
                if re.search(pattern, query, re.I):
                    return tool
        return None

    async def run_chain(
        self, tool: Tool, query: str, session: Session
    ) -> list[ToolResult]:
        """Runs a tool, and follows requires_followup/next_tool links until
        the chain terminates or a tool errors out."""
        results: list[ToolResult] = []
        current_tool: Optional[Tool] = tool
        input_data = None
        seen = set()

        while current_tool is not None:
            if current_tool.name in seen:  # guard against chain loops
                break
            seen.add(current_tool.name)

            result = await current_tool.run(query, session, input_data=input_data)
            results.append(result)

            if result.status == "error" or not result.requires_followup or not result.next_tool:
                break

            current_tool = self.get(result.next_tool)
            input_data = result.data

        return results
