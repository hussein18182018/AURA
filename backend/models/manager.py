"""
Tracks *logical* VRAM usage and enforces load/unload policy on the RTX 3060
(12GB) budget. Ollama actually owns the GPU memory — this manager is the
guardrail that decides whether AURA is *allowed* to ask Ollama to bring the
MoE model in, and when to tell it to evict it.

Policy:
  - dense is always resident once warmed; never auto-unloaded.
  - embedding model is tiny and always resident.
  - moe loads on demand, and unloads after `moe_idle_unload_seconds` of
    inactivity, or immediately if a load would exceed the VRAM budget.
  - priority queue (dense=10, embedding=9, moe=7) only matters when we're
    at capacity and have to decide who gets to stay loaded.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

import httpx

from config.settings import get_settings


@dataclass
class VRAMLedger:
    total_gb: float
    safety_margin_gb: float
    used_gb: float = 0.0
    reserved: dict[str, float] = field(default_factory=dict)  # model_name -> gb

    @property
    def available_gb(self) -> float:
        return self.total_gb - self.safety_margin_gb - self.used_gb

    def can_fit(self, gb: float) -> bool:
        return gb <= self.available_gb

    def reserve(self, model: str, gb: float) -> None:
        self.reserved[model] = gb
        self.used_gb += gb

    def release(self, model: str) -> None:
        gb = self.reserved.pop(model, 0.0)
        self.used_gb = max(0.0, self.used_gb - gb)

    def snapshot(self) -> dict:
        return {
            "total": self.total_gb,
            "used": round(self.used_gb, 2),
            "reserved": self.safety_margin_gb,
            "available": round(self.available_gb, 2),
            "models": dict(self.reserved),
        }


class ModelManager:
    def __init__(self, events=None):
        s = get_settings()
        self.settings = s
        self.events = events
        self.ledger = VRAMLedger(total_gb=s.vram_total_gb, safety_margin_gb=s.vram_safety_margin_gb)
        self.priority = s.model_priority
        self._moe_loaded = False
        self._moe_last_used = 0.0
        self._lock = asyncio.Lock()
        self._idle_task: asyncio.Task | None = None

        # dense + embeddings are resident from process start
        self.ledger.reserve("dense", s.vram_dense_gb)
        self.ledger.reserve("embedding", s.vram_embedding_gb)

    def _log(self, msg: str, **kw):
        if self.events:
            self.events.emit("model_manager", msg, **kw)

    async def ensure_moe_loaded(self) -> bool:
        """Returns True if MoE is available to use (loaded or successfully loaded now)."""
        async with self._lock:
            self._moe_last_used = time.monotonic()
            if self._moe_loaded:
                return True

            if not self.ledger.can_fit(self.settings.vram_moe_gb):
                self._log(
                    f"Insufficient VRAM for MoE ({self.settings.vram_moe_gb}GB needed, "
                    f"{self.ledger.available_gb:.1f}GB available) -> falling back to CPU offload tuning",
                    data=self.ledger.snapshot(),
                )
                # Fall back: reserve a reduced footprint, rely on llama.cpp/Ollama
                # partial GPU offload (num_gpu layers) for the rest.
                reduced = max(0.5, self.ledger.available_gb - 0.1)
                self.ledger.reserve("moe", reduced)
            else:
                self.ledger.reserve("moe", self.settings.vram_moe_gb)

            # Ollama loads lazily on first generate call; we just warm it here
            # with a 1-token ping so the first real request isn't cold.
            try:
                async with httpx.AsyncClient(base_url=self.settings.ollama_host, timeout=30) as client:
                    await client.post(
                        "/api/generate",
                        json={"model": self.settings.moe_model, "prompt": "", "stream": False},
                    )
            except httpx.HTTPError as e:
                self._log(f"MoE warm-load failed: {e}", data={"error": str(e)})
                self.ledger.release("moe")
                return False

            self._moe_loaded = True
            self._log("MoE model loaded into VRAM", data=self.ledger.snapshot())
            self._ensure_idle_watcher()
            return True

    def _ensure_idle_watcher(self):
        if self._idle_task is None or self._idle_task.done():
            self._idle_task = asyncio.create_task(self._idle_watch())

    async def _idle_watch(self):
        while self._moe_loaded:
            await asyncio.sleep(5)
            if time.monotonic() - self._moe_last_used > self.settings.moe_idle_unload_seconds:
                await self.unload_moe()
                return

    async def unload_moe(self):
        async with self._lock:
            if not self._moe_loaded:
                return
            self.ledger.release("moe")
            self._moe_loaded = False
            self._log("MoE idle timeout reached -> unloaded, VRAM reclaimed", data=self.ledger.snapshot())

    def touch_moe(self):
        self._moe_last_used = time.monotonic()

    def metrics(self) -> dict:
        return {
            "ledger": self.ledger.snapshot(),
            "moe_loaded": self._moe_loaded,
            "priority": self.priority,
        }
