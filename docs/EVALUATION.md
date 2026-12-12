# Evaluation

AURA ships a deterministic, offline evaluation suite that exercises the
backend's routing, tool-selection, skill-resolution, and reminder logic
against the real code — with **no LLM calls and no network access**.

> **Important — regression suite, not an accuracy benchmark.** The
> expected outputs in `evals/cases/*.json` were derived from the
> *verified current behavior* of this codebase (actual router scores,
> actual trigger matches, actual reminder lifecycle). Passing therefore
> means "behavior did not change unexpectedly," not "the system is
> accurate" in any absolute sense. If a case fails after an intentional
> change to routing weights, thresholds, or trigger patterns, update
> the expectation deliberately in the same change — and treat the diff
> as a behavior change worth reviewing, not a test to blindly bless.

## Running

From the repository root:

```bash
python evals/run_evals.py
```

The runner:

- Adds `backend/` to `sys.path` and imports the real modules.
- Redirects the reminders SQLite DB to a temporary file
  (`memory.reminders.DB_PATH`), so evaluations never read or write
  personal data.
- Executes every case in `evals/cases/*.json`.
- Writes a timestamped report to `evals/results/eval_<timestamp>.json`.
- Exits `0` when all cases pass and `1` otherwise (CI-friendly).

## Categories

| Case file | Covers | Method |
|-----------|--------|--------|
| `routing.json` | Dense/MoE/Hybrid selection, incl. the `force_moe` debug flag | `Router.score()` with default thresholds (moe=0.6, hybrid=0.85) |
| `tool_selection.json` | Regex trigger matching for each built-in tool, plus a no-match greeting | `ToolRegistry.match()` against the discovered tool set |
| `tool_execution.json` | Reminder add → list → complete lifecycle on a temp DB | `memory.reminders` functions directly |
| `error_handling.json` | Skill resolution by name/task type, and graceful `None` results for missing skills/tools | `skills.resolver` + `ToolRegistry` lookups |

Case expectations were validated against the actual router scores and
trigger patterns in this codebase; update the JSON files when routing
weights, thresholds, or trigger patterns intentionally change.

## What this suite does not cover

- Live-model quality (answer correctness, reasoning depth) — that
  requires a running Ollama instance and human/LLM judging, and is
  deliberately excluded so the default suite stays fast and reproducible.
- Web search, Claude delegation, and file parsing against the network
  or external CLIs (their *selection* is covered; execution is not).
- RAG retrieval quality — covered indirectly by unit tests; a dedicated
  retrieval eval would need a fixed embedding corpus.

## Results

Each run appends `evals/results/eval_<YYYYMMDD_HHMMSS>.json` containing
per-case pass/fail detail, e.g. the matched route/score or tool name.
The most recent passing report is kept in the repository as a baseline;
treat regressions in routing scores or tool matching as intentional
changes that require updating the corresponding case expectations.
