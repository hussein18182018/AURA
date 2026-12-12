"""
Thin async wrapper around Ollama's /api/chat streaming endpoint for the
resident "fast" dense model. No fake delays: every yielded token is a real
token from Ollama's stream.
"""
from __future__ import annotations

import json
from typing import AsyncIterator, Optional, Union

import httpx

from config.settings import get_settings
from core.session import Session


SYSTEM_PROMPT = (
    "You are AURA's fast conversational layer. Answer directly and concisely. "
    "If given [MEMORY CONTEXT], use it only when relevant and cite the source."
)


class DenseModel:
    name = "dense"

    def __init__(self):
        self.settings = get_settings()

    def _build_messages(self, query: str, session: Session, context: Optional[str], system_prompt: Optional[str] = None) -> list[dict]:
        sys = system_prompt or SYSTEM_PROMPT
        messages = [{"role": "system", "content": sys}]
        for turn in session.recent_context(max_turns=6):
            messages.append({"role": turn.role, "content": turn.text})
        user_content = f"{context}\n\n{query}" if context else query
        messages.append({"role": "user", "content": user_content})
        return messages

    async def stream(self, query: str, session: Session, context: Optional[str] = None, system_prompt: Optional[str] = None, max_tokens: Optional[int] = None) -> AsyncIterator[str]:
        messages = self._build_messages(query, session, context, system_prompt)
        options: dict = {
            "num_ctx": self.settings.dense_ctx_tokens,
            # Explicit sampling params — previously unset entirely, which
            # left generation governed by the Ollama model tag's own
            # Modelfile default rather than AURA's own config. See
            # config/settings.py for the reasoning.
            "temperature": self.settings.dense_temperature,
            "top_p": self.settings.dense_top_p,
        }
        if max_tokens is not None:
            options["num_predict"] = max_tokens
        payload = {
            "model": self.settings.dense_model,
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

    async def refine(self, draft: str, original_query: str, session: Session, system_prompt: Optional[str] = None) -> AsyncIterator[str]:
        """Used in hybrid mode: dense polishes a MoE draft for tone/brevity."""
        prompt = (
            f"Original question: {original_query}\n\n"
            f"Draft reasoning-model answer:\n{draft}\n\n"
            "Rewrite this as a clear, well-formatted final answer for the user. "
            "Keep all correct substance, drop internal reasoning scaffolding."
        )
        async for tok in self.stream(prompt, session, context=None, system_prompt=system_prompt):
            yield tok
