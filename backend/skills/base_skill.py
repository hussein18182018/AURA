"""
skills/base_skill.py

Defines the Skill contract used by the orchestrator's planning layer.

Important: a Skill is NOT a separate model or process. It's a scoped
configuration (system-prompt fragment + tool whitelist + memory namespace)
applied to a single call against the *same* already-loaded dense/MoE model.
This is deliberate — the RTX 3060's 12GB ceiling can't support multiple
resident models, so "delegation" here means prompt/tool scoping, not
spinning up parallel agents.
"""

from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class Skill:
    name: str
    description: str  # used by the planner to decide when to invoke this skill
    system_prompt: str  # merged into the base AURA persona prompt for this call
    allowed_tools: List[str] = field(default_factory=list)  # names from tools/registry.py
    memory_namespace: Optional[str] = None  # scopes RAG retrieval, e.g. "secretary"

    # --- Extended metadata for Markdown skills (backwards compatible) ---
    version: str = "1.0"
    skill_type: Optional[str] = None  # maps from frontmatter `type` (document, qa, etc.)
    capabilities: List[str] = field(default_factory=list)
    dependencies: List[str] = field(default_factory=list)
    instructions: Optional[str] = None
    constraints: Optional[str] = None
    examples: Optional[str] = None
    source: str = "python"  # "python" | "markdown"
    path: Optional[str] = None  # filesystem path for markdown skills

    def build_prompt(self, base_persona_prompt: str) -> str:
        """Merge persona + skill-specific instructions into one system prompt."""
        parts = [base_persona_prompt.strip(), self.system_prompt.strip()]
        return "\n\n".join(p for p in parts if p)
