import hashlib

import numpy as np
import pytest

from config.settings import Settings
from memory.rag import RAG, RetrievedChunk
from memory.vector_store import VectorStore


class FakeEmbedder:
    dim = 8

    def _vec(self, text: str) -> np.ndarray:
        vec = np.zeros(self.dim, dtype=np.float32)
        for token in text.lower().split():
            digest = int(hashlib.md5(token.encode("utf-8")).hexdigest(), 16)
            vec[digest % self.dim] += 1.0
        norm = np.linalg.norm(vec)
        return vec / norm if norm else vec

    def embed(self, texts):
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        return np.stack([self._vec(t) for t in texts]).astype(np.float32)

    def embed_one(self, text: str) -> np.ndarray:
        return self._vec(text)


@pytest.fixture()
def rag(tmp_path) -> RAG:
    instance = RAG.__new__(RAG)
    instance.settings = Settings(_env_file=None)
    instance.settings.vector_store_path = str(tmp_path / "store" / "aura.index")
    instance.embedder = FakeEmbedder()
    instance.store = VectorStore(dim=FakeEmbedder.dim, path=instance.settings.vector_store_path)
    return instance


def test_index_and_retrieve_roundtrip(rag):
    text = "the quarterly budget meeting moved to friday afternoon"
    indexed = rag.index_document(text, source="notes.md", namespace="secretary")
    assert indexed >= 1
    assert "notes.md" in rag.indexed_sources()

    hits = rag.retrieve(text, k=5)
    assert hits
    assert hits[0].source == "notes.md"
    assert hits[0].used is True
    assert hits[0].score >= rag.settings.memory_score_floor


def test_retrieve_on_empty_store_returns_empty(rag):
    assert rag.retrieve("anything at all", k=5) == []


def test_namespace_filter_excludes_other_namespaces(rag):
    rag.index_document("secretary only private reminder content", source="a.md", namespace="secretary")
    assert rag.retrieve("secretary only private reminder content", namespace="research") == []
    assert rag.retrieve("secretary only private reminder content", namespace="secretary") != []


def test_index_empty_text_adds_nothing(rag):
    assert rag.index_document("", source="empty.md") == 0
    assert rag.indexed_sources() == []


def test_build_context_block_none_when_nothing_used(rag):
    chunks = [RetrievedChunk(source="x.md", text="weak match", score=0.01, used=False, reason="below floor")]
    assert rag.build_context_block(chunks, max_chunks=3) is None


def test_build_context_block_includes_used_chunks(rag):
    rag.index_document("the deploy checklist lives in the ops runbook", source="ops.md")
    hits = rag.retrieve("the deploy checklist lives in the ops runbook", k=3)
    block = rag.build_context_block(hits, max_chunks=2)
    assert block is not None
    assert "MEMORY CONTEXT" in block
    assert "ops.md" in block
