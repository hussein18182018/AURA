"""
tools/implementations/memory_tools.py

Memory search and write tools backing the Secretary skill's
memory_search / memory_write allowed_tools.
"""

from __future__ import annotations

import re
from typing import Optional

from core.session import Session
from memory.rag import RAG
from tools.base_tool import Tool, ToolResult

_rag_singleton: Optional[RAG] = None


def _get_rag() -> RAG:
    global _rag_singleton
    if _rag_singleton is None:
        _rag_singleton = RAG()
    return _rag_singleton


class MemorySearchTool(Tool):
    name = "memory_search"
    description = (
        "Semantic search over all indexed documents, notes, and memories. "
        "Use for 'what did I say about X', 'search my notes', or general "
        "recall of previously stored information."
    )
    trigger_patterns = [
        r"\bsearch my (docs|notes|documents|files|memories?|memory)\b",
        r"\bwhat did i (say|tell you) about\b",
        r"\b(i remember|we discussed|previously|earlier)\b",
    ]

    async def run(
        self, query: str, session: Session, input_data: Optional[dict] = None
    ) -> ToolResult:
        rag = _get_rag()
        results = rag.retrieve(query)
        used = [r for r in results if r.used]
        text = (
            f"Found {len(used)} relevant chunk(s)" if used
            else "No sufficiently relevant chunks found."
        )
        return ToolResult(
            output=text,
            data={"results": [r.to_dict() for r in results]},
            needs_summary=True,
        )


class MemoryWriteTool(Tool):
    name = "memory_write"
    description = (
        "Indexes text or a document into the RAG vector store for future "
        "retrieval. Useful when the user says 'remember this' or 'save this'."
    )
    trigger_patterns = [
        r"\b(remember this|save this|store this|index this|add to memory)\b",
    ]

    async def run(
        self, query: str, session: Session, input_data: Optional[dict] = None
    ) -> ToolResult:
        rag = _get_rag()

        if input_data and (text := input_data.get("combined_text")):
            source = (input_data.get("files") or [{}])[0].get("path", "uploaded_document")
        elif input_data and (text := input_data.get("text")):
            source = input_data.get("source", "memory_write")
        else:
            # Extract text from the query — look for quoted text or use the query itself
            m = re.search(r"(?:remember|save|store|index|add to memory)\s+(?:this:?\s*)+(.+?)(?:\n\n|$)", query, re.S | re.I)
            if m:
                text = m.group(1).strip()
            else:
                text = query.strip()
            source = "user_memory"

        if not text or not text.strip():
            return ToolResult(
                output="No text to write to memory.",
                status="error",
                needs_summary=False,
            )

        n_chunks = rag.index_document(text, source=source)
        context = rag.build_context_block(rag.retrieve(query), max_chunks=n_chunks)

        return ToolResult(
            output=f"Indexed {n_chunks} chunk(s) from '{source}' into memory.",
            data={"source": source, "chunks": n_chunks, "context": context},
            needs_summary=False,
        )
