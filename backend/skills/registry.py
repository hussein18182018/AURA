from pathlib import Path
from typing import Dict, List, Optional

from skills.base_skill import Skill
from skills.secretary import SECRETARY_SKILL
from skills.researcher import RESEARCHER_SKILL
from skills.advisor import ADVISOR_SKILL

# Python skills (hard-coded, explicitly registered)
_PYTHON_SKILLS: Dict[str, Skill] = {
    s.name: s for s in [SECRETARY_SKILL, RESEARCHER_SKILL, ADVISOR_SKILL]
}

# Markdown skills (discovered from skills/md/**/SKILL.md)
def _load_markdown_skills() -> Dict[str, Skill]:
    try:
        from skills.loader import discover_markdown_skills
        md_skills = discover_markdown_skills()
        md_dict: Dict[str, Skill] = {}
        for s in md_skills:
            if s.name in _PYTHON_SKILLS:
                print(f"[Skill Registry] markdown skill '{s.name}' at {s.path} conflicts with Python skill, skipping markdown", flush=True)
                continue
            if s.name in md_dict:
                print(f"[Skill Registry] duplicate markdown skill '{s.name}' at {s.path}, skipping", flush=True)
                continue
            md_dict[s.name] = s
        return md_dict
    except Exception as e:
        print(f"[Skill Registry] failed to load markdown skills: {e}", flush=True)
        return {}

_MARKDOWN_SKILLS: Dict[str, Skill] = _load_markdown_skills()

# Unified registry
_SKILLS: Dict[str, Skill] = {**_PYTHON_SKILLS, **_MARKDOWN_SKILLS}


def get_skill(name: str) -> Optional[Skill]:
    return _SKILLS.get(name)


def all_skills() -> List[Skill]:
    return list(_SKILLS.values())


def all_python_skills() -> List[Skill]:
    return list(_PYTHON_SKILLS.values())


def all_markdown_skills() -> List[Skill]:
    return list(_MARKDOWN_SKILLS.values())


def reload_skills(root: Path | None = None) -> None:
    """Reload markdown skills (useful for tests with temp dirs)."""
    global _MARKDOWN_SKILLS, _SKILLS
    try:
        from skills.loader import discover_markdown_skills
        md_skills = discover_markdown_skills(root) if root else discover_markdown_skills()
        md_dict: Dict[str, Skill] = {}
        for s in md_skills:
            if s.name in _PYTHON_SKILLS:
                continue
            if s.name not in md_dict:
                md_dict[s.name] = s
        _MARKDOWN_SKILLS = md_dict
        _SKILLS = {**_PYTHON_SKILLS, **_MARKDOWN_SKILLS}
        # Invalidate resolver cache
        try:
            from skills.resolver import _refresh_index
            _refresh_index()
        except Exception:
            pass
    except Exception as e:
        print(f"[Skill Registry] reload failed: {e}", flush=True)


def skill_catalog_prompt() -> str:
    """
    Renders a compact description of all skills for the planner prompt, so
    the routing step can decide which skill(s) apply to a given message.
    """
    lines = ["Available skills:"]
    for s in all_skills():
        # Include version/type for markdown skills for richer catalog
        extra = ""
        if s.source == "markdown":
            ver = f" v{s.version}" if s.version else ""
            typ = f" [{s.skill_type}]" if s.skill_type else ""
            extra = f"{ver}{typ}"
        lines.append(f"- {s.name}{extra}: {s.description}")
    return "\n".join(lines)
