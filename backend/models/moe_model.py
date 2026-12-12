"""
Thin async wrapper around Ollama's /api/chat streaming endpoint for the
on-demand MoE reasoning model.
"""
from __future__ import annotations

import json
from typing import AsyncIterator, Optional

import httpx

from config.settings import get_settings
from core.session import Session


SYSTEM_PROMPT = (
    "You are AURA's reasoning layer. Break multi-step problems down, use "
    "[MEMORY CONTEXT] and tool results when provided, and think before "
    "concluding. Be thorough but avoid padding."
)


class MoEModel:
    name = "moe"

    def __init__(self):
        self.settings = get_settings()

    def _build_messages(self, query: str, session: Session, context: Optional[str], system_prompt: Optional[str] = None) -> list[dict]:
        sys = system_prompt or SYSTEM_PROMPT
        messages = [{"role": "system", "content": sys}]
        for turn in session.recent_context(max_turns=8):
            messages.append({"role": turn.role, "content": turn.text})
        user_content = f"{context}\n\n{query}" if context else query
        messages.append({"role": "user", "content": user_content})
        return messages

    async def stream(self, query: str, session: Session, context: Optional[str] = None, system_prompt: Optional[str] = None, max_tokens: Optional[int] = None) -> AsyncIterator[str]:
        messages = self._build_messages(query, session, context, system_prompt)
        options: dict = {
            "num_ctx": self.settings.moe_ctx_tokens,
            "temperature": self.settings.moe_temperature,
            "top_p": self.settings.moe_top_p,
        }
        if max_tokens is not None:
            options["num_predict"] = max_tokens
        payload = {
            "model": self.settings.moe_model,
            "messages": messages,
            "stream": True,
            "options": options,
        }
        async with httpx.AsyncClient(base_url=self.settings.ollama_host, timeout=None) as client:
            async with client.stream("POST", "/api/chat", json=payload) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    chunk = json.loads(line)
                    token = chunk.get("message", {}).get("content", "")
                    if token:
                        yield token
                    if chunk.get("done"):
                        break

    async def generate(self, query: str, session: Session, context: Optional[str] = None, system_prompt: Optional[str] = None, max_tokens: Optional[int] = None) -> str:
        out = []
        async for tok in self.stream(query, session, context, system_prompt, max_tokens):
            out.append(tok)
        return "".join(out)
