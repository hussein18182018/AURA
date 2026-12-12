"""
all-MiniLM-L6-v2 sentence embeddings, 384-dim. Resident in VRAM (tiny), used
by both the indexer (memory/chunking.py) and the retriever (memory/rag.py).
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np
from sentence_transformers import SentenceTransformer

from config.settings import get_settings


class Embedder:
    def __init__(self):
        self.settings = get_settings()
        self.model = SentenceTransformer(self.settings.embedding_model)
        self.dim = self.model.get_embedding_dimension()

    def embed(self, texts: list[str]) -> np.ndarray:
        return np.asarray(
            self.model.encode(texts, normalize_embeddings=True, show_progress_bar=False),
            dtype="float32",
        )

    def embed_one(self, text: str) -> np.ndarray:
        return self.embed([text])[0]


@lru_cache
def get_embedder() -> Embedder:
    return Embedder()
