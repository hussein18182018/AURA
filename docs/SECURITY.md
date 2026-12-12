# Security

AURA is a **single-user, local-first** application. It has no
authentication, no multi-tenancy, and assumes a trusted local network.
This document describes the actual trust boundaries in the code as
shipped, and — where a claim was verified — how it was tested. Nothing
here should be read as a guarantee about untested paths.

## Overview of trust boundaries

- The backend (FastAPI/Uvicorn) executes tools **with your user
  permissions** on your machine. Any process that can reach the backend
  API can drive those tools.
- LLM inference is local via Ollama (`http://localhost:11434` by
  default). Chat generation does not use cloud APIs unless you
  configure a proxy for the optional Claude integration (below).
- Conversation history, the FAISS memory index, and the reminders
  SQLite database are stored as local files on your machine.

## Network exposure

- The server binds `0.0.0.0:8000` by default (`AURA_HOST` /
  `AURA_PORT` in `backend/config/settings.py`) with **no built-in
  authentication**. Anyone who can reach port 8000 can use the full
  API, including tool execution endpoints such as `POST /run-tool`.
- CORS is restricted to `http://localhost:5173` and
  `http://localhost:3000` by default.
- **Recommendation:** for local-only use set `AURA_HOST=127.0.0.1`, or
  keep the backend behind a firewall/VPN. Do not expose port 8000 to
  the internet.

## Code execution tool (`code_executor`)

`backend/tools/implementations/code_executor.py`:

