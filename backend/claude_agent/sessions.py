"""
claude_agent/sessions.py — persistent registry of Claude Code delegation
sessions, keyed by Claude's OWN session_id (captured from the --output-
format json/stream-json result — see runner.py). This is the id that
`claude --resume <id>` and `claude -p --resume <id>` both need, per
https://code.claude.com/docs/en/sessions.

Storage follows the same pattern used elsewhere in this codebase — a
single JSON file under .aura/, no new database.
"""
from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

REGISTRY_PATH = Path(".aura/claude_sessions.json")
_lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()

# ---- human-readable title generation (deterministic, no LLM) ----
_PRESERVE = {"AURA", "HUD", "Claude", "Ollama", "FAISS", "RAG", "API"}
_BOILER_RE = re.compile(
    r"you are working inside.*?aura project.*?(?:delegated task.*?layer\.)?|"
    r"##\s*(task|mode|constraints)\b|"
    r"implement this as a new.*?feature.*?before finishing\.|"
    r"inspect the repository yourself.*?find what you need\.|"
    r"keep changes scoped.*?requires\.|"
    r"when finished.*?verified.*?",
    re.I | re.S,
)
_STRIP_PHRASES = [
    "you are working inside the aura project as a delegated task from aura's own assistant layer.",
    "you are working inside the aura project",
]

def generate_title(raw: str) -> str:
    """Deterministic 3-7 word human title from delegation intent."""
    if not raw or not raw.strip():
        return "Claude task"
    t = raw.strip()
    # Strip BOM / boilerplate markers
    # If prompt contains ## Task, extract that section
    m = re.search(r"##\s*Task\s*\n(.+?)(?:\n##|\Z)", t, re.I | re.S)
    if m:
        t = m.group(1).strip()
    # Remove boilerplate blocks
    t = _BOILER_RE.sub(" ", t)
    for p in _STRIP_PHRASES:
        t = re.sub(re.escape(p), " ", t, flags=re.I)
    # Take first meaningful sentence / clause
    # Split on period/newline, take first non-empty substantial line
    candidates = re.split(r"[\r\n]+", t)
    first = ""
    for cand in candidates:
        cand = cand.strip().strip("\"'").strip()
        if len(cand) >= 4 and not cand.lower().startswith(("mode", "constraints", "- ")):
            first = cand
            break
    if not first:
        first = t.strip()[:120]
    # Remove leading "Task" / "Please" filler
    first = re.sub(r"^(task\s*[:\-]\s*|please\s+)", "", first, flags=re.I).strip()
    # Cut at first sentence end if long
    if "." in first:
        sent = first.split(".")[0].strip()
        if 10 <= len(sent) <= 140:
            first = sent
    # Clean punctuation, keep words
    first = re.sub(r"[^A-Za-z0-9\s\-/]", " ", first)
    first = re.sub(r"\s+", " ", first).strip()
    words = first.split()
    if not words:
        return "Claude task"
    # Preserve capped product names, else Title Case first word, lowercase rest except preserves
    # Aim for 3-7 words, ideally 4-5
    # Remove leading articles for brevity if too long
    if len(words) > 7:
        # Trim to ~5-6 words, keep important tokens
        # Drop trailing filler words
        words = words[:7]
    # If very short (<3 words), keep as is
    # Build title with smart casing
    out = []
    for i, w in enumerate(words):
        # Check preserve map case-insensitive
        matched = next((p for p in _PRESERVE if p.lower() == w.lower()), None)
        if matched:
            out.append(matched)
        elif i == 0:
            out.append(w.capitalize())
        else:
            # Keep lower unless it's an acronym
            out.append(w.lower() if len(w) <= 3 and w.islower() else w.capitalize() if w.lower() not in ("and","or","the","to","a","of","in","for") else w.lower())
    title = " ".join(out).strip()
    # Final length guard 3-7 words; if 1-2 words pad is ok, if >7 truncate
    parts = title.split()
    if len(parts) > 7:
        title = " ".join(parts[:7])
    if len(parts) == 1:
        title = parts[0].capitalize()
    # Avoid boiler phrases leaking
    low = title.lower()
    if low.startswith("you are working") or low.startswith("task ") or low.startswith("mode "):
        return "Claude task"
    return title or "Claude task"


_BOOKKEEPING = {"task.md", "context.md", "progress.md", "log.txt", "run_claude.bat", "result.json", "result.json.err"}

