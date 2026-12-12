"""
claude_agent/runner.py — programmatic Claude Code execution.

RESTORED (this pass): the copy of this file that was on disk had reverted
to the OLD generation (.bat wrapper + result.json file-polling, exposing
only `run_claude_task(spec, prompt)` / `ClaudeRunResult(ok, text, raw_json,
error)`). That is incompatible with the CURRENT claude_delegation.py,
sessions.py, and dependencies.py already in the project — all three were
written against a later generation of this file that exposes
`run_claude_headless_streaming()` and `open_interactive_session()`, and a
`ClaudeRunResult` with `session_id` / `cost_usd` / `duration_ms` /
`num_turns` fields. Concretely, claude_delegation.py's `run()` does:

    from claude_agent.runner import open_interactive_session, run_claude_headless_streaming

which raised ImportError the moment any Claude-related phrase was used
in chat (delegate/status/open-last/continue all hit this import lazily
inside `run()`), since neither name existed in the stale file. This
restores the matching generation so imports resolve and the streaming
architecture (stream-json, --resume/--continue, incremental events) that
sessions.py/dependencies.py were already built for is actually reachable.

Execution engine notes (carried over from the version this replaces):
Windows can hand this process a SelectorEventLoop for reasons outside
this file's control (uvicorn --reload watcher, other Windows-only libs),
and Windows' asyncio subprocess transport only exists for
ProactorEventLoop — `asyncio.create_subprocess_exec` raises
NotImplementedError synchronously on Selector. The native asyncio path is
tried first (cheap, correct whenever Proactor is active); on
NotImplementedError this falls back to a classic subprocess.Popen driven
from a background thread, with stdout read line-by-line and bridged to
the awaiting coroutine via loop.call_soon_threadsafe. Both paths
stream incrementally; neither blocks on a single communicate() call.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Callable, Optional

from .delegate import TaskSpec, AURA_PROJECT_ROOT
from .dependencies import ensure_backend_ready

CLAUDE_EXE_PATH = Path(os.environ["AURA_CLAUDE_EXE"]) if os.environ.get("AURA_CLAUDE_EXE") else None
RUN_TIMEOUT_S = 900

_ENV_OVERRIDES = {"PYTHONIOENCODING": "utf-8"}
if os.environ.get("AURA_ANTHROPIC_BASE_URL"):
    _ENV_OVERRIDES["ANTHROPIC_BASE_URL"] = os.environ["AURA_ANTHROPIC_BASE_URL"]
elif os.environ.get("ANTHROPIC_BASE_URL"):
    _ENV_OVERRIDES["ANTHROPIC_BASE_URL"] = os.environ["ANTHROPIC_BASE_URL"]
if os.environ.get("AURA_ANTHROPIC_API_KEY"):
    _ENV_OVERRIDES["ANTHROPIC_API_KEY"] = os.environ["AURA_ANTHROPIC_API_KEY"]
elif os.environ.get("ANTHROPIC_API_KEY"):
    _ENV_OVERRIDES["ANTHROPIC_API_KEY"] = os.environ["ANTHROPIC_API_KEY"]

DISALLOWED_TOOLS = [
    "Bash(rm -rf*)", "Bash(git push --force*)", "Bash(git reset --hard*)",
    "Bash(git clean -f*)", "Bash(del /f /s /q*)", "Bash(rmdir /s*)", "Bash(format*)",
]

# Optional: pin a model/alias only when AURA_CLAUDE_MODEL is set. Left unset
# by default so Claude Code uses its own configured default.
CLAUDE_MODEL = os.environ.get("AURA_CLAUDE_MODEL", "")


class ClaudeRunResult:
    def __init__(self, ok: bool, session_id: Optional[str] = None, text: str = "",
                 cost_usd: Optional[float] = None, duration_ms: Optional[int] = None,
                 num_turns: Optional[int] = None, error: Optional[str] = None,
                 raw_result_event: Optional[dict] = None):
        self.ok = ok
        self.session_id = session_id
        self.text = text
        self.cost_usd = cost_usd
        self.duration_ms = duration_ms
        self.num_turns = num_turns
        self.error = error
        self.raw_result_event = raw_result_event


def _resolve_claude_exe() -> tuple[Optional[Path], str]:
    diag = []
    if CLAUDE_EXE_PATH is not None:
        diag.append(f"AURA_CLAUDE_EXE: {CLAUDE_EXE_PATH} exists={CLAUDE_EXE_PATH.exists()}")
        if CLAUDE_EXE_PATH.exists():
            return CLAUDE_EXE_PATH, "\n".join(diag)
    for name in ("claude", "claude.exe", "claude.cmd"):
        found = shutil.which(name)
        diag.append(f"shutil.which({name!r}) -> {found!r}")
        if found:
            return Path(found), "\n".join(diag)
    diag.append("Set AURA_CLAUDE_EXE to the Claude Code executable path, or put 'claude' on PATH.")
    return None, "\n".join(diag)


def _base_args(*, prompt: Optional[str], resume: Optional[str] = None,
                continue_last: bool = False, interactive: bool = False) -> list[str]:
    args: list[str] = []
    if not interactive:
        args += ["-p"]
    if prompt is not None:
        args.append(prompt)
    if resume:
        args += ["--resume", resume]
    elif continue_last:
        args += ["--continue"]
    if not interactive:
        args += [
            "--output-format", "stream-json",
            "--verbose",
            "--include-partial-messages",
            "--permission-mode", "acceptEdits",
            "--disallowedTools", *DISALLOWED_TOOLS,
            "--add-dir", str(AURA_PROJECT_ROOT),
        ]
        if CLAUDE_MODEL:
            args += ["--model", CLAUDE_MODEL]
    return args


# ---------------------------------------------------------------------------
# Streaming subprocess engine — works under either event loop policy
# ---------------------------------------------------------------------------

async def _run_streaming_subprocess(
    args: list[str], cwd: Path, env: dict, timeout_s: int, on_line: Callable[[str], None],
) -> tuple[int, str, Optional[str]]:
    """Returns (returncode, stderr_text, launch_error). launch_error is
    set only if the process never started at all (executable missing,
    permissions, etc.) — a real Claude failure still returns a
    returncode and lets the caller inspect stdout/stderr normally."""
    try:
        return await _run_streaming_asyncio(args, cwd, env, timeout_s, on_line)
    except NotImplementedError:
        print("[Claude Agent] asyncio.create_subprocess_exec unavailable on the "
              "current event loop (SelectorEventLoop, no subprocess transport on "
              "Windows) — falling back to threaded subprocess.Popen with streaming", flush=True)
        return await _run_streaming_threaded(args, cwd, env, timeout_s, on_line)


async def _run_streaming_asyncio(
    args: list[str], cwd: Path, env: dict, timeout_s: int, on_line: Callable[[str], None],
) -> tuple[int, str, Optional[str]]:
    proc = await asyncio.create_subprocess_exec(
        *args, cwd=str(cwd), env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )  # NotImplementedError raised HERE, synchronously, on SelectorEventLoop — caller catches it

    stderr_chunks: list[bytes] = []

    async def _drain_stderr():
        while True:
            line = await proc.stderr.readline()
            if not line:
                break
            stderr_chunks.append(line)

    stderr_task = asyncio.create_task(_drain_stderr())
    try:
        async with asyncio.timeout(timeout_s):
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                on_line(line.decode("utf-8", errors="replace"))
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return -1, b"".join(stderr_chunks).decode("utf-8", errors="replace"), f"timed out after {timeout_s}s"
    finally:
        await proc.wait()
        stderr_task.cancel()
        try:
            await stderr_task
        except asyncio.CancelledError:
            pass

    return proc.returncode, b"".join(stderr_chunks).decode("utf-8", errors="replace"), None


async def _run_streaming_threaded(
    args: list[str], cwd: Path, env: dict, timeout_s: int, on_line: Callable[[str], None],
) -> tuple[int, str, Optional[str]]:
    """Fallback for a SelectorEventLoop process. A background thread owns
    a plain, blocking subprocess.Popen and reads its stdout line-by-line
    with an ordinary iterator (no asyncio in this thread at all) — each
    line is handed to the event loop via loop.call_soon_threadsafe so the
    awaiting coroutine still sees it incrementally, in order, as it's
    produced. This is NOT a communicate()-and-wait design; it streams."""
    loop = asyncio.get_event_loop()
    q: asyncio.Queue = asyncio.Queue()
    stderr_chunks: list[str] = []
    box: dict = {}

    def _worker():
        try:
            proc = subprocess.Popen(
                args, cwd=str(cwd), env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
            )
        except Exception as e:  # noqa: BLE001
            loop.call_soon_threadsafe(q.put_nowait, ("error", str(e)))
            loop.call_soon_threadsafe(q.put_nowait, ("eof", None))
            return

        box["pid"] = proc.pid

        def _read_stderr():
            for line in proc.stderr:
                stderr_chunks.append(line)
            proc.stderr.close()

        stderr_thread = threading.Thread(target=_read_stderr, daemon=True)
        stderr_thread.start()

        for line in proc.stdout:
            loop.call_soon_threadsafe(q.put_nowait, ("line", line))
        proc.stdout.close()

        proc.wait()
        stderr_thread.join(timeout=5)
        box["returncode"] = proc.returncode
        loop.call_soon_threadsafe(q.put_nowait, ("eof", None))

    threading.Thread(target=_worker, daemon=True).start()

    launch_error: Optional[str] = None
    try:
        async with asyncio.timeout(timeout_s):
            while True:
                kind, payload = await q.get()
                if kind == "error":
                    launch_error = payload
                    continue
                if kind == "eof":
                    break
                on_line(payload)
    except asyncio.TimeoutError:
        pid = box.get("pid")
        if pid:
            try:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
                else:
                    os.kill(pid, 9)
            except Exception:
                pass
        return -1, "".join(stderr_chunks), f"timed out after {timeout_s}s"

    if launch_error:
        return -1, "".join(stderr_chunks), launch_error

    return box.get("returncode", -1), "".join(stderr_chunks), None


# ---------------------------------------------------------------------------
# Public API — these two names are what claude_delegation.py imports
# ---------------------------------------------------------------------------

async def run_claude_headless_streaming(
    workspace: Path,
    prompt: Optional[str] = None,
    *,
    resume: Optional[str] = None,
    continue_last: bool = False,
    on_event: Optional[Callable[[dict], None]] = None,
) -> ClaudeRunResult:
    resolved_exe, diag = _resolve_claude_exe()
    if resolved_exe is None:
        return ClaudeRunResult(ok=False, error=f"claude executable not found.\n{diag}")

    dep_error = await ensure_backend_ready()
    if dep_error:
        return ClaudeRunResult(ok=False, error=f"backend not ready: {dep_error}")

    args = [str(resolved_exe)] + _base_args(prompt=prompt, resume=resume, continue_last=continue_last)
    env = {**os.environ, **_ENV_OVERRIDES}

    print(f"[Claude Agent] launching headless: {args[0]} -p ... "
          f"(resume={resume!r} continue={continue_last}) cwd={workspace}", flush=True)

    final: Optional[dict] = None

    def on_line(raw: str):
        nonlocal final
        text = raw.strip()
        if not text:
            return
        try:
            event = json.loads(text)
        except (json.JSONDecodeError, ValueError):
            return
        if event.get("type") == "result":
            final = event
        if on_event is not None:
            try:
                on_event(event)
            except Exception as cb_err:  # noqa: BLE001
                print(f"[Claude Agent] on_event callback failed (non-fatal): {cb_err!r}", flush=True)

    try:
        returncode, stderr_text, launch_error = await _run_streaming_subprocess(
            args, workspace, env, RUN_TIMEOUT_S, on_line,
        )
    except Exception as e:  # noqa: BLE001
        return ClaudeRunResult(ok=False, error=f"failed to launch claude: {e!r}")

    if launch_error:
        return ClaudeRunResult(ok=False, error=f"claude process failed: {launch_error}")

    if final is None:
        return ClaudeRunResult(
            ok=False,
            error=f"claude exited (code={returncode}) without a 'result' event on stdout. "
                  f"stderr: {stderr_text[:1500] or '(empty)'}",
        )

    is_error = bool(final.get("is_error"))
    return ClaudeRunResult(
        ok=not is_error,
        session_id=final.get("session_id"),
        text=final.get("result", "") if isinstance(final.get("result"), str) else "",
        cost_usd=final.get("total_cost_usd"),
        duration_ms=final.get("duration_ms"),
        num_turns=final.get("num_turns"),
        error=(final.get("result") if is_error and isinstance(final.get("result"), str) else
               (stderr_text[:1500] if is_error else None)),
        raw_result_event=final,
    )


def open_interactive_session(session_id: str, workspace: Path) -> tuple[bool, str]:
    resolved_exe, diag = _resolve_claude_exe()
    if resolved_exe is None:
        return False, f"claude executable not found.\n{diag}"

    args = [str(resolved_exe)] + _base_args(prompt=None, resume=session_id, interactive=True)
    env = {**os.environ, **_ENV_OVERRIDES}
    try:
        creationflags = subprocess.CREATE_NEW_CONSOLE if os.name == "nt" else 0
        proc = subprocess.Popen(args, cwd=str(workspace), env=env, creationflags=creationflags)
        print(f"[Claude Agent] opened interactive session {session_id} (pid={proc.pid}) in {workspace}", flush=True)
        return True, str(proc.pid)
    except Exception as e:  # noqa: BLE001
        return False, f"failed to launch interactive claude: {e!r}"