- Extracts a ` ```python ` block from the user query (or chained tool
  input) and runs it as a **subprocess with your permissions** — there
  is no sandbox. Do not treat model-generated code as safe.
- Intended mitigations in the code: the child runs with Python
  isolated mode (`-I`), a stripped environment (`PATH=/usr/bin:/bin`
  only, so proxy/env secrets are not inherited), an execution timeout
  (`AURA_CODE_EXEC_TIMEOUT_S`, default 8s, after which the process is
  killed), and POSIX resource limits (`RLIMIT_CPU`, address-space and
  process-count limits) via `preexec_fn`.
- **Verified behavior (Windows):** the tool currently **fails closed**
  on Windows — a direct invocation returned
  `status="error"`, `Execution failed: preexec_fn is not supported on
  Windows platforms`. POSIX `preexec_fn` limits are not available
  there, and the POSIX-style child `PATH`/`python3` executable would
  not resolve either. On Linux the limit path is exercised by the
  code but was **not** tested in this release's verification.
- There is no network-level isolation beyond the stripped environment;
  a child process that did run could still reach the network directly.

## App control (`app_control`)

`backend/tools/implementations/app_control_tool.py`,
`backend/tools/app_control/registry.py`, `executor.py`, `apps.yaml`:

- AURA can only open/close/focus applications **explicitly listed** in
  `apps.yaml`, and only the actions listed for that app
  (`open`, `close`, `focus`, `open_url`). `AppRegistry` is the single
  validation point: unknown apps raise `AppNotFoundError` and
  disallowed actions raise `ActionNotAllowedError` before anything
  touches the OS (covered by `tests/unit/test_approval_policy_unit.py`).
- The tool never executes a model-supplied shell command; the executor
  receives only a validated app config + canonical action.
- `claude_code` in `apps.yaml` deliberately has **no** generic launch
  command: "open Claude Code" is special-cased to the managed Claude
  session mechanism (see below) rather than spawning an unmanaged
  process.
- Executable paths in `apps.yaml` are machine-specific absolute paths;
  edit them for your machine. No real desktop apps were launched
  during release verification — only the registry validation logic was
  unit-tested.

## Claude Code delegation (optional)

`backend/tools/implementations/claude_delegation.py`,
`backend/claude_agent/runner.py`, `delegate.py`:

- Delegation is triggered only by explicit natural-language requests
  ("Use Claude to …", status queries, "open my last Claude session",
  "continue the Claude task …"). It launches your locally installed
  Claude Code CLI headlessly (`claude -p`, streamed `stream-json`
  output) with a 900-second timeout.
- **Verified argument construction:** the runner builds
  `--permission-mode acceptEdits` (file edits auto-accepted; other
  actions still follow Claude Code's own permission rules),
  a `--disallowedTools` denylist (`Bash(rm -rf*)`,
  `Bash(git push --force*)`, `Bash(git reset --hard*)`,
  `Bash(git clean -f*)`, `Bash(del /f /s /q*)`, `Bash(rmdir /s*)`,
  `Bash(format*)`), and `--add-dir <workspace>`. It does **not** pass
  `--dangerously-skip-permissions`. These arguments were verified by
  calling the runner's `_base_args()` helper during release
  verification.
- The executable is resolved from `AURA_CLAUDE_EXE` or `PATH`
  (`claude`/`claude.exe`/`claude.cmd`); if none is found, delegation
  fails without launching anything. Resolution was verified; **no live
  Claude delegation was executed during release verification**.
- Delegated tasks run inside a dedicated task directory under
  `.aura/claude_tasks/` (override `AURA_CLAUDE_TASKS_ROOT`), with the
  repository added as an allowed directory. Claude receives the task
  text and constraints — not a dump of your codebase — and inspects
  the repo itself.
- Optional proxy settings (`AURA_ANTHROPIC_BASE_URL`,
  `AURA_ANTHROPIC_API_KEY`, `AURA_LITELLM_CONFIG`, …) are passed to the
  child process environment only when explicitly configured. Keep keys
  in `.env` (git-ignored), never in code.

## Approval / clarification behavior

- The orchestrator supports a **clarification flow**: if a tool result
  has status/response_type `clarification_required`, the orchestrator
  stores `session.pending_clarification`, formats a question with
  numbered options for the user, and resumes the paused tool chain
  from the user's reply (`backend/core/orchestrator.py`,
  `backend/core/response_formatter.py`).
- **As shipped, no built-in tool emits `clarification_required`**
  (verified by searching `backend/` — only the orchestrator's handler,
  the `ToolResult` type, and the formatter reference it). The flow is
  therefore a mechanism for future/custom tools, not an approval gate
  on current tools.
- Consequently, `code_executor`, `app_control`, and Claude delegation
  **do not pause for confirmation**: when their triggers match, they
  act immediately. App control's protection is its allowlist (above),
  not user confirmation.
- Unit tests cover the clarification formatter and the
  pending-clarification session state
  (`tests/unit/test_approval_policy_unit.py`).

## Web search

The `web_search` tool uses `duckduckgo-search` (best-effort, no paid
API key). Queries leave the machine to DuckDuckGo; tool results are
treated as untrusted text fed to the model. Avoid searching for
sensitive personal data.

## Secrets and data handling

- `.env` is git-ignored; `.env.example` contains only placeholder
  values. The backend needs no cloud keys for core features.
- Local personal data: `backend/store/reminders.db` (SQLite),
  `memory/store/` (FAISS index + metadata), session history in memory,
  and `.aura/claude_tasks/` bookkeeping. All are covered by
  `.gitignore` patterns (`backend/store/`, `memory/store/*.index`,
  etc.) — double-check `git status` before your first commit.
- Sample content shipped for demos/tests: `memory/docs/` contains
  small synthetic documents (including two clearly fictional
  "construction company" notes with invented project codes) and a
  hardware description of the original development machine. Review
  and replace them with your own documents if you rebuild the index.
- Persona files (`backend/persona/*.json`) ship with generic sample
  values (no real names, paths, or personal profiles). Edit them to
  personalize; they are prompts/data, not secrets.

## Recommendations

1. Bind to `127.0.0.1` (`AURA_HOST=127.0.0.1`) unless you deliberately
   need LAN access, and use a firewall rule for port 8000.
2. Do not expose the API to the internet — there is no authentication.
3. Treat `code_executor` (on platforms where it runs) and Claude
   delegation as code execution with your privileges; review Claude
   task workspaces after delegated runs.
4. Keep `.env` out of version control; rotate any key you paste into
   chat/logs.
5. Before publishing, run the scans in `docs/TESTING.md` and check
   `git status` for local databases/indexes.

## Verification performed for this release

- `code_executor` invoked directly on Windows → fails closed with the
  `preexec_fn` error quoted above; missing-code input returns a clean
  error result.
- Claude runner `_base_args()` and executable resolution inspected by
  executing them (no live delegation run).
- App-registry allow/deny behavior and clarification formatting
  covered by automated unit tests (`python -m pytest tests -q`).
- Repository scans found no credentials, private keys, or personal
  absolute paths in the shipped tree.
