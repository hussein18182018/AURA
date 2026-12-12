"""
RAG upgrade per spec: retrieval returns doc/score/used/reason, and results
are injected into prompts as a bounded [MEMORY CONTEXT] block, never
raw-concatenated into the user turn.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Optional

from config.settings import get_settings
from memory.chunking import chunk_text
from memory.vector_store import Meta, VectorStore, _HAS_FAISS
from models.embeddings import get_embedder

MEMORY_TRIGGER_RE = re.compile(
    r"remember this|remember it|save this|save it|store this|store it|"
    r"(?:add|put)\s+.+?\s+(?:file\s+)?(?:to|into)\s+(?:my\s+|your\s+|the\s+|our\s+)?memory|"
    r"index\s+(?:this|it)(?:\s+file)?|ingest\s+(?:this|it)|"
    r"\bremember\b|\bearlier\b|\bmy docs?\b|\bmy notes?\b|\bwe discussed\b|\bpreviously\b",
    re.I,
)


class RetrievedChunk:
    def __init__(self, source: str, text: str, score: float, used: bool, reason: str):
        self.source = source
        self.text = text
        self.score = score
        self.used = used
        self.reason = reason

    def to_dict(self) -> dict:
        return {
            "doc": self.source,
            "score": round(self.score, 3),
            "used": self.used,
            "reason": self.reason,
            "snippet": self.text[:180],
        }


class RAG:
    def __init__(self):
        self.settings = get_settings()
        self.embedder = get_embedder()
        self.store = VectorStore(dim=self.embedder.dim, path=self.settings.vector_store_path)

    def is_referenced(self, query: str) -> bool:
        return bool(MEMORY_TRIGGER_RE.search(query))

    def index_document(self, text: str, source: str, namespace: Optional[str] = None) -> int:
        n_before = self.store.ntotal()
        chunks = chunk_text(text, source)
        if not chunks:
            return 0
        print(f"[DEBUG index_document] source={source} chunks={len(chunks)} faiss_ntotal_before={n_before}", flush=True)
        for i, c in enumerate(chunks):
            print(f"[DEBUG index_document]   chunk[{i}]: {len(c.text)} chars, ~{len(c.text)//4} tokens", flush=True)
        vectors = self.embedder.embed([c.text for c in chunks])
        now = datetime.now(timezone.utc).isoformat()
        metas = [Meta(chunk_id=c.chunk_id, source=source, text=c.text, timestamp=now, namespace=namespace) for c in chunks]
        self.store.add(vectors, metas)
        n_after = self.store.ntotal()
        print(f"[DEBUG index_document] faiss_ntotal_after={n_after} (delta={n_after - n_before}) last_sync={now}", flush=True)
        return len(chunks)

    def retrieve(self, query: str, k: Optional[int] = None, namespace: Optional[str] = None) -> list[RetrievedChunk]:
        k = k or self.settings.retrieval_top_k
        qvec = self.embedder.embed_one(query)
        hits = self.store.search(qvec, k)

        results = []
        for meta, score in hits:
            if namespace is not None and meta.namespace != namespace:
                continue
            used = score >= self.settings.memory_score_floor
            reason = (
                f"cosine similarity {score:.2f} >= floor {self.settings.memory_score_floor}"
                if used
                else f"below relevance floor ({score:.2f} < {self.settings.memory_score_floor}) — discarded"
            )
            results.append(RetrievedChunk(meta.source, meta.text, score, used, reason))
        return results

    def build_context_block(self, chunks: list[RetrievedChunk], max_chunks: int) -> Optional[str]:
        used = [c for c in chunks if c.used][:max_chunks]
        if not used:
            return None
        lines = ["[MEMORY CONTEXT — retrieved memory, use only if relevant]"]
        for i, c in enumerate(used, 1):
            lines.append(f'{i}. (source: {c.source}) "{c.text[:400]}"')
        lines.append("[END CONTEXT]")
        return "\n".join(lines)

    def indexed_sources(self) -> list[str]:
        return self.store.list_sources()

    def rebuild(self) -> dict:
        """Clear the FAISS index and re-index all documents from the knowledge directory."""
        import os

        print("[REBUILD] Starting memory rebuild", flush=True)
        before_vectors = self.store.ntotal()
        before_meta = len(self.store.all_meta())
        print(f"[REBUILD] Clearing existing index: vectors={before_vectors}, metadata={before_meta}", flush=True)

        self.store.clear()
        print(f"[REBUILD] Cleared. faiss_ntotal={self.store.ntotal()}", flush=True)

        knowledge_dir = self.settings.knowledge_dir
        print(f"[REBUILD] Scanning directory: {knowledge_dir}", flush=True)

        doc_extensions = {".txt", ".md", ".pdf"}
        documents: list[str] = []
        for root, dirs, files in os.walk(knowledge_dir):
            dirs[:] = [d for d in dirs if d not in ("__pycache__", "store", ".venv", "node_modules")]
            for fname in sorted(files):
                if os.path.splitext(fname)[1].lower() in doc_extensions:
                    documents.append(os.path.join(root, fname))

        print(f"[REBUILD] Documents found: {len(documents)}", flush=True)
        if not documents:
            print("[REBUILD] No documents found in knowledge directory", flush=True)
            return {"documents": 0, "vectors": 0, "errors": []}

        errors: list[str] = []
        total_chunks = 0
        for doc_path in documents:
            source = os.path.basename(doc_path)
            print(f"[REBUILD] Indexing: {source}", flush=True)
            try:
                with open(doc_path, "r", encoding="utf-8", errors="ignore") as f:
                    text = f.read()
                n = self.index_document(text, source=source)
                total_chunks += n
                print(f"[REBUILD]   {source}: {n} chunks", flush=True)
            except Exception as e:
                errors.append(f"{source}: {e}")
                print(f"[REBUILD]   ERROR {source}: {e}", flush=True)

        stats = self.stats()
        print(f"[REBUILD COMPLETE] documents={stats['indexed']} vectors={stats['vectors']} chunks={total_chunks} errors={len(errors)}", flush=True)
        return {
            "documents": stats["indexed"],
            "vectors": stats["vectors"],
            "memories": stats["memories"],
            "lastSync": stats["lastSync"],
            "errors": errors,
        }

    def sync(self) -> dict:
        """Incremental sync: only re-embed changed/new files, preserve unchanged vectors."""
        import os
        import numpy as np

        knowledge_dir = self.settings.knowledge_dir
        sync_state = self.store._read_sync_state()
        print(f"[MEMORY SYNC] Scanning {knowledge_dir}", flush=True)

        # Scan knowledge_dir for document files
        doc_extensions = {".txt", ".md", ".pdf"}
        documents: dict[str, str] = {}
        for root, dirs, files in os.walk(knowledge_dir):
            dirs[:] = [d for d in dirs if d not in ("__pycache__", "store", ".venv", "node_modules")]
            for fname in sorted(files):
                if os.path.splitext(fname)[1].lower() in doc_extensions:
                    documents[os.path.basename(fname)] = os.path.join(root, fname)

        # Classify files: new, changed, or unchanged
        new_files: list[tuple[str, str, float]] = []
        changed_files: list[tuple[str, str, float]] = []
        unchanged: list[str] = []
        for source, doc_path in documents.items():
            file_mtime = os.path.getmtime(doc_path)
            stored_mtime = sync_state.get(source)
            if stored_mtime is None:
                new_files.append((source, doc_path, file_mtime))
            elif file_mtime != stored_mtime:
                changed_files.append((source, doc_path, file_mtime))
            else:
                unchanged.append(source)

        print(f"[MEMORY SYNC] Changed files: {[s for s, _, _ in changed_files + new_files]}", flush=True)
        print(f"[MEMORY SYNC] Unchanged: {unchanged}", flush=True)

        if not changed_files and not new_files:
            stats = self.stats()
            print(f"[MEMORY SYNC] No changes detected. vectors={stats['vectors']}", flush=True)
            return {
                "changed": 0,
                "sources": stats["indexed"],
                "vectors": stats["vectors"],
                "lastSync": stats["lastSync"],
            }

        before_vectors = self.store.ntotal()
        all_metas = self.store.all_meta()

        # Preserve vectors for unchanged sources using VectorStore helper
        unchanged_set = set(unchanged)
        preserved_vectors = self.store.get_vectors_by_source(unchanged_set) if unchanged_set else []
        preserved_metas = [m for m in all_metas if m.source in unchanged_set]

        # Re-embed new and changed files
        new_vectors_list = []
        new_metas = []
        total_chunks = 0
        for source, doc_path, file_mtime in changed_files + new_files:
            with open(doc_path, "r", encoding="utf-8", errors="ignore") as f:
                text = f.read()
            chunks = chunk_text(text, source)
            if not chunks:
                continue
            vectors = self.embedder.embed([c.text for c in chunks])
            now = datetime.now(timezone.utc).isoformat()
            new_vectors_list.append(vectors)
            for ci, c in enumerate(chunks):
                new_metas.append(Meta(chunk_id=ci, source=source, text=c.text, timestamp=now))
            total_chunks += len(chunks)
            print(f"[MEMORY SYNC] Indexed {source}: {len(chunks)} chunks", flush=True)

        # Rebuild FAISS index with preserved + new vectors
        all_vectors = np.empty((0, self.store.dim), dtype="float32")
        if preserved_vectors:
            all_vectors = np.vstack([all_vectors, np.array(preserved_vectors, dtype="float32")])
        if new_vectors_list:
            all_vectors = np.vstack([all_vectors, np.vstack(new_vectors_list)])

        self.store.rebuild_index(all_vectors, preserved_metas + new_metas)

        # Update sync state
        for source, _, file_mtime in changed_files + new_files:
            sync_state[source] = file_mtime
        self.store._write_sync_state(sync_state)

        after_vectors = self.store.ntotal()
        stats = self.stats()

        print(f"[MEMORY SYNC COMPLETE]", flush=True)
        print(f"  Changed files: {[s for s, _, _ in changed_files + new_files]}", flush=True)
        print(f"  Chunks added: {total_chunks}", flush=True)
        print(f"  Vectors before: {before_vectors}", flush=True)
        print(f"  Vectors after: {after_vectors}", flush=True)
        print(f"  Sources: {stats['indexed']}", flush=True)
        print(f"  Last sync: {stats['lastSync']}", flush=True)

        return {
            "changed": len(changed_files) + len(new_files),
            "sources": stats["indexed"],
            "vectors": stats["vectors"],
            "lastSync": stats["lastSync"],
        }

    def stats(self) -> dict:
        """Return real memory statistics from the vector store.

        ``lastSync`` is returned as a raw ISO timestamp; the frontend is
        responsible for formatting it into a human-readable relative string.
        """
        metas = self.store.all_meta()
        sources = self.store.list_sources()
        last_sync = ""
        if metas:
            last_sync = max(m.timestamp for m in metas)
        return {
            "indexed": len(sources),
            "memories": len(metas),
            "vectors": self.store.ntotal(),
            "lastSync": last_sync if last_sync else "",
        }

    def list_memories(self) -> list[dict]:
        """Return one entry per unique source document with a snippet and timestamp."""
        metas = self.store.all_meta()
        seen: dict[str, Meta] = {}
        for m in sorted(metas, key=lambda x: x.timestamp, reverse=True):
            if m.source not in seen:
                seen[m.source] = m
        return [
            {
                "doc": m.source,
                "snippet": m.text[:180],
                "ts": m.timestamp,
            }
            for m in seen.values()
        ]
