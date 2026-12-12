"""Deterministic offline evaluation runner for AURA.

Runs JSON case files under evals/cases/ against the real backend code
(router, tool registry, skill resolver, reminder store) without any LLM
or network calls. The reminder DB is redirected to a temporary file.

Usage (from repo root):
    python evals/run_evals.py [--cases DIR] [--results DIR]

Writes evals/results/eval_<timestamp>.json and exits non-zero on failure.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
import traceback
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
sys.path.insert(0, str(BACKEND_DIR))


def _setup_isolated_db() -> Path:
    """Point memory.reminders at a temp DB before anything opens it."""
    import memory.reminders as reminders

    tmp_dir = Path(tempfile.mkdtemp(prefix="aura_eval_"))
    reminders.DB_PATH = tmp_dir / "reminders.db"
    reminders.init_db()
    return tmp_dir


def _eval_routing(case, ctx) -> tuple[bool, str]:
    from core.session import Session

    session = Session("eval")
    if case.get("force_moe"):
        session.debug_flags["force_moe"] = True
    decision = ctx["router"].score(case["query"], session)
    ok = decision.route == case["expected_route"]
    return ok, f"route={decision.route} score={decision.score} expected={case['expected_route']}"


def _eval_tool_match(case, ctx) -> tuple[bool, str]:
    tool = ctx["registry"].match(case["query"])
    actual = tool.name if tool else None
    ok = actual == case.get("expected_tool")
    return ok, f"matched={actual} expected={case.get('expected_tool')}"


def _eval_registry_get(case, ctx) -> tuple[bool, str]:
    tool = ctx["registry"].get(case["name"])
    actual = tool.name if tool else None
    ok = actual == case.get("expected_tool")
    return ok, f"tool={actual} expected={case.get('expected_tool')}"


def _eval_registry_match_from(case, ctx) -> tuple[bool, str]:
    tool = ctx["registry"].match_from(case["query"], case.get("allowed_names", []))
    actual = tool.name if tool else None
    ok = actual == case.get("expected_tool")
    return ok, f"matched={actual} expected={case.get('expected_tool')}"


def _eval_skill_by_name(case, ctx) -> tuple[bool, str]:
    from skills.resolver import resolve_by_name

    skill = resolve_by_name(case["name"])
    actual = skill.name if skill else None
    ok = actual == case.get("expected_skill")
    return ok, f"skill={actual} expected={case.get('expected_skill')}"


def _eval_skill_by_task_type(case, ctx) -> tuple[bool, str]:
    from skills.resolver import resolve_by_task_type

    skill = resolve_by_task_type(case["task_type"])
    actual = skill.name if skill else None
    ok = actual == case.get("expected_skill")
    return ok, f"skill={actual} expected={case.get('expected_skill')}"


def _eval_skill_by_query(case, ctx) -> tuple[bool, str]:
    from skills.resolver import resolve_by_query

    skill = resolve_by_query(case["query"])
    actual = skill.name if skill else None
    ok = actual == case.get("expected_skill")
    return ok, f"skill={actual} expected={case.get('expected_skill')}"


def _eval_reminder_lifecycle(case, ctx) -> tuple[bool, str]:
    from memory.reminders import add_reminder, complete_reminder, list_reminders

    created_id = None
    for step in case["steps"]:
        op = step["op"]
        if op == "add":
            reminder = add_reminder(step["text"], step["due_date"], step.get("time_str", ""))
            created_id = reminder.id
        elif op == "assert_listed":
            texts = [r.text for r in list_reminders()]
            if not any(step["text_contains"] in t for t in texts):
                return False, f"expected reminder containing {step['text_contains']!r} in list, got {texts}"
        elif op == "complete_first_with_text":
            target = next((r for r in list_reminders() if step["text_contains"] in r.text), None)
            if target is None:
                return False, f"no active reminder containing {step['text_contains']!r} to complete"
            complete_reminder(target.id)
        elif op == "assert_not_listed":
            texts = [r.text for r in list_reminders()]
            if any(step["text_contains"] in t for t in texts):
                return False, f"reminder containing {step['text_contains']!r} still listed after completion"
        else:
            return False, f"unknown step op: {op}"
    return True, f"lifecycle ok (created_id={created_id})"


HANDLERS = {
    "routing": _eval_routing,
    "tool_match": _eval_tool_match,
    "registry_get": _eval_registry_get,
    "registry_match_from": _eval_registry_match_from,
    "skill_by_name": _eval_skill_by_name,
    "skill_by_task_type": _eval_skill_by_task_type,
    "skill_by_query": _eval_skill_by_query,
    "reminder_lifecycle": _eval_reminder_lifecycle,
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Run AURA offline evaluations")
    parser.add_argument("--cases", default=str(Path(__file__).parent / "cases"))
    parser.add_argument("--results", default=str(Path(__file__).parent / "results"))
    args = parser.parse_args()

    cases_dir = Path(args.cases)
    results_dir = Path(args.results)
    results_dir.mkdir(parents=True, exist_ok=True)

    _setup_isolated_db()

    from core.router import Router
    from tools.registry import ToolRegistry

    ctx = {"router": Router(), "registry": ToolRegistry()}

    results = []
    passed = failed = 0
    for case_file in sorted(cases_dir.glob("*.json")):
        payload = json.loads(case_file.read_text(encoding="utf-8"))
        suite = payload.get("suite", case_file.stem)
        for case in payload.get("cases", []):
            handler = HANDLERS.get(case.get("type", ""))
            if handler is None:
                ok, detail = False, f"unknown case type: {case.get('type')!r}"
            else:
                try:
                    ok, detail = handler(case, ctx)
                except Exception:
                    ok, detail = False, "exception:\n" + traceback.format_exc()
            entry = {
                "suite": suite,
                "id": case.get("id", "<no-id>"),
                "type": case.get("type"),
                "passed": ok,
                "detail": detail,
            }
            results.append(entry)
            if ok:
                passed += 1
                print(f"PASS {suite}/{entry['id']}: {detail}")
            else:
                failed += 1
                print(f"FAIL {suite}/{entry['id']}: {detail}")

    timestamp = time.strftime("%Y%m%d_%H%M%S")
    out_path = results_dir / f"eval_{timestamp}.json"
    out_path.write_text(
        json.dumps(
            {
                "timestamp": timestamp,
                "passed": passed,
                "failed": failed,
                "total": passed + failed,
                "results": results,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\n{passed} passed, {failed} failed, {passed + failed} total")
    print(f"Results written to {out_path}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
