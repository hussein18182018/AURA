"""
Vector store abstraction. Uses FAISS (IndexFlatIP over normalized vectors,
i.e. cosine similarity) when available, and falls back to a pure-numpy
brute-force index otherwise so the system still runs without the extra
compiled dependency.
"""
from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import Optional

import numpy as np

try:
    import faiss  # type: ignore
    _HAS_FAISS = True
except ImportError:
    _HAS_FAISS = False


@dataclass
class Meta:
    chunk_id: int
    source: str
    text: str
    timestamp: str
    namespace: Optional[str] = None


class VectorStore:
    def __init__(self, dim: int, path: str):
        self.dim = dim
        self.path = path
        self._lock = threading.Lock()
        self._meta: list[Meta] = []
        self._load_mtime: float = 0.0
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)

        if _HAS_FAISS:
            self._index = faiss.IndexFlatIP(dim)
        else:
            self._vectors = np.zeros((0, dim), dtype="float32")

        self._load()

    # ---- persistence ----
    def _meta_path(self) -> str:
        return self.path + ".meta.json"

    def _sync_state_path(self) -> str:
        return self.path + ".sync.json"

    def _read_sync_state(self) -> dict:
        """Read the sync state mapping source filenames to file mtimes."""
        try:
            with open(self._sync_state_path()) as f:
                return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _write_sync_state(self, state: dict) -> None:
        with open(self._sync_state_path(), "w") as f:
            json.dump(state, f, indent=2)

    def _data_mtime(self) -> float:
        """Return the newest mtime among index and metadata files on disk."""
        mtime = 0.0
        for p in (self.path, self._meta_path(), self.path + ".npy"):
            try:
                mtime = max(mtime, os.path.getmtime(p))
            except OSError:
                pass
        return mtime

    def refresh_if_stale(self) -> None:
        """Reload from disk if the index/metadata files have changed since last load.

        Must be called while holding ``self._lock``.
        """
        disk_mtime = self._data_mtime()
        if disk_mtime > self._load_mtime:
            self._load()
            self._load_mtime = disk_mtime

    def _load(self):
        if os.path.exists(self._meta_path()):
            with open(self._meta_path()) as f:
                self._meta = [Meta(**m) for m in json.load(f)]
        if _HAS_FAISS and os.path.exists(self.path):
            self._index = faiss.read_index(self.path)
        elif not _HAS_FAISS and os.path.exists(self.path + ".npy"):
            self._vectors = np.load(self.path + ".npy")

    def _save(self):
        with open(self._meta_path(), "w") as f:
            json.dump([asdict(m) for m in self._meta], f)
        if _HAS_FAISS:
            faiss.write_index(self._index, self.path)
        else:
            np.save(self.path + ".npy", self._vectors)
        self._load_mtime = self._data_mtime()

    # ---- mutation ----
    def clear(self) -> None:
        """Reset the index and metadata — used by rebuild."""
        with self._lock:
            if _HAS_FAISS:
                self._index = faiss.IndexFlatIP(self.dim)
            else:
                self._vectors = np.zeros((0, self.dim), dtype="float32")
            self._meta = []
            self._save()
            self._load_mtime = self._data_mtime()

    def add(self, vectors: np.ndarray, metas: list[Meta]) -> None:
        with self._lock:
            if _HAS_FAISS:
                self._index.add(vectors)
            else:
                self._vectors = np.vstack([self._vectors, vectors])
            self._meta.extend(metas)
            self._save()

    # ---- query ----
    def search(self, query_vec: np.ndarray, k: int) -> list[tuple[Meta, float]]:
        with self._lock:
            self.refresh_if_stale()
            n = len(self._meta)
            if n == 0:
                return []
            k = min(k, n)
            if _HAS_FAISS:
                scores, idxs = self._index.search(query_vec.reshape(1, -1), k)
                pairs = [(self._meta[i], float(s)) for s, i in zip(scores[0], idxs[0]) if i != -1]
            else:
                sims = self._vectors @ query_vec  # already normalized -> cosine
                top = np.argsort(-sims)[:k]
                pairs = [(self._meta[i], float(sims[i])) for i in top]
            return pairs

    def list_sources(self) -> list[str]:
        with self._lock:
            self.refresh_if_stale()
            return sorted({m.source for m in self._meta})

    def ntotal(self) -> int:
        """Return the actual number of vectors stored in the index."""
        with self._lock:
            self.refresh_if_stale()
            if _HAS_FAISS:
                n = int(self._index.ntotal)
                if not hasattr(self, '_logged_load'):
                    print(f"[DEBUG VectorStore] FAISS loaded, index.ntotal={n}, dimension={self._index.d}", flush=True)
                    self._logged_load = True
                return n
            n = int(self._vectors.shape[0])
            return n

    def all_meta(self) -> list[Meta]:
        """Return a copy of all metadata entries (one per indexed chunk)."""
        with self._lock:
            self.refresh_if_stale()
            return list(self._meta)

    def get_vectors_by_source(self, sources: set[str]) -> list[np.ndarray]:
        """Return vectors (as 1-D arrays) for all metadata entries whose source
        is in *sources*.  Uses FAISS ``reconstruct`` when available.
        """
        with self._lock:
            self.refresh_if_stale()
            indices = [i for i, m in enumerate(self._meta) if m.source in sources]
            vecs: list[np.ndarray] = []
            for i in indices:
                if _HAS_FAISS:
                    vecs.append(np.array(self._index.reconstruct(i), dtype="float32"))
                else:
                    vecs.append(self._vectors[i].copy())
            return vecs

    def rebuild_index(self, vectors: np.ndarray, metas: list[Meta]) -> None:
        """Replace the FAISS index and metadata atomically."""
        with self._lock:
            if _HAS_FAISS:
                self._index = faiss.IndexFlatIP(self.dim)
                if vectors.shape[0] > 0:
                    self._index.add(vectors)
            else:
                self._vectors = vectors if vectors.shape[0] > 0 else np.zeros((0, self.dim), dtype="float32")
            self._meta = metas
            self._save()
