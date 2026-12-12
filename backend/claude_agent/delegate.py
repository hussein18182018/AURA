"""
claude_agent/delegate.py — task specification + task-directory bookkeeping
for AURA's Claude Code delegation feature.

This module ONLY builds and persists the task artifacts (task.md,
context.md) and the TaskSpec used by runner.py — it never launches a
process itself (see runner.py) and is not yet wired into the
orchestrator's skill/planner machinery (that's a later phase; Phase 1 is
triggered by an explicit HTTP call from the HUD, not natural language).

Phase 1 scope: manual, one-shot, non-interactive delegation only. No
live status streaming, no task modes beyond "build", no CONTINUE support
yet — session_id is generated and stored now purely so a future
--resume-based CONTINUE mode can reuse these task directories without a
migration.
"""
from __future__ import annotations

import os
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

# Root of the AURA checkout — the subprocess cwd where Claude inspects/edits
# files. Defaults to this repository root (backend/claude_agent/ -> repo root)
# and can be overridden with AURA_CLAUDE_WORKSPACE or AURA_PROJECT_ROOT.
AURA_PROJECT_ROOT = Path(
    os.environ.get("AURA_CLAUDE_WORKSPACE")
    or os.environ.get("AURA_PROJECT_ROOT")
    or Path(__file__).resolve().parents[2]
)

# Where AURA stores its own delegation bookkeeping — task.md/context.md/
# progress.md/log.txt per task. Lives under the project root so it's
# versionable alongside the rest of AURA if desired, but is never itself
# fed to Claude as part of the prompt beyond what build_prompt() below
# explicitly includes — Claude is expected to inspect the real repo
# itself, not be handed a dump of it.
TASKS_ROOT = Path(os.environ.get("AURA_CLAUDE_TASKS_ROOT") or (AURA_PROJECT_ROOT / ".aura" / "claude_tasks"))

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _slugify(text: str, max_len: int = 40) -> str:
    slug = _SLUG_RE.sub("-", text.lower()).strip("-")
    return (slug or "task")[:max_len].rstrip("-")


@dataclass
class TaskSpec:
    mode: str  # "build" for Phase 1 — other modes arrive in a later phase
    task_text: str
    session_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    slug: str = ""
    dir_path: Optional[Path] = None

    def __post_init__(self) -> None:
        if not self.slug:
            self.slug = _slugify(self.task_text)
        if self.dir_path is None:
            date_prefix = datetime.now().strftime("%Y-%m-%d")
            self.dir_path = TASKS_ROOT / f"{date_prefix}_{self.slug}"


def create_task_dir(spec: TaskSpec) -> Path:
    """Creates the task directory and writes task.md. Raises on a real
    filesystem error rather than swallowing it — an AURA-delegated task
    the user can't find afterward is a real problem, not something to
    fail silently on the way some best-effort preference writes
    elsewhere in this codebase deliberately do."""
    spec.dir_path.mkdir(parents=True, exist_ok=True)
    task_md = spec.dir_path / "task.md"
    task_md.write_text(
        f"# Task\n\n"
        f"**Mode:** {spec.mode}\n"
        f"**Created:** {spec.created_at}\n"
        f"**Claude session ID:** {spec.session_id}\n\n"
        f"## Request\n\n{spec.task_text}\n",
        encoding="utf-8",
    )
    return spec.dir_path


# ---- prompt construction ------------------------------------------------
# Deliberately NOT a repo dump. Just the user's intent, a couple of hard
# constraints, and an explicit instruction for Claude to inspect the repo
# itself — Claude Code is useful specifically because it can do that;
# AURA shouldn't try to replicate that reasoning here.

_MODE_INSTRUCTIONS = {
    "build": (
        "Implement this as a new, working feature. Create whatever files "
        "are needed. Run and verify it works before finishing."
    ),
}

_BASE_CONSTRAINTS = (
    "- This is the AURA project — a personal AI assistant ecosystem "
    "(Python/FastAPI backend, React HUD).\n"
    "- Inspect the repository yourself before making changes — you were "
    "deliberately NOT given a dump of the codebase; find what you need.\n"
    "- Keep changes scoped to what this task actually requires.\n"
    "- When finished, briefly summarize what you did and how it was "
    "verified (tests run, manual check, etc.).\n"
)


def build_prompt(spec: TaskSpec) -> str:
    mode_instruction = _MODE_INSTRUCTIONS.get(spec.mode, _MODE_INSTRUCTIONS["build"])
    return (
        f"You are working inside the AURA project as a delegated task "
        f"from AURA's own assistant layer.\n\n"
        f"## Task\n{spec.task_text}\n\n"
        f"## Mode\n{mode_instruction}\n\n"
        f"## Constraints\n{_BASE_CONSTRAINTS}"
    )


def write_context(spec: TaskSpec, prompt: str) -> Path:
    context_md = spec.dir_path / "context.md"
    context_md.write_text(prompt, encoding="utf-8")
    return context_md
