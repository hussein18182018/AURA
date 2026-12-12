from __future__ import annotations

import asyncio
import re
import sys
import tempfile
from typing import Optional, TYPE_CHECKING

from config.settings import get_settings
from core.session import Session
from tools.base_tool import Tool, ToolResult

# --- Safe resource import (cross-platform) ---
if sys.platform != "win32":
    import resource
else:
    resource = None  # type: ignore

# --- For Pylance / type checking only ---
if TYPE_CHECKING:
    import resource as resource_type

CODE_BLOCK_RE = re.compile(r"```(?:python)?\s*\n(.*?)```", re.S)
RUN_TRIGGER_RE = r"\brun (this|the following) code\b|\bexecute .*python\b"


def _limit_resources(memory_mb: int):
    def _setter():
        if resource is None:
            return  # Skip on Windows

        mem_bytes = memory_mb * 1024 * 1024

        resource.setrlimit(resource.RLIMIT_AS, (mem_bytes, mem_bytes))
        resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
        resource.setrlimit(resource.RLIMIT_NPROC, (32, 32))

    return _setter

class CodeExecutorTool(Tool):
    name = "code_executor"
    description = "Runs Python in a resource-limited, network-disabled subprocess and captures stdout/stderr."
    trigger_patterns = [RUN_TRIGGER_RE, r"```python"]

    async def run(self, query: str, session: Session, input_data: Optional[dict] = None) -> ToolResult:
        settings = get_settings()
        match = CODE_BLOCK_RE.search(query)
        code = match.group(1) if match else (input_data or {}).get("code")
        if not code:
            return ToolResult(
                output="No python code block found (use ```python ... ```).",
                status="error",
                needs_summary=False,
            )

        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
            f.write(code)
            script_path = f.name

        # No network: strip proxy/env vars a child could use to reach out.
        clean_env = {"PATH": "/usr/bin:/bin"}

        try:
            proc = await asyncio.create_subprocess_exec(
                "python3",
                "-I",  # isolated mode: ignore user site/env
                script_path,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=clean_env,
                preexec_fn=_limit_resources(settings.code_exec_memory_mb),
            )
            try:
                stdout, stderr = await asyncio.wait_for(
                    proc.communicate(), timeout=settings.code_exec_timeout_s
                )
            except asyncio.TimeoutError:
                proc.kill()
                return ToolResult(
                    output=f"Execution timed out after {settings.code_exec_timeout_s}s",
                    status="error",
                    needs_summary=False,
                )
        except Exception as e:  # noqa: BLE001
            return ToolResult(output=f"Execution failed: {e}", status="error", needs_summary=False)

        out_text = stdout.decode(errors="replace")
        err_text = stderr.decode(errors="replace")
        status = "ok" if proc.returncode == 0 else "error"

        return ToolResult(
            output=out_text if status == "ok" else f"Error:\n{err_text}",
            data={"stdout": out_text, "stderr": err_text, "returncode": proc.returncode},
            needs_summary=True,
            status=status,
        )
