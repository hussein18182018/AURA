# Contributing

AURA is a personal, local-first project shared in the hope it is
useful. Contributions that keep it local, deterministic where possible,
and honest about limitations are welcome.

## Development setup

See `docs/INSTALLATION.md` for the full setup. Short version:

```bash
# Backend (from repo root, with your venv active)
pip install -r requirements-dev.txt   # runtime deps + pytest
# optional lint/type tooling: pip install -e ".[dev]"

# Frontend
cd frontend
npm ci
```

## Before opening a PR

1. Run the test suite and the offline evaluations — both must pass:

   ```bash
   python -m pytest tests -q
   python evals/run_evals.py
   ```

2. If you changed routing weights/thresholds, tool trigger patterns, or
   reminder behavior, update the corresponding cases in `evals/cases/`
   and unit tests in `tests/unit/` in the same PR. Note that eval
   expectations describe **current verified behavior** (regression
   suite) — see `docs/EVALUATION.md`.
3. Run lint/type checks if you have them installed:
   `ruff check backend tests evals` (configuration in `pyproject.toml`).
4. Add a `CHANGELOG.md` entry under **Unreleased**.

## Ground rules

- **Local-first:** no new required cloud services or API keys for core
  features. Optional integrations must stay optional and configured via
  environment variables (see `.env.example`).
- **No secrets or personal data in the repo.** `.env`, the reminders
  DB, FAISS indexes under `memory/store/`, and `backend/store/` are
  git-ignored — keep it that way and check `git status` before
  committing.
- **Deterministic tools:** tools in `backend/tools/implementations/`
  are matched by regex triggers and should return structured
  `ToolResult`s; keep side-effectful tools as narrow as `app_control`
  (explicit allowlists over free-form commands).
- **Tests offline:** new tests must not call Ollama, the network, or a
  Claude/MoE provider. Mock providers/embedders as in
  `tests/unit/test_api_unit.py` and `tests/unit/test_rag_unit.py`.
- **Documentation:** update `README.md`/`docs/ARCHITECTURE.md` when you
  change behavior, and `docs/SECURITY.md` when you change a trust
  boundary. Only claim behavior you verified.

## Reporting issues

Include: OS, Python/Node versions, how you started the backend
(command + relevant `AURA_` config **without secrets**), steps to
reproduce, and the relevant log lines / `/system/health` output.
