"""
Tests for Markdown Skills foundation (Phase 1).
"""
import shutil
import tempfile
from pathlib import Path

import pytest

from skills.base_skill import Skill
from skills.registry import all_skills, all_python_skills, all_markdown_skills, get_skill, skill_catalog_prompt, reload_skills
from skills.loader import discover_markdown_skills, load_markdown_skills
from skills.resolver import resolve_by_name, resolve_by_task_type, resolve_by_tool_metadata, resolve_by_query, resolve_skill


def _write_skill(root: Path, dirname: str, text: str) -> Path:
    d = root / dirname
    d.mkdir(parents=True, exist_ok=True)
    p = d / "SKILL.md"
    p.write_text(text, encoding="utf-8")
    return p


def _sample_root(root: Path) -> Path:
    """Synthetic markdown skills used in place of bundled md/ skills."""
    _write_skill(root, "doc-tools", """---
name: doc-tools
description: Reads and summarizes local documents
version: 1.0
type: document
capabilities:
  - document-reading
tools:
  - file_reader
dependencies:
  - python-docx
---
# Doc Tools
Read local documents.
""")
    _write_skill(root, "checker", """---
name: checker
description: Validates document structure
version: 1.0
type: validation
capabilities:
  - structure-validation
tools:
  - system_monitor
---
# Checker
Validate documents.
""")
    return root


def _restore_registry():
    reload_skills()

# Test 1: Python skill registration
def test_python_skill_registration():
    py = all_python_skills()
    names = {s.name for s in py}
    assert {"secretary", "researcher", "advisor"} <= names
    for s in py:
        assert s.source == "python"
        assert s.name and s.description and s.system_prompt

# Test 2: Markdown discovery (synthetic temp root; release bundles no md/ skills)
def test_markdown_discovery(tmp_path):
    root = _sample_root(tmp_path / "md")
    md = discover_markdown_skills(root)
    names = {s.name for s in md}
    assert {"doc-tools", "checker"} <= names
    for s in md:
        assert s.source == "markdown"
        assert s.path and Path(s.path).exists()
        assert s.path.endswith("SKILL.md")

# Test 3: frontmatter parsing
def test_frontmatter_parsing(tmp_path):
    root = _sample_root(tmp_path / "md")
    by_name = {s.name: s for s in discover_markdown_skills(root)}

    doc = by_name["doc-tools"]
    assert doc.version == "1.0"
    assert doc.skill_type == "document"
    assert "document-reading" in doc.capabilities
    assert "file_reader" in doc.allowed_tools
    assert "python-docx" in doc.dependencies

    checker = by_name["checker"]
    assert checker.skill_type == "validation"
    assert "structure-validation" in checker.capabilities

# Test 4: metadata validation (missing required fields → skipped)
def test_metadata_validation():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # Valid skill
        valid_dir = root / "valid"
        valid_dir.mkdir()
        (valid_dir / "SKILL.md").write_text("""---
name: valid-skill
description: A valid test skill
version: 1.0
type: utility
---
# Valid
Body
""", encoding="utf-8")
        # Missing name
        invalid_dir = root / "invalid"
        invalid_dir.mkdir()
        (invalid_dir / "SKILL.md").write_text("""---
description: Missing name
---
# Invalid
""", encoding="utf-8")
        # Missing description
        invalid2_dir = root / "invalid2"
        invalid2_dir.mkdir()
        (invalid2_dir / "SKILL.md").write_text("""---
name: invalid2
---
# Invalid2
""", encoding="utf-8")
        skills = discover_markdown_skills(root)
        names = {s.name for s in skills}
        assert "valid-skill" in names
        assert "invalid2" not in names  # missing description → skipped
        # invalid (missing name) should not produce a skill with that name
        assert len([s for s in skills if s.name == "valid-skill"]) == 1

