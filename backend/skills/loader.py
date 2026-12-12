"""
skills/loader.py — Markdown SKILL.md discovery and parsing.

Loads declarative Markdown skills as first-class Skill objects.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Tuple

import yaml

from skills.base_skill import Skill

# Default markdown skills root
MD_ROOT = Path(__file__).parent / "md"

# Required frontmatter fields
_REQUIRED = {"name", "description"}

# Frontmatter regex: --- yaml --- body
_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n(.*)", re.DOTALL)


def _parse_skill_file(path: Path) -> Tuple[Dict, str]:
    """Parse SKILL.md into (frontmatter dict, body). Raises on malformed."""
    text = path.read_text(encoding="utf-8")
    m = _FRONTMATTER_RE.match(text)
    if not m:
        raise ValueError(f"{path}: missing frontmatter delimiters ---")
    yaml_text, body = m.group(1), m.group(2)
    try:
        meta = yaml.safe_load(yaml_text) or {}
    except yaml.YAMLError as e:
        raise ValueError(f"{path}: invalid YAML frontmatter: {e}") from e
    if not isinstance(meta, dict):
        raise ValueError(f"{path}: frontmatter must be a mapping")
    return meta, body.strip()


def _meta_to_skill(meta: Dict, body: str, path: Path) -> Skill:
    """Convert validated frontmatter + body to Skill."""
    # Validate required
    for field in _REQUIRED:
        if field not in meta or not meta[field]:
            raise ValueError(f"{path}: missing required frontmatter field '{field}'")
    name = str(meta["name"]).strip()
    description = str(meta["description"]).strip()
    if not name or not description:
        raise ValueError(f"{path}: name/description must be non-empty")
    # Normalize name: lower, hyphenated, no spaces
    if not re.match(r"^[a-z0-9_-]+$", name):
        raise ValueError(f"{path}: name '{name}' must match ^[a-z0-9_-]+$")

    version = str(meta.get("version", "1.0")).strip()
    skill_type = meta.get("type")
    if skill_type is not None:
        skill_type = str(skill_type).strip()
    capabilities = meta.get("capabilities", [])
    if isinstance(capabilities, str):
        capabilities = [capabilities]
    if not isinstance(capabilities, list):
        raise ValueError(f"{path}: capabilities must be list")
    capabilities = [str(c).strip() for c in capabilities if str(c).strip()]

    # tools in frontmatter maps to allowed_tools
    tools = meta.get("tools", [])
    if isinstance(tools, str):
        tools = [tools]
    if not isinstance(tools, list):
        raise ValueError(f"{path}: tools must be list")
    allowed_tools = [str(t).strip() for t in tools if str(t).strip()]

    dependencies = meta.get("dependencies", [])
    if isinstance(dependencies, str):
        dependencies = [dependencies]
    if not isinstance(dependencies, list):
        raise ValueError(f"{path}: dependencies must be list")
    dependencies = [str(d).strip() for d in dependencies if str(d).strip()]

    memory_namespace = meta.get("memory_namespace")
    if memory_namespace is not None:
        memory_namespace = str(memory_namespace).strip() or None

    instructions = meta.get("instructions")
    if instructions is not None:
        instructions = str(instructions)

    constraints = meta.get("constraints")
    if constraints is not None:
        constraints = str(constraints)

    examples = meta.get("examples")
    if examples is not None:
        examples = str(examples)

    # The Markdown body becomes system_prompt (with optional instructions/constraints prepended)
    # Body already contains Purpose/When to use/Workflow etc. Use as system_prompt
    system_prompt = body
    # If frontmatter had explicit instructions/constraints, prepend for clarity
    # but keep body as primary

    return Skill(
        name=name,
        description=description,
        system_prompt=system_prompt,
        allowed_tools=allowed_tools,
        memory_namespace=memory_namespace,
        version=version,
        skill_type=skill_type,
        capabilities=capabilities,
        dependencies=dependencies,
        instructions=instructions,
        constraints=constraints,
        examples=examples,
        source="markdown",
        path=str(path),
    )


def discover_markdown_skills(root: Path | None = None) -> List[Skill]:
    """Discover and parse all SKILL.md under root (default skills/md)."""
    if root is None:
        root = MD_ROOT
    if not root.exists():
        return []
    # Deterministic ordering: sorted paths
    skill_files = sorted(root.rglob("SKILL.md"))
    skills: List[Skill] = []
    seen: Dict[str, Path] = {}
    for path in skill_files:
        try:
            meta, body = _parse_skill_file(path)
            skill = _meta_to_skill(meta, body, path)
            # Duplicate detection
            if skill.name in seen:
                print(f"[Skill Loader] duplicate skill name '{skill.name}' at {path} (first at {seen[skill.name]}), skipping", flush=True)
                continue
            seen[skill.name] = path
            skills.append(skill)
        except Exception as e:
            # Malformed skill isolation: log and continue, do not crash
            print(f"[Skill Loader] skipping malformed skill {path}: {e}", flush=True)
            continue
    # Deterministic ordering by name for registry stability
    skills.sort(key=lambda s: s.name)
    return skills


def load_markdown_skills(root: Path | None = None) -> List[Skill]:
    """Public API: load markdown skills (alias for discover)."""
    return discover_markdown_skills(root)
