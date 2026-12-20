"""FAISS vector index wrapper for rag-service.

Lazy faiss import: importing this module never requires faiss-cpu; operations
that actually need it raise RuntimeError when the library is missing.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

INDEX_FILE = "index.faiss"
METADATA_FILE = "metadata.json"


def _require_faiss():
    try:
        import faiss

        return faiss
    except ImportError as exc:
        raise RuntimeError("faiss-cpu not installed") from exc


class FaissIndex:
    """Flat inner-product index over L2-normalized vectors (cosine similarity)."""

    def __init__(self, dim: int = 384) -> None:
        self.dim = dim
        self.metadata: list[dict[str, Any]] = []
        self._index = None

    @property
    def size(self) -> int:
        return len(self.metadata)

    def build(self, vectors: np.ndarray, metadata: list[dict[str, Any]]) -> FaissIndex:
        """Build the in-memory index from vectors (already L2-normalized) + metadata."""
        faiss = _require_faiss()
        if vectors.ndim != 2:
            raise ValueError("vectors must be 2-D: (n_docs, dim)")
        if len(metadata) != vectors.shape[0]:
            raise ValueError("metadata length must match vector count")
        self.dim = int(vectors.shape[1])
        index = faiss.IndexFlatIP(self.dim)
        index.add(np.ascontiguousarray(vectors, dtype=np.float32))
        self._index = index
        self.metadata = metadata
        logger.info("Built FAISS index with %d documents (dim=%d)", index.ntotal, self.dim)
        return self

    def save(self, path: str) -> None:
        """Persist index + metadata to a directory (index.faiss + metadata.json)."""
        faiss = _require_faiss()
        if self._index is None:
            raise RuntimeError("index is empty; call build() first")
        os.makedirs(path, exist_ok=True)
        faiss.write_index(self._index, os.path.join(path, INDEX_FILE))
        with open(os.path.join(path, METADATA_FILE), "w", encoding="utf-8") as fh:
            json.dump(self.metadata, fh, ensure_ascii=False)
        logger.info("Saved FAISS index to %s", path)

    @classmethod
    def load(cls, path: str) -> FaissIndex:
        """Load a previously saved index directory."""
        faiss = _require_faiss()
        index_path = os.path.join(path, INDEX_FILE)
        meta_path = os.path.join(path, METADATA_FILE)
        if not os.path.exists(index_path):
            raise FileNotFoundError(f"FAISS index not found at {index_path}")
        index = faiss.read_index(index_path)
        metadata: list[dict[str, Any]] = []
        if os.path.exists(meta_path):
            with open(meta_path, "r", encoding="utf-8") as fh:
                metadata = json.load(fh)
        instance = cls(dim=int(index.d))
        instance._index = index
        instance.metadata = metadata
        logger.info("Loaded FAISS index from %s (%d docs)", path, index.ntotal)
        return instance

    def search(self, query_vector: np.ndarray, top_k: int = 5) -> list[dict[str, Any]]:
        """Return top_k results as [{"text","score","vehicle_id","extra"}]."""
        if self._index is None or self._index.ntotal == 0:
            return []
        vec = np.asarray(query_vector, dtype=np.float32).reshape(1, -1)
        scores, ids = self._index.search(vec, min(top_k, self._index.ntotal))
        results: list[dict[str, Any]] = []
        for score, idx in zip(scores[0], ids[0]):
            if idx < 0:
                continue
            meta = self.metadata[int(idx)]
            results.append(
                {
                    "text": meta.get("text", ""),
                    "score": float(score),
                    "vehicle_id": meta.get("vehicle_id", ""),
                    "extra": meta.get("extra", {}),
                }
            )
        return results