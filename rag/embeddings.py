"""Text embedding encoders for rag-service.

Primary encoder: sentence-transformers (lazy import so importing the package
never pulls torch). Fallback: a deterministic hashed n-gram encoder used for
tests and environments without heavy dependencies.
"""

from __future__ import annotations

import hashlib
import logging
import re

import numpy as np

logger = logging.getLogger(__name__)

_WORD_RE = re.compile(r"[a-z0-9]+")


class HashEncoder:
    """Deterministic fallback encoder: hashed unigrams + bigrams, L2-normalized.

    Produces 384-dimensional vectors to match the dimensionality of the default
    sentence-transformers model (all-MiniLM-L6-v2).
    """

    def __init__(self, dim: int = 384) -> None:
        self.dim = dim

    def encode(self, texts: list[str]) -> np.ndarray:
        vectors = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, text in enumerate(texts):
            words = _WORD_RE.findall(text.lower())
            tokens: list[str] = list(words)
            tokens += [f"{words[j]} {words[j + 1]}" for j in range(len(words) - 1)]
            vec = np.zeros(self.dim, dtype=np.float32)
            for token in tokens:
                digest = hashlib.md5(token.encode("utf-8")).digest()
                idx = int.from_bytes(digest[:4], "little") % self.dim
                sign = 1.0 if digest[4] % 2 == 0 else -1.0
                vec[idx] += sign
            norm = float(np.linalg.norm(vec))
            if norm > 0:
                vec /= norm
            vectors[i] = vec
        return vectors


class SentenceTransformerEncoder:
    """Lazy sentence-transformers wrapper (torch is imported only on first use)."""

    def __init__(self, model_name: str) -> None:
        from sentence_transformers import SentenceTransformer

        self._model = SentenceTransformer(model_name)
        logger.info("Loaded sentence-transformers model %s", model_name)

    def encode(self, texts: list[str]) -> np.ndarray:
        return self._model.encode(texts, convert_to_numpy=True, show_progress_bar=False)


def get_encoder(settings):
    """Return the best available encoder for the given settings.

    Tries sentence-transformers first and falls back to HashEncoder when the
    library is not installed. The active encoder name is logged.
    """
    try:
        encoder = SentenceTransformerEncoder(settings.embedding_model)
        logger.info("Active encoder: sentence-transformers (%s)", settings.embedding_model)
        return encoder
    except Exception as exc:  # noqa: BLE001 - intentional: fall back to torch-free HashEncoder
        logger.warning("sentence-transformers unavailable (%s); using HashEncoder fallback", exc)
        logger.info("Active encoder: HashEncoder (384-dim hashed n-grams)")
        return HashEncoder()