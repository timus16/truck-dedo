"""Text embedding encoders for rag-service.

Modes (see Settings.embedding_backend):
  local  - sentence-transformers (lazy torch import; opt-in build arg).
  remote - HTTP embeddings via any OpenAI-compatible /v1/embeddings endpoint.
  auto   - remote HTTP when EMBEDDINGS_API_KEY is set, else keyword mode (None).
  keyword- no encoder at all (lexical retrieval in rag.pipeline).

HashEncoder is a deterministic 384-dim fallback kept for tests / no-dependency
environments. Importing this module never pulls torch or haystack.
"""

from __future__ import annotations

import hashlib
import logging
import re

import httpx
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


class EmbeddingError(RuntimeError):
    """Raised when a remote embeddings request fails or returns a bad shape."""


class HttpEmbeddingClient:
    """OpenAI-compatible /v1/embeddings client (remote embeddings).

    Posts ``{model, input:[...]}`` to ``{base_url}/embeddings`` in batches of
    ``batch_size`` (64), sends ``Authorization: Bearer <key>`` when a key is
    present, and returns a list of vectors in input order. If the response
    carries per-item ``index`` fields they are used to restore input order.
    Raises :class:`EmbeddingError` on HTTP failure or malformed payload.
    """

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        client: httpx.Client | None = None,
        batch_size: int = 64,
        timeout: float = 60.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key or ""
        self.model = model
        self._client = client
        self.batch_size = batch_size
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _encode_chunk(self, chunk: list[str]) -> list[list[float]]:
        payload = {"model": self.model, "input": chunk}
        url = f"{self.base_url}/embeddings"
        client = self._client
        owns_client = client is None
        if owns_client:
            client = httpx.Client(timeout=self.timeout)
        try:
            response = client.post(url, json=payload, headers=self._headers())
            if response.status_code >= 400:
                raise EmbeddingError(
                    f"embeddings HTTP {response.status_code}: {response.text[:500]}"
                )
            data = response.json()
        finally:
            if owns_client:
                client.close()
        items = data.get("data") or []
        indexed: list[tuple[int, list[float]]] = []
        for pos, item in enumerate(items):
            idx = item.get("index", pos)
            indexed.append((idx, item["embedding"]))
        indexed.sort(key=lambda pair: pair[0])
        if len(indexed) != len(chunk):
            raise EmbeddingError(
                f"embeddings returned {len(indexed)} vectors for {len(chunk)} inputs"
            )
        return [vec for _, vec in indexed]

    def encode(self, texts: list[str]) -> list[list[float]]:
        """Encode texts, batching at most ``batch_size`` per request."""
        if not texts:
            return []
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            vectors.extend(self._encode_chunk(texts[start:start + self.batch_size]))
        return vectors


def embedding_mode(settings) -> str:
    """Return the effective embedding mode: "local", "remote", or "keyword".

    "remote" requires EMBEDDINGS_API_KEY when backend is "remote"/"auto";
    otherwise the effective mode degrades to keyword (no embeddings).
    """
    backend = (getattr(settings, "embedding_backend", "auto") or "auto").strip().lower()
    has_key = bool(getattr(settings, "embeddings_api_key", ""))
    if backend == "local":
        return "local"
    if backend == "keyword":
        return "keyword"
    if backend == "remote":
        return "remote" if has_key else "keyword"
    # auto
    return "remote" if has_key else "keyword"


def get_encoder(settings):
    """Return the encoder selected by ``settings.embedding_backend``.

    local  -> SentenceTransformerEncoder (lazy torch)
    remote -> HttpEmbeddingClient (warn + None if no key)
    auto   -> HttpEmbeddingClient when EMBEDDINGS_API_KEY is set, else None (keyword)
    keyword-> None (lexical retrieval)
    """
    backend = (getattr(settings, "embedding_backend", "auto") or "auto").strip().lower()
    has_key = bool(getattr(settings, "embeddings_api_key", ""))
    if backend == "local":
        logger.info("Active encoder: sentence-transformers (%s)", settings.embedding_model)
        return SentenceTransformerEncoder(settings.embedding_model)
    if backend == "keyword":
        logger.info("Active encoder: keyword mode (no embeddings)")
        return None
    if backend == "remote":
        if not has_key:
            logger.warning(
                "EMBEDDING_BACKEND=remote but EMBEDDINGS_API_KEY is empty; "
                "falling back to keyword mode"
            )
            return None
        client = HttpEmbeddingClient(
            settings.embeddings_url, settings.embeddings_api_key, settings.embedding_model
        )
        logger.info("Active encoder: remote HTTP (%s)", settings.embedding_model)
        return client
    # auto
    if has_key:
        client = HttpEmbeddingClient(
            settings.embeddings_url, settings.embeddings_api_key, settings.embedding_model
        )
        logger.info("Active encoder: remote HTTP (%s)", settings.embedding_model)
        return client
    logger.info("EMBEDDINGS_API_KEY not set - using keyword retrieval (no embeddings)")
    return None