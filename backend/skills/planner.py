"""
skills/planner.py

Lightweight task-decomposition layer. Given a user message, decides which
skill(s) apply and in what order — this is the piece that turns a flat
prompt into the "Delegate Skill" flow:

    user intent
      -> plan (this module)
      -> orchestrator runs each skill in sequence, SAME model, scoped
         prompt + tool whitelist per step
      -> orchestrator synthesizes the final answer

This does not load a second model or spin up a separate agent process.
It's a structured prompt against the already-loaded dense model, asking it
to classify intent into a short JSON plan that the orchestrator then
executes step by step.
"""

import json
import re
from typing import List, TypedDict

from skills.registry import all_skills, skill_catalog_prompt


class PlanStep(TypedDict):
    skill: str
    reason: str


PLANNER_SYSTEM_PROMPT = """You are AURA's internal task planner. You do not \
answer the user directly — you only decide which skill(s), if any, are \
needed to fulfill the request, and in what order.

{catalog}

Respond ONLY with JSON in this exact shape, nothing else, no markdown \
fences, no preamble:
{{"steps": [{{"skill": "<skill_name>", "reason": "<why>"}}]}}

Rules:
- Use "researcher" for anything requiring current or external facts.
- Use "secretary" for anything involving memory, reminders, notes, or
  preferences.
- Use "advisor" for comparisons or recommendations. If a recommendation
  depends on facts that must first be looked up, put "advisor" AFTER
  "researcher" in the steps list.
- If the request is simple conversation or reasoning that needs no tools,
  return an empty steps list: {{"steps": []}}. The orchestrator will answer
  directly in that case.
- Never invent a skill name that is not in the catalog above.
"""


def build_planner_prompt() -> str:
    return PLANNER_SYSTEM_PROMPT.format(catalog=skill_catalog_prompt())


def parse_plan(raw_model_output: str) -> List[PlanStep]:
    """
    Defensively parses the planner model's JSON response. Falls back to an
    empty plan (direct-answer path) on any parse failure rather than
    raising — a malformed plan should degrade gracefully to "just answer",
    not crash the orchestrator.
    """
    match = re.search(r"\{.*\}", raw_model_output, re.DOTALL)
    if not match:
        return []
    try:
        data = json.loads(match.group(0))
        steps = data.get("steps", [])
        valid_names = {s.name for s in all_skills()}
        return [s for s in steps if isinstance(s, dict) and s.get("skill") in valid_names]
    except (json.JSONDecodeError, AttributeError, TypeError):
        return []