def scan_workspace_files(workspace: str) -> list[str]:
    """Return list of user-created/modified files in the task workspace, excluding bookkeeping files.
    This is the authoritative source for 'Files' metadata — not the title, not a hard-coded count."""
    if not workspace:
        return []
    p = Path(workspace)
    if not p.exists() or not p.is_dir():
        return []
    files: list[str] = []
    for child in p.iterdir():
        if child.is_file() and child.name not in _BOOKKEEPING:
            files.append(child.name)
    return sorted(files)

@dataclass
class ClaudeSessionRecord:
    session_id: str            # Claude's own id, captured from the result event
    task_id: str                # AURA's own bookkeeping id (== the task dir slug)
    name: str                   # human title (stable, generated once)
    prompt: str
    workspace: str
    title: str = ""             # canonical human title (mirrors name for new records)
    status: str = "starting"    # starting|working|completed|failed|cancelled|waiting
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)
    agent: str = "claude-code"
    mode: str = "headless"
    pid: Optional[int] = None
    result: Optional[str] = None
    error: Optional[str] = None
    cost_usd: Optional[float] = None
    duration_ms: Optional[int] = None
    num_turns: Optional[int] = None
    last_event: Optional[str] = None
    stage: str = "Working"
    last_action: str = "Generating response"
    files_changed: int = 0
    files: list = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        if not d.get("title"):
            d["title"] = d.get("name") or generate_title(d.get("prompt",""))
        return d


def _read_all() -> dict[str, dict]:
    if not REGISTRY_PATH.exists():
        return {}
    try:
        return json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write_all(data: dict[str, dict]) -> None:
    REGISTRY_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = REGISTRY_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(REGISTRY_PATH)  # atomic on both POSIX and Windows (same volume)


def upsert(record: ClaudeSessionRecord) -> None:
    with _lock:
        data = _read_all()
        record.updated_at = _now()
        data[record.session_id] = record.to_dict()
        _write_all(data)


def update_fields(session_id: str, **fields) -> Optional[dict]:
    with _lock:
        data = _read_all()
        rec = data.get(session_id)
        if rec is None:
            return None
        rec.update(fields)
        rec["updated_at"] = _now()
        data[session_id] = rec
        _write_all(data)
        return rec


def rekey(old_key: str, new_session_id: str) -> Optional[dict]:
    """Called once a real Claude session_id arrives (see runner.py) —
    records are first written under a temporary placeholder key
    (task_id) before Claude has assigned/reported an id, then moved to
    the real key the moment it's known."""
    with _lock:
        data = _read_all()
        rec = data.pop(old_key, None)
        if rec is None:
            return None
        rec["session_id"] = new_session_id
        rec["updated_at"] = _now()
        data[new_session_id] = rec
        _write_all(data)
        return rec


def get(session_id: str) -> Optional[dict]:
    return _read_all().get(session_id)


def list_all() -> list[dict]:
    items = list(_read_all().values())
    for r in items:
        if not r.get("title"):
            cand = r.get("name") or ""
            if cand.startswith("You are working") or len(cand) > 45 and "delegated task" in cand.lower():
                r["title"] = generate_title(r.get("prompt", "") or cand)
                r["name"] = r["title"]
            else:
                r["title"] = cand
                if not r.get("name"):
                    r["name"] = cand
        # Fix stale terminal metadata: status is authoritative, stage/last_action must reflect it
        st = (r.get("status") or "").lower()
        if st == "completed":
            if r.get("stage") in (None, "", "Working", "Generating response"):
                r["stage"] = "Completed"
            if r.get("last_action") in (None, "", "Generating response", "Working"):
                r["last_action"] = "Task completed"
        elif st == "failed":
            if r.get("stage") in (None, "", "Working", "Generating response"):
                r["stage"] = "Failed"
            if r.get("last_action") in (None, "", "Generating response", "Working"):
                err = (r.get("error") or "")[:120].strip()
                r["last_action"] = err or "Task failed"
        # Backfill Files from workspace inspection if not yet persisted (only for non-failed tasks)
        # Failed tasks that errored before file creation must not gain files from later successful run in same dir
        if not r.get("files_changed") and (r.get("status") or "").lower() != "failed":
            try:
                files = scan_workspace_files(r.get("workspace") or "")
                if files:
                    r["files"] = files
                    r["files_changed"] = len(files)
            except Exception:
                pass
        # Ensure files fields exist
        if "files" not in r:
            r["files"] = []
        if "files_changed" not in r:
            r["files_changed"] = len(r["files"]) if isinstance(r.get("files"), list) else 0
    return sorted(items, key=lambda r: r.get("updated_at", ""), reverse=True)


def most_recent() -> Optional[dict]:
    items = list_all()
    return items[0] if items else None