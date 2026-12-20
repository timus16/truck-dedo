"""Tests for rag.index.FaissIndex (skipped entirely when faiss is missing)."""

from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("faiss")

from rag.index import FaissIndex


def _fake_vectors() -> np.ndarray:
    rng = np.random.default_rng(42)
    vecs = rng.normal(size=(4, 8)).astype(np.float32)
    norms = np.linalg.norm(vecs, axis=1, keepdims=True)
    return vecs / norms


def test_build_and_search_nearest_first(tmp_path) -> None:
    vecs = _fake_vectors()
    metadata = [
        {"vehicle_id": f"v{i}", "text": f"doc {i}", "extra": {"make": f"M{i}"}}
        for i in range(4)
    ]
    index = FaissIndex()
    index.build(vecs, metadata)
    index.save(str(tmp_path))

    loaded = FaissIndex.load(str(tmp_path))
    assert loaded.size == 4

    results = loaded.search(vecs[2], top_k=2)
    assert len(results) == 2
    assert results[0]["vehicle_id"] == "v2"
    assert results[0]["score"] > results[1]["score"]
    assert results[0]["text"] == "doc 2"
    assert results[0]["extra"] == {"make": "M2"}


def test_metadata_roundtrip(tmp_path) -> None:
    vecs = _fake_vectors()
    metadata = [
        {"vehicle_id": "abc", "text": "Volvo FH16", "extra": {"make": "Volvo", "year": 2021}}
    ]
    index = FaissIndex()
    index.build(vecs[:1], metadata)
    index.save(str(tmp_path))

    loaded = FaissIndex.load(str(tmp_path))
    assert loaded.metadata[0]["vehicle_id"] == "abc"
    assert loaded.metadata[0]["extra"]["year"] == 2021


def test_missing_index_raises(tmp_path) -> None:
    with pytest.raises(FileNotFoundError):
        FaissIndex.load(str(tmp_path / "nope"))