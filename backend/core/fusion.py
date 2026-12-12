"""
Combines outputs from multiple sources into the single response the HUD
streams to the user.

Hybrid route: MoE produces a reasoning draft (non-streamed, since it's
scaffolding, not the final answer), then Dense streams a refined final
answer built from that draft. The user only sees Dense's streamed tokens,
but the draft is included in the trace/data payload for transparency.
"""
from __future__ import annotations

from typing import AsyncIterator, Optional

from core.session import Session
from models.dense_model import DenseModel
from models.moe_model import MoEModel


class FusionEngine:
    def __init__(self, dense: DenseModel, moe: MoEModel):
        self.dense = dense
        self.moe = moe

    async def hybrid_stream(
        self, query: str, session: Session, context: Optional[str], events,
        system_prompt: Optional[str] = None,
    ) -> AsyncIterator[str]:
        events.emit("model", "MoE drafting reasoning pass", route="hybrid")
        draft = await self.moe.generate(query, session, context)
        events.emit(
            "model",
            "MoE draft complete -> Dense refining for final output",
            route="hybrid",
            data={"draft_preview": draft[:300]},
        )
        async for token in self.dense.refine(draft, query, session, system_prompt=system_prompt):
            yield token

    def tool_plus_text(self, tool_output: str, model_text: str) -> str:
        return f"{tool_output}\n\n{model_text}" if tool_output else model_text
