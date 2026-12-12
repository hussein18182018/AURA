"""
Real weighted routing (not keyword-only). Four signals are scored 0-1 and
blended:

    score = 0.4*complexity + 0.3*multi_step + 0.2*memory_need + 0.1*tool_need

- complexity: reasoning-verb density + sentence structure heuristics
- multi_step: presence of enumerations, "then", conditionals, multiple '?'
- memory_need: does the query reference prior context/documents
- tool_need: does the query look like it wants a concrete action

Routes, by score:
  < moe_threshold                      -> dense
  moe_threshold <= score < hybrid_thr  -> moe
  >= hybrid_threshold                  -> hybrid (moe draft, dense refine)

Tool detection is handled separately by the ToolRegistry and short-circuits
routing entirely when it matches (see orchestrator.py) — this router only
decides between dense/moe/hybrid once we know a tool isn't the answer.
Session stickiness (stay in reasoning mode mid multi-step task) is applied
on top of the raw score.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from config.settings import get_settings
from core.session import Session
from memory.rag import MEMORY_TRIGGER_RE

COMPLEXITY_VERBS = re.compile(
    r"\b(compare|analyze|plan|debug|design|architect|optimi[sz]e|evaluate|"
    r"explain why|reason|derive|prove|refactor|diagnose|synthesi[sz]e)\b",
    re.I,
)
MULTI_STEP_RE = re.compile(r"\b(and then|after that|first.*then|step \d|\d\.\s)|;|\n\s*[-*\d]", re.I)
TOOL_HINT_RE = re.compile(
    r"\b(run|execute|search my|check my|open|read (this|the) file|\.csv|\.pdf|\.txt|system stats|gpu|vram)\b",
    re.I,
)


@dataclass
class RouteDecision:
    route: str  # "dense" | "moe" | "hybrid"
    score: float
    signals: dict[str, float]


class Router:
    def __init__(self):
        self.settings = get_settings()
        self.MOE_THRESHOLD = self.settings.moe_threshold
        self.HYBRID_THRESHOLD = self.settings.hybrid_threshold

    def _complexity(self, query: str) -> float:
        verb_hits = len(COMPLEXITY_VERBS.findall(query))
        length_signal = min(1.0, len(query) / 400)
        return min(1.0, 0.35 * verb_hits + 0.5 * length_signal + (0.15 if "?" in query and len(query) > 120 else 0))

    def _multi_step(self, query: str) -> float:
        hits = len(MULTI_STEP_RE.findall(query))
        question_marks = query.count("?")
        return min(1.0, 0.4 * hits + 0.15 * max(0, question_marks - 1))

    def _memory_need(self, query: str) -> float:
        return 1.0 if MEMORY_TRIGGER_RE.search(query) else 0.0

    def _tool_need(self, query: str) -> float:
        return 1.0 if TOOL_HINT_RE.search(query) else 0.0

    def score(self, query: str, session: Session) -> RouteDecision:
        signals = {
            "complexity": self._complexity(query),
            "multi_step": self._multi_step(query),
            "memory_need": self._memory_need(query),
            "tool_need": self._tool_need(query),
        }
        weighted = (
            0.4 * signals["complexity"]
            + 0.3 * signals["multi_step"]
            + 0.2 * signals["memory_need"]
            + 0.1 * signals["tool_need"]
        )

        # session stickiness: don't thrash out of reasoning mode mid-task
        if session.sticky_reasoning() and weighted < self.MOE_THRESHOLD:
            weighted = self.MOE_THRESHOLD

        if session.debug_flags.get("force_moe"):
            weighted = max(weighted, self.MOE_THRESHOLD)

        if weighted >= self.HYBRID_THRESHOLD:
            route = "hybrid"
        elif weighted >= self.MOE_THRESHOLD:
            route = "moe"
        else:
            route = "dense"

        return RouteDecision(route=route, score=round(weighted, 3), signals=signals)
