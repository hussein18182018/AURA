"""
skills/resolver.py — Deterministic skill resolution.

Priority:
1. Explicit skill name (query contains "skill: <name>" or explicit param)
2. Explicit task_type (e.g., research, secretary, advisor)
3. Tool/task metadata (tool name matches skill allowed_tools/capabilities)
4. Deterministic routing rules (keyword → skill)
5. Fallback to planner/orchestrator (not implemented here; returns None)
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from skills.base_skill import Skill

# Populated lazily from registry to avoid circular import
_SKILL_INDEX: Dict[str, Skill] | None = None


def _get_skill_index() -> Dict[str, Skill]:
    global _SKILL_INDEX
    if _SKILL_INDEX is None:
        from skills.registry import all_skills
        _SKILL_INDEX = {s.name: s for s in all_skills()}
    return _SKILL_INDEX


def _refresh_index():
    global _SKILL_INDEX
    _SKILL_INDEX = None


# Task type → skill name mapping (deterministic)
_TASK_TYPE_MAP: Dict[str, str] = {
    "research": "researcher",
    "secretary": "secretary",
    "advisor": "advisor",
}

# Keyword routing rules for query-based resolution (deterministic, no LLM).
# Intentionally empty in the standalone release: resolution relies on the
# explicit "skill: <name>" pattern, task types, and tool metadata. Bundled
# Markdown skills can be added under skills/md/ without code changes here.
_KEYWORD_RULES: List[tuple[re.Pattern, str]] = []


def resolve_by_name(name: str) -> Optional[Skill]:
    """1. Explicit skill name."""
    if not name:
        return None
    index = _get_skill_index()
    return index.get(name.strip().lower())


def resolve_by_task_type(task_type: str) -> Optional[Skill]:
    """2. Explicit task_type."""
    if not task_type:
        return None
    key = task_type.strip().lower().replace("-", "_")
    skill_name = _TASK_TYPE_MAP.get(key) or _TASK_TYPE_MAP.get(task_type.strip().lower())
    if skill_name:
        return resolve_by_name(skill_name)
    # Fallback: task_type itself might be skill name
    return resolve_by_name(task_type)


def resolve_by_tool_metadata(tool_name: str) -> Optional[Skill]:
    """3. Tool/task metadata → skill via allowed_tools/capabilities."""
    if not tool_name:
        return None
    tool_lower = tool_name.strip().lower()
    index = _get_skill_index()
    # First check allowed_tools
    for skill in index.values():
        if any(t.lower() == tool_lower for t in skill.allowed_tools):
            return skill
    # Then capabilities
    for skill in index.values():
        if any(c.lower() == tool_lower for c in skill.capabilities):
            return skill
    return None


def resolve_by_query(query: str) -> Optional[Skill]:
    """4. Deterministic keyword routing."""
    if not query:
        return None
    q = query.strip()
    # Check explicit "skill: <name>" pattern
    m = re.search(r"skill\s*:\s*([a-z0-9_-]+)", q, re.I)
    if m:
        skill = resolve_by_name(m.group(1))
        if skill:
            return skill
    for pattern, skill_name in _KEYWORD_RULES:
        if pattern.search(q):
            skill = resolve_by_name(skill_name)
            if skill:
                return skill
    return None


def resolve_skill(
    query: Optional[str] = None,
    task_type: Optional[str] = None,
    explicit_name: Optional[str] = None,
    tool_name: Optional[str] = None,
) -> Optional[Skill]:
    """
    Unified resolver with priority:
    1. explicit_name
    2. task_type
    3. tool_name
    4. query keyword rules
    5. None (let planner handle)
    """
    if explicit_name:
        skill = resolve_by_name(explicit_name)
        if skill:
            return skill
    if task_type:
        skill = resolve_by_task_type(task_type)
        if skill:
            return skill
    if tool_name:
        skill = resolve_by_tool_metadata(tool_name)
        if skill:
            return skill
    if query:
        skill = resolve_by_query(query)
        if skill:
            return skill
    return None


def resolve_skills(
    query: Optional[str] = None,
    task_type: Optional[str] = None,
    explicit_names: Optional[List[str]] = None,
) -> List[Skill]:
    """Resolve multiple skills if explicit_names provided, else single."""
    if explicit_names:
        result = []
        for n in explicit_names:
            s = resolve_by_name(n)
            if s:
                result.append(s)
        return result
    skill = resolve_skill(query=query, task_type=task_type)
    return [skill] if skill else []


def all_task_types() -> List[str]:
    return sorted(_TASK_TYPE_MAP.keys())