# Test 5: deterministic resolution
def test_deterministic_resolution(tmp_path):
    root = _sample_root(tmp_path / "md")
    try:
        reload_skills(root)
        # By explicit name
        assert resolve_by_name("doc-tools").name == "doc-tools"
        assert resolve_by_name("DOC-TOOLS").name == "doc-tools"  # case insensitive
        # By task_type (mapped python skill + fallback to skill name)
        assert resolve_by_task_type("research").name == "researcher"
        assert resolve_by_task_type("doc-tools").name == "doc-tools"
        assert resolve_by_task_type("checker").name == "checker"
        # By tool metadata
        assert resolve_by_tool_metadata("file_reader").name == "doc-tools"
        assert resolve_by_tool_metadata("system_monitor").name == "checker"
        # By query explicit skill prefix
        assert resolve_by_query("skill: doc-tools please").name == "doc-tools"
        # Unified resolver priority: explicit > task_type > tool > query
        assert resolve_skill(explicit_name="checker", task_type="doc-tools").name == "checker"
        assert resolve_skill(task_type="doc-tools", tool_name="system_monitor").name == "doc-tools"
        assert resolve_skill(tool_name="file_reader", query="skill: checker").name == "doc-tools"
        assert resolve_skill(query="skill: checker").name == "checker"
    finally:
        _restore_registry()

# Test 6: missing skill handling
def test_missing_skill_handling():
    assert resolve_by_name("nonexistent-skill-xyz") is None
    assert resolve_by_task_type("nonexistent_task") is None
    assert resolve_by_query("completely unrelated query about weather") is None
    assert resolve_skill(query="hello how are you") is None
    assert get_skill("no-such-skill") is None

# Test 7: malformed SKILL.md handling (no crash)
def test_malformed_skill_handling():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # Malformed YAML
        bad_dir = root / "bad"
        bad_dir.mkdir()
        (bad_dir / "SKILL.md").write_text("""---
name: bad-skill
description: bad
version: [unclosed
---
# Bad
""", encoding="utf-8")
        # Missing frontmatter delimiters
        bad2_dir = root / "bad2"
        bad2_dir.mkdir()
        (bad2_dir / "SKILL.md").write_text("# No frontmatter\nJust body", encoding="utf-8")
        # Invalid name pattern
        bad3_dir = root / "bad3"
        bad3_dir.mkdir()
        (bad3_dir / "SKILL.md").write_text("""---
name: "Bad Name With Spaces"
description: bad name
---
# Bad3
""", encoding="utf-8")
        skills = discover_markdown_skills(root)
        # All malformed should be skipped, no exception
        assert len(skills) == 0

# Test 8: duplicate skill handling
def test_duplicate_skill_handling():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for i in (1, 2):
            d = root / f"dup{i}"
            d.mkdir()
            (d / "SKILL.md").write_text(f"""---
name: duplicate-test
description: Duplicate {i}
version: 1.{i}
type: utility
---
# Dup {i}
""", encoding="utf-8")
        skills = discover_markdown_skills(root)
        # Should have only one, duplicate skipped
        assert len([s for s in skills if s.name == "duplicate-test"]) == 1

# Test 9: mixed Python + Markdown registry
def test_mixed_registry():
    all_s = all_skills()
    py = all_python_skills()
    md = all_markdown_skills()
    assert len(all_s) == len(py) + len(md)
    # Names are unique
    names = [s.name for s in all_s]
    assert len(names) == len(set(names))
    # No markdown name conflicts with python
    py_names = {s.name for s in py}
    md_names = {s.name for s in md}
    assert py_names.isdisjoint(md_names)

# Test 10: planner visibility
def test_planner_visibility(tmp_path):
    root = _sample_root(tmp_path / "md")
    try:
        reload_skills(root)
        catalog = skill_catalog_prompt()
        assert "Available skills:" in catalog
        # Python skills in catalog
        assert "secretary:" in catalog
        assert "researcher:" in catalog
        # Markdown skills in catalog with version/type
        assert "doc-tools" in catalog
        assert "checker" in catalog
        # Version extra
        assert "v1.0" in catalog
    finally:
        _restore_registry()

# Test 11: reload with temp root (isolation)
def test_reload_with_temp_root():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        d = root / "custom"
        d.mkdir()
        (d / "SKILL.md").write_text("""---
name: custom-temp-skill
description: Custom temp skill for reload test
version: 2.0
type: utility
capabilities:
  - custom-cap
tools:
  - file_reader
---
# Custom
Custom instructions
""", encoding="utf-8")
        # Discover directly without touching the registry
        skills = discover_markdown_skills(root)
        assert any(s.name == "custom-temp-skill" for s in skills)
        assert get_skill("custom-temp-skill") is None
        # Registry reload with temp root makes it visible; production skills remain
        try:
            reload_skills(root)
            assert get_skill("custom-temp-skill") is not None
            assert get_skill("secretary") is not None
        finally:
            _restore_registry()
        assert get_skill("custom-temp-skill") is None
        assert get_skill("secretary") is not None
