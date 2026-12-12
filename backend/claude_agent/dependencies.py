"""
claude_agent/dependencies.py — optional backend readiness check for Claude
Code delegation.

By default this is deliberately a no-op: the Claude Code CLI manages its
own authentication and backend connection, so AURA should not assume a
local LiteLLM proxy (or any particular deployment) exists.

Optional local-proxy mode: set AURA_ANTHROPIC_BASE_URL (for example to a
LiteLLM proxy you run yourself) and, if AURA should start that proxy,
AURA_LITELLM_CONFIG to its config file. Set AURA_CLAUDE_START_OLLAMA=true
only if you also want AURA to start a local Ollama server when it is not
already running.
"""
from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from .delegate import AURA_PROJECT_ROOT

LITELLM_CONFIG_PATH = Path(os.environ["AURA_LITELLM_CONFIG"]) if os.environ.get("AURA_LITELLM_CONFIG") else None
LITELLM_READY_TIMEOUT_S = 20.0
LITELLM_POLL_INTERVAL_S = 0.5
LITELLM_ENV_OVERRIDES = {"PYTHONIOENCODING": "utf-8"}
LITELLM_LOG_PATH = AURA_PROJECT_ROOT / ".aura" / "claude" / "litellm.log"


def _proxy_target() -> Optional[tuple[str, int]]:
    base_url = os.environ.get("AURA_ANTHROPIC_BASE_URL") or os.environ.get("ANTHROPIC_BASE_URL") or ""
    if not base_url:
        return None
    parsed = urlparse(base_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return host, port


def _ollama_running() -> bool:
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq ollama.exe"],
            capture_output=True, text=True, timeout=5,
        )
        return "ollama.exe" in out.stdout.lower()
    except Exception:
        return False


def _start_ollama() -> None:
    try:
        creationflags = 0
        if os.name == "nt":
            creationflags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        subprocess.Popen(
            ["ollama", "serve"],
            creationflags=creationflags,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except Exception as e:  # noqa: BLE001
        print(f"[Claude Agent] failed to start ollama serve: {e}", flush=True)


async def _port_open(host: str, port: int) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=1.0)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        return True
    except Exception:
        return False


def _start_litellm(host: str, port: int) -> None:
    if LITELLM_CONFIG_PATH is None:
        return
    try:
        LITELLM_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        log_file = open(LITELLM_LOG_PATH, "a", encoding="utf-8")
        subprocess.Popen(
            ["litellm", "--config", str(LITELLM_CONFIG_PATH), "--host", host, "--port", str(port)],
            env={**os.environ, **LITELLM_ENV_OVERRIDES},
            stdout=log_file, stderr=subprocess.STDOUT,
        )
        print(f"[Claude Agent] litellm starting — logging to {LITELLM_LOG_PATH}", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"[Claude Agent] failed to start litellm: {e}", flush=True)


async def ensure_backend_ready() -> Optional[str]:
    """Return None when delegation may proceed, or an error string.

    With no proxy configured this returns None immediately. With a proxy
    URL configured it verifies reachability and only starts LiteLLM when
    AURA_LITELLM_CONFIG points at a config file to start from."""
    if os.environ.get("AURA_CLAUDE_SKIP_BACKEND_CHECK", "").lower() in {"1", "true", "yes"}:
        return None

    if os.environ.get("AURA_CLAUDE_START_OLLAMA", "").lower() in {"1", "true", "yes"} and not _ollama_running():
        _start_ollama()

    target = _proxy_target()
    if target is None:
        return None

    host, port = target
    if await _port_open(host, port):
        return None

    if LITELLM_CONFIG_PATH is None:
        return f"Configured Claude backend at {host}:{port} is not reachable"

    _start_litellm(host, port)
    elapsed = 0.0
    while elapsed < LITELLM_READY_TIMEOUT_S:
        await asyncio.sleep(LITELLM_POLL_INTERVAL_S)
        elapsed += LITELLM_POLL_INTERVAL_S
        if await _port_open(host, port):
            return None

    return f"LiteLLM proxy did not become reachable on {host}:{port} within {LITELLM_READY_TIMEOUT_S}s"
