"""
Recursive splitter: tries to break on paragraph, then sentence, then word
boundaries, targeting ~chunk_size_tokens with chunk_overlap_tokens overlap.
Uses a cheap whitespace-token approximation (~4 chars/token) rather than a
full tokenizer, which is plenty accurate for chunk sizing.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from config.settings import get_settings

CHARS_PER_TOKEN = 4


@dataclass
class Chunk:
    text: str
    chunk_id: int
    source: str


def _split_on(pattern: str, text: str) -> list[str]:
    parts = re.split(pattern, text)
    return [p for p in parts if p and p.strip()]


def chunk_text(text: str, source: str) -> list[Chunk]:
    s = get_settings()
    size_chars = s.chunk_size_tokens * CHARS_PER_TOKEN
    overlap_chars = s.chunk_overlap_tokens * CHARS_PER_TOKEN

    paragraphs = _split_on(r"\n\s*\n", text) or [text]

    chunks: list[str] = []
    buf = ""
    for para in paragraphs:
        if len(buf) + len(para) <= size_chars:
            buf = f"{buf}\n\n{para}" if buf else para
            continue
        if buf:
            chunks.append(buf)
        if len(para) <= size_chars:
            buf = para
        else:
            # paragraph itself too large -> split on sentences
            sentences = _split_on(r"(?<=[.!?])\s+", para)
            sbuf = ""
            for sent in sentences:
                if len(sbuf) + len(sent) <= size_chars:
                    sbuf = f"{sbuf} {sent}".strip()
                else:
                    if sbuf:
                        chunks.append(sbuf)
                    sbuf = sent
            buf = sbuf
    if buf:
        chunks.append(buf)

    # apply overlap by prepending the tail of the previous chunk
    overlapped: list[str] = []
    for i, c in enumerate(chunks):
        if i == 0 or overlap_chars <= 0:
            overlapped.append(c)
        else:
            tail = chunks[i - 1][-overlap_chars:]
            overlapped.append(f"{tail}\n{c}")

    return [Chunk(text=c, chunk_id=i, source=source) for i, c in enumerate(overlapped)]
