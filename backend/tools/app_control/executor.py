"""
tools/app_control/executor.py — the only module that actually touches the
OS on behalf of app_control. Every function here takes an already-
VALIDATED app config dict (see registry.py) and a canonical action string
— never a raw phrase from the model, never a model-generated shell
command. This is deliberately the narrowest possible surface: launch a
known executable/command/URL, or terminate/focus a known process by name.

Windows-first, matching AURA's deployment target (see the
repo-relative path convention used elsewhere, e.g. claude_agent/delegate.py).
`focus`/`close` degrade honestly — reported as a real error, never a
silent no-op — when psutil/pywin32 aren't available, same discipline as
system_monitor.py's pynvml-missing handling.
"""
from __future__ import annotations

import asyncio
import subprocess
import webbrowser
from pathlib import Path
from typing import Optional

try:
    import psutil
except Exception:
    psutil = None

try:
    import win32gui
    import win32con
    import win32process
    _HAS_WIN32 = True
except Exception:
    _HAS_WIN32 = False


def _ok(message: str, **extra) -> dict:
    return {"success": True, "message": message, **extra}


def _fail(message: str, error: str, **extra) -> dict:
    return {"success": False, "message": message, "error": error, **extra}


async def _run_in_executor(fn):
    return await asyncio.get_event_loop().run_in_executor(None, fn)


async def _launch_executable(path: str) -> dict:
    exe = Path(path)
    if not exe.exists():
        return _fail(f"Executable not found: {path}", "executable_not_found")
    try:
        await _run_in_executor(lambda: subprocess.Popen([str(exe)], close_fds=True))
        return _ok(f"Opened {exe.name}.")
    except Exception as e:  # noqa: BLE001
        return _fail(f"Failed to launch {exe.name}: {e}", "launch_failed")


async def _launch_command(command: str) -> dict:
    try:
        await _run_in_executor(lambda: subprocess.Popen(command, shell=True, close_fds=True))
        return _ok(f"Opened {command}.")
    except Exception as e:  # noqa: BLE001
        return _fail(f"Failed to run '{command}': {e}", "launch_failed")


async def _open_url(url: str) -> dict:
    try:
        opened = await _run_in_executor(lambda: webbrowser.open(url))
        if opened:
            return _ok(f"Opened {url}.", opened=True)
        return _fail(f"Couldn't open a browser for {url}.", "no_browser", opened=False)
    except Exception as e:  # noqa: BLE001
        return _fail(f"Failed to open {url}: {e}", "open_url_failed")


def _process_name_for(app: dict) -> Optional[str]:
    exe = app.get("executable")
    return Path(exe).name if exe else None


async def _close(app: dict) -> dict:
    if psutil is None:
        return _fail("psutil isn't available — can't close apps on this machine.", "psutil_missing")
    name = _process_name_for(app)
    if not name:
        return _fail(f"{app.get('name', 'This app')} has no known process name to close.", "no_process_name")

    def _terminate_all() -> int:
        closed = 0
        for proc in psutil.process_iter(["name"]):
            try:
                if (proc.info.get("name") or "").lower() == name.lower():
                    proc.terminate()
                    closed += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return closed

    closed = await _run_in_executor(_terminate_all)
    if closed:
        return _ok(f"Closed {closed} {app.get('name', name)} process(es).", closed=closed)
    return _fail(f"{app.get('name', name)} doesn't appear to be running.", "not_running")


async def _focus(app: dict) -> dict:
    if not _HAS_WIN32:
        return _fail(
            "Window focusing needs pywin32 (pip install pywin32), which isn't installed.",
            "pywin32_missing",
        )
    name = _process_name_for(app)
    if not name:
        return _fail(f"{app.get('name', 'This app')} has no known process name to focus.", "no_process_name")

    def _find_and_focus() -> bool:
        target_pids = set()
        if psutil is not None:
            for proc in psutil.process_iter(["name", "pid"]):
                try:
                    if (proc.info.get("name") or "").lower() == name.lower():
                        target_pids.add(proc.info["pid"])
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue

        found = {"hwnd": None}

        def _enum_handler(hwnd, _):
            if not win32gui.IsWindowVisible(hwnd):
                return
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid in target_pids:
                found["hwnd"] = hwnd

        win32gui.EnumWindows(_enum_handler, None)
        if found["hwnd"] is None:
            return False
        win32gui.ShowWindow(found["hwnd"], win32con.SW_RESTORE)
        win32gui.SetForegroundWindow(found["hwnd"])
        return True

    ok = await _run_in_executor(_find_and_focus)
    if ok:
        return _ok(f"Switched to {app.get('name', name)}.")
    return _fail(f"{app.get('name', name)} doesn't have a visible window to focus.", "window_not_found")


async def perform(app: dict, action: str, target: Optional[str] = None) -> dict:
    """The single entry point AppControlTool calls. `app` and `action`
    must already have passed AppRegistry.check_action_allowed()."""
    if action == "open":
        if app.get("executable"):
            return await _launch_executable(app["executable"])
        if app.get("command"):
            return await _launch_command(app["command"])
        if app.get("url"):
            return await _open_url(app["url"])
        return _fail(f"{app.get('name', 'This app')} has no launch method configured.", "no_launch_method")

    if action == "open_url":
        url = target or app.get("url")
        if not url:
            return _fail("No URL given to open.", "no_url")
        return await _open_url(url)

    if action == "close":
        return await _close(app)

    if action == "focus":
        return await _focus(app)

    return _fail(f"Action '{action}' isn't implemented yet.", "not_implemented")
