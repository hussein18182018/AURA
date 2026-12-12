from __future__ import annotations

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


class LocalSearchTool(Tool):
    name = "local_search"
    description = "Thin wrapper over Memory.retriever, used for explicit doc search or to index chained file output."
    trigger_patterns = [r"\bsearch (my|the) (docs|notes|documents|files)\b"]

    async def run(self, query: str, session: Session, input_data: Optional[dict] = None) -> ToolResult:
        rag = _get_rag()

        # Chained from file_reader: index the newly parsed text first.
        if input_data and input_data.get("combined_text"):
            source = (input_data.get("files") or [{}])[0].get("path", "uploaded_document")
            n_chunks = rag.index_document(input_data["combined_text"], source=source)
            indexed_note = f"Indexed {n_chunks} chunks from {source}. "
        else:
            indexed_note = ""

        results = rag.retrieve(query)
        used = [r for r in results if r.used]
        text = indexed_note + (
            f"Found {len(used)} relevant chunk(s)." if used else "No sufficiently relevant chunks found."
        )
        return ToolResult(
            output=text,
            data={"results": [r.to_dict() for r in results]},
            needs_summary=True,
        )
