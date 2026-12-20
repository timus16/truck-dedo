"""RAG pipeline: retrieve (FAISS vector or keyword), then answer via llm-service.

search()/ask() take an engine_factory (callable returning a Session or engine)
so tests can inject sqlite-backed engines. Retrieval is mode-aware:
  * an index is available AND an encoder is available -> vector FAISS search
  * otherwise -> keyword_search (lexical, no index / encoder needed)
ask() then prompts llm-service /generate and falls back to extractive on error.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any

import httpx

from rag.documents import build_documents
from rag.embeddings import embedding_mode, get_encoder
from rag.index import FaissIndex

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "You are Truck Dede, a helpful assistant for a truck and vehicle marketplace. "
    "Answer using only the provided context."
)

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _call_llm(llm_service_url: str, prompt: str, max_tokens: int = 300) -> str:
    """POST to llm-service /generate; raises on transport or HTTP errors."""
    url = llm_service_url.rstrip("/") + "/generate"
    payload = {
        "prompt": prompt,
        "system": SYSTEM_PROMPT,
        "max_tokens": max_tokens,
        "temperature": 0.2,
    }
    with httpx.Client(timeout=60.0) as client:
        response = client.post(url, json=payload)
        response.raise_for_status()
        data = response.json()
    text = data.get("text", "")
    if not text:
        raise ValueError("llm-service returned empty text")
    return text


def _query_tokens(query: str) -> list[str]:
    return [token for token in _TOKEN_RE.findall(query.lower()) if len(token) > 2]


def keyword_search(
    engine_factory: Callable,
    query: str,
    top_k: int = 5,
) -> list[dict[str, Any]]:
    """Lexical search over the catalog (no FAISS index / encoder needed).

    Scores each document by the fraction of query tokens (lowercase, len>2)
    found in its text; returns the same schema as vector search:
    [{"text", "score", "vehicle_id", "extra"}].
    """
    with engine_factory() as session:
        docs = build_documents(session)
    tokens = _query_tokens(query)
    scored: list[tuple[float, dict[str, Any]]] = []
    for doc in docs:
        text = doc["text"].casefold()
        if tokens:
            matches = sum(1 for token in tokens if token in text)
            score = matches / len(tokens)
        else:
            score = 0.0
        scored.append((score, doc))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    results: list[dict[str, Any]] = []
    for score, doc in scored[:top_k]:
        results.append(
            {
                "text": doc["text"],
                "score": float(score),
                "vehicle_id": doc["vehicle_id"],
                "extra": doc["extra"],
            }
        )
    return results


def _retrieve(
    engine_factory: Callable,
    encoder,
    index: FaissIndex,
    query: str,
    top_k: int,
) -> list[dict[str, Any]]:
    query_vector = encoder.encode([query])
    return index.search(query_vector, top_k=top_k)


def _resolve_index(settings, index: FaissIndex | None) -> FaissIndex | None:
    if index is not None:
        return index
    try:
        loaded = FaissIndex.load(settings.faiss_index_path)
    except Exception:  # noqa: BLE001 - optional index load; any failure means not built
        return None
    return loaded if loaded.size > 0 else None


def _retrieve_mode(
    engine_factory: Callable,
    query: str,
    top_k: int,
    encoder: Any | None = None,
    index: FaissIndex | None = None,
) -> list[dict[str, Any]]:
    from truckde_shared.config import get_settings

    settings = get_settings()
    if index is None and embedding_mode(settings) != "keyword":
        index = _resolve_index(settings, None)
    if index is not None:
        enc = encoder or get_encoder(settings)
        if enc is not None:
            return _retrieve(engine_factory, enc, index, query, top_k)
    return keyword_search(engine_factory, query, top_k)


def search(
    engine_factory: Callable,
    query: str,
    top_k: int = 5,
    encoder: Any | None = None,
    index: FaissIndex | None = None,
) -> list[dict[str, Any]]:
    """Retrieve top_k results (vector when an index + encoder exist, else keyword)."""
    return _retrieve_mode(engine_factory, query, top_k, encoder=encoder, index=index)


def _extractive_fallback(results: list[dict[str, Any]], max_len: int = 500) -> str:
    if not results:
        return "The answer is not in the current catalog."
    text = results[0].get("text", "")
    return text[:max_len] + ("..." if len(text) > max_len else "")


def ask(
    engine_factory: Callable,
    question: str,
    top_k: int = 4,
    llm_service_url: str | None = None,
    encoder: Any | None = None,
    index: FaissIndex | None = None,
) -> dict[str, Any]:
    """Retrieve context (vector or keyword), ask llm-service, fall back to extractive."""
    from truckde_shared.config import get_settings

    settings = get_settings()
    llm_service_url = llm_service_url or settings.llm_service_url
    results = _retrieve_mode(engine_factory, question, top_k, encoder=encoder, index=index)
    sources = [
        {"vehicle_id": r["vehicle_id"], "text": r["text"], "score": r["score"]}
        for r in results
    ]

    context = "\n\n".join(f"[{i + 1}] {r['text']}" for i, r in enumerate(results))
    prompt = (
        "Answer the question about trucks/vehicles using ONLY the context. "
        "If the answer is not in context, say so.\n"
        f"Context:\n{context}\n"
        f"Question: {question}"
    )

    try:
        answer = _call_llm(llm_service_url, prompt, max_tokens=300)
    except Exception as exc:  # noqa: BLE001 - intentional: extractive fallback when llm-service is down
        logger.warning("llm-service call failed (%s); using extractive fallback", exc)
        answer = _extractive_fallback(results)

    return {"answer": answer, "sources": sources}