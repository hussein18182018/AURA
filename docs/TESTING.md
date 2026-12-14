# Testing

AURA has two automated test layers, both fully offline — no Ollama, no
network, and no cloud credentials are required:

1. **pytest suite** (`tests/`) — unit and regression tests.
2. **Evaluation suite** (`evals/`) — deterministic case files executed
   by `evals/run_evals.py` (see `docs/EVALUATION.md`).

## Running the tests

Install the development dependencies (runtime requirements + `pytest`)
from the repository root:

```bash
pip install -r requirements-dev.txt
```

Then run the suite **and** the offline evaluations from the repository
root:

```bash
python -m pytest tests -q
python evals/run_evals.py
```

Notes:

- The tests do not require `pytest-asyncio` (async code under test is
  driven with `asyncio.run`); `pyproject.toml` sets `asyncio_mode =
  "auto"`, which is simply inactive without the plugin.
- Importing the backend pulls in `sentence-transformers` (via
  `backend/models/embeddings.py`, imported by `backend/memory/rag.py`),
  so `torch` (a `sentence-transformers` dependency) must be installed —
  but no embedding *model* is downloaded during tests: the embedder is
  either faked or never instantiated.

(`tests/conftest.py` puts `backend/` on `sys.path`, so running from
the repository root works. Running `python -m pytest ../tests` from
inside `backend/` also works.)

Useful variants:

```bash
python -m pytest tests/unit -q                 # unit tests only
python -m pytest tests/test_reminders.py -q    # one file
python -m pytest tests -q --cov=backend        # with coverage (needs pytest-cov)
```

## Test layout

| Path | Covers |
|------|--------|
| `tests/test_reminders.py` | Reminder lifecycle, date/time/title parsing, tool intent matching, response formatting (regression suite) |
| `tests/test_workspace.py` | Workspace notes/reminders/tasks API logic against a temp DB |
| `tests/test_skills_md.py` | Markdown `SKILL.md` discovery/parsing/registry/resolver (synthetic temp-root skills) |
| `tests/unit/test_router_unit.py` | Router thresholds, `force_moe` flag, reasoning stickiness |
| `tests/unit/test_tool_registry_unit.py` | Tool registration/lookup, invalid args, failing tools, chain-loop guard |
| `tests/unit/test_approval_policy_unit.py` | App-control allowlist policy, clarification formatting, session pending-clarification state |
| `tests/unit/test_settings_unit.py` | Settings defaults with missing env vars, env overrides, invalid values |
| `tests/unit/test_rag_unit.py` | RAG index/retrieve/namespace filtering against a temporary FAISS store with a fake embedder |
| `tests/unit/test_api_unit.py` | HTTP request validation (422s), unknown-tool errors, debug flags, mocked `/chat` streaming |

## Mocking strategy

- **LLM providers are never called.** API tests substitute a fake
  orchestrator into `app.state`; router/registry tests exercise pure
  logic.
- **Embeddings are faked** in RAG unit tests with a deterministic
  bag-of-words embedder, so no model download occurs.
- **Databases are temporary.** Reminder/workspace tests point
  `memory.reminders.DB_PATH` at a temp file (workspace tests) or clean
  rows around each test (reminder regression tests); the evaluation
  runner always uses a temp DB.
- **Negative tests are included** for invalid settings values, unknown
  tools/skills/apps, disallowed app actions, malformed API payloads,
  and failing tools.

## Evaluations

```bash
python evals/run_evals.py
```

Writes `evals/results/eval_<timestamp>.json` and exits non-zero on any
failure. See `docs/EVALUATION.md` for the case categories and an
important note on interpreting the results (regression suite, not an
accuracy benchmark).

## Continuous integration

`.github/workflows/ci.yml` runs on pushes and pull requests to `main`:

- **Backend job:** Python 3.11, installs `requirements-dev.txt`
  (with a CPU-only `torch` wheel — importing the backend requires
  `sentence-transformers`, but the tests never run inference and no
  embedding model is downloaded), then runs `python -m pytest tests -q`
  and `python evals/run_evals.py`. No Ollama, GPU, API keys, or
  credentials are needed.
- **Frontend job:** Node 20, `npm ci` from `frontend/package-lock.json`,
  then `npm run build`.

The workflow was added after verifying the same commands locally; its
first GitHub run happens on the next push (no badge is shown until a
run exists).

## Lint / types

Ruff and mypy are configured in `pyproject.toml` (dev extras). They are
optional for running the test suite.
