"""Tests for rag.embeddings: HashEncoder determinism/dims/normalization."""

from __future__ import annotations

import numpy as np
import pytest

from rag.embeddings import HashEncoder


def test_hash_encoder_dims() -> None:
    enc = HashEncoder()
    out = enc.encode(["Volvo FH16 2021", "Mercedes-Benz Actros"])
    assert out.shape == (2, 384)
    assert out.dtype == np.float32


def test_hash_encoder_determinism() -> None:
    enc = HashEncoder()
    texts = ["Volvo FH16 2021 diesel", "Isuzu NPR box truck"]
    a = enc.encode(texts)
    b = enc.encode(texts)
    assert np.array_equal(a, b)


def test_hash_encoder_l2_normalized() -> None:
    enc = HashEncoder()
    out = enc.encode(["Volvo FH16 flagship truck for sale in Rotterdam"])
    norm = float(np.linalg.norm(out[0]))
    assert abs(norm - 1.0) < 1e-5


def test_hash_encoder_empty_text_is_zero() -> None:
    enc = HashEncoder()
    out = enc.encode([""])
    assert float(np.linalg.norm(out[0])) == 0.0


def test_hash_encoder_case_insensitive() -> None:
    enc = HashEncoder()
    a = enc.encode(["Volvo FH16"])[0]
    b = enc.encode(["volvo fh16"])[0]
    assert np.allclose(a, b)


def test_sentence_transformer_guarded() -> None:
    pytest.importorskip("sentence_transformers")
    from rag.embeddings import SentenceTransformerEncoder

    enc = SentenceTransformerEncoder("sentence-transformers/all-MiniLM-L6-v2")
    out = enc.encode(["hello trucks"])
    assert out.shape[0] == 1