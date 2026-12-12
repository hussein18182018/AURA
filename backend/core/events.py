from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from typing import Any, Optional


# Steps that indicate the agent is actively processing.
_ACTIVE_STEPS = frozenset({
    "routing",
    "planning",
    "tool",
    "model",
    "memory",
})

# Steps that indicate the agent has settled.
_IDLE_STEPS = frozenset({
    "done",
    "error",
})


class EventBus:

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue] = set()
        self._trace: list[dict] = []
        self._t0: float = time.monotonic()
        self._capability_active: bool = False

    @property
    def capability_active(self) -> bool:
        """True when the agent is currently processing a request."""
        return self._capability_active

    @property
    def capability_status(self) -> str:
        """Human-readable capability status."""
        return "Active" if self._capability_active else "Idle"

    # ------------------------------------------------------------------
    # Subscription
    # ------------------------------------------------------------------

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    # ------------------------------------------------------------------
    # Emission
    # ------------------------------------------------------------------

    def reset_trace(self) -> None:
        self._trace = []
        self._t0 = time.monotonic()

    def emit(
        self,
        step: str,
        message: str,
        *,
        route: Optional[str] = None,
        data: Optional[dict[str, Any]] = None,
        confidence: Optional[float] = None,
    ) -> dict:

        was_active = self._capability_active

        if step in _ACTIVE_STEPS:
            self._capability_active = True
        elif step in _IDLE_STEPS:
            self._capability_active = False

        event = {
            "type": "agent_step",
            "step": step,
            "route": route,
            "message": message,
            "data": data or {},
            "confidence": confidence,
            "elapsed_ms": int(
                (time.monotonic() - self._t0) * 1000
            ),
            "ts": datetime.now(timezone.utc).isoformat(),
            "capability_active": self._capability_active,
            "capability_status": self.capability_status,
        }

        self._trace.append(event)

        for q in list(self._subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

        # Emit dedicated capability status event when state changes.
        if was_active != self._capability_active:

            status_event = {
                "type": "capability_status",
                "step": step,
                "active": self._capability_active,
                "status": self.capability_status,
                "ts": datetime.now(timezone.utc).isoformat(),
            }

            for q in list(self._subscribers):
                try:
                    q.put_nowait(status_event)
                except asyncio.QueueFull:
                    pass

        return event

    # ------------------------------------------------------------------
    # Trace
    # ------------------------------------------------------------------

    def flush(self) -> list[dict]:
        """Return and clear the trace collected since the last reset."""
        trace, self._trace = self._trace, []
        return trace