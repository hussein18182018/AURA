from __future__ import annotations

from typing import Optional

import psutil

from core.session import Session
from tools.base_tool import Tool, ToolResult

try:
    import pynvml

    pynvml.nvmlInit()
    _HAS_NVML = True
except Exception:  # noqa: BLE001
    _HAS_NVML = False


def _gpu_stats() -> dict:
    if not _HAS_NVML:
        return {"available": False}
    handle = pynvml.nvmlDeviceGetHandleByIndex(0)
    util = pynvml.nvmlDeviceGetUtilizationRates(handle)
    mem = pynvml.nvmlDeviceGetMemoryInfo(handle)
    name = pynvml.nvmlDeviceGetName(handle)
    if isinstance(name, bytes):
        name = name.decode()
    return {
        "available": True,
        "name": name,
        "util_pct": util.gpu,
        "vram_used_mb": round(mem.used / 1024 / 1024),
        "vram_total_mb": round(mem.total / 1024 / 1024),
    }


# ---------------------------------------------------------------------------
# Formatting — lives here (the system-monitor summarization layer), not in
# the frontend, per the fix requirement: the frontend should never have to
# reconstruct GB/percent math from raw MB values.
# ---------------------------------------------------------------------------

def _mb_to_gb(mb: float, decimals: int = 0) -> str:
    """MB -> a 'GB' string, rounded to *decimals* places. Sensible rounding
    only — never a fabricated value; caller guarantees mb is real."""
    gb = mb / 1024.0
    if decimals <= 0:
        return str(round(gb))
    return f"{gb:.{decimals}f}"


def format_metrics_summary(gpu: dict, cpu_pct: Optional[float],
                            ram_used_mb: Optional[float], ram_total_mb: Optional[float]) -> str:
    """Builds the concise, natural-language-ready summary block:

        GPU: 12% Utilization
        VRAM: 1.5GB/12GB 12.5%
        CPU: 42.2%
        RAM: 12GB/16GB 75%

    Every number here is derived directly from the raw values passed in —
    nothing is invented. Any missing/unavailable metric is reported as
    'unavailable' rather than defaulted to a fake number. Percentages use
    standard rounding (e.g. 75.7% -> 76%, not truncated to 75%).
    """
    lines: list[str] = []

    if gpu.get("available"):
        util_pct = gpu.get("util_pct")
        if util_pct is not None:
            lines.append(f"GPU: {util_pct}% Utilization")
        else:
            lines.append("GPU: utilization unavailable")

        vram_used_mb = gpu.get("vram_used_mb")
        vram_total_mb = gpu.get("vram_total_mb")
        if vram_used_mb is not None and vram_total_mb:
            vram_pct = (vram_used_mb / vram_total_mb) * 100
            lines.append(
                f"VRAM: {_mb_to_gb(vram_used_mb, 1)}GB/{_mb_to_gb(vram_total_mb, 0)}GB "
                f"{vram_pct:.1f}%"
            )
        else:
            lines.append("VRAM: unavailable")
    else:
        lines.append("GPU: unavailable")
        lines.append("VRAM: unavailable")

    if cpu_pct is not None:
        lines.append(f"CPU: {cpu_pct:.1f}%")
    else:
        lines.append("CPU: unavailable")

    if ram_used_mb is not None and ram_total_mb:
        ram_pct = (ram_used_mb / ram_total_mb) * 100
        lines.append(
            f"RAM: {_mb_to_gb(ram_used_mb, 0)}GB/{_mb_to_gb(ram_total_mb, 0)}GB "
            f"{ram_pct:.0f}%"
        )
    else:
        lines.append("RAM: unavailable")

    return "\n".join(lines)


class SystemMonitorTool(Tool):
    name = "system_monitor"
    description = "Reads GPU (pynvml), CPU/RAM (psutil), returns structured metrics."
    trigger_patterns = [
        r"\bcheck (my )?(gpu|vram|cpu|ram|system)\b",
        r"\bsystem (stats|metrics?|status)\b",
        r"\b(system )?resource usage\b",
        r"\bhow(?:'s| is) my (pc|computer|system)\b",
        r"\bhow (?:is|'s) (?:the |my )?(?:pc|computer|system|machine) doing\b",
    ]

    async def run(self, query: str, session: Session, input_data: Optional[dict] = None) -> ToolResult:
        gpu = _gpu_stats()
        vm = psutil.virtual_memory()
        cpu_pct = psutil.cpu_percent(interval=0.2)
        ram_used_mb = round(vm.used / 1024 / 1024)
        ram_total_mb = round(vm.total / 1024 / 1024)

        # Raw values are always preserved in `data` — nothing is hardcoded,
        # every downstream consumer (HUD /system/metrics, this tool's own
        # text, future callers) works off these real numbers.
        data = {
            "gpu": gpu,
            "cpu_pct": cpu_pct,
            "ram_used_mb": ram_used_mb,
            "ram_total_mb": ram_total_mb,
        }

        text = format_metrics_summary(gpu, cpu_pct, ram_used_mb, ram_total_mb)

        return ToolResult(output=text, data=data, needs_summary=False)
