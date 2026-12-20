"""RAG pipeline: retrieve from FAISS, then answer via llm-service.

Both search() and ask() take an engine_factory (callable returning a Session or
engine) so tests can inject sqlite-backed engines.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import httpx

from rag.embeddings import get_encoder
from rag.index import FaissIndex

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "You are Truck Dede, a helpful assistant for a truck and vehicle marketplace. "
    "Answer using only the provided context."
)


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


def _retrieve(
    engine_factory: Callable,
    encoder,
    index: FaissIndex,
    query: str,
    top_k: int,
) -> list[dict[str, Any]]:
    query_vector = encoder.encode([query])
    return index.search(query_vector, top_k=top_k)


def search(
    engine_factory: Callable,
    query: str,
    top_k: int = 5,
    encoder: Any | None = None,
    index: FaissIndex | None = None,
) -> list[dict[str, Any]]:
    """Vector search over the catalog. Returns [{"text","score","vehicle_id","extra"}]."""
    from truckde_shared.config import get_settings

    settings = get_settings()
    encoder = encoder or get_encoder(settings)
    index = index or FaissIndex.load(settings.faiss_index_path)
    return _retrieve(engine_factory, encoder, index, query, top_k)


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
    """Retrieve context, ask llm-service, fall back to extractive answer on error."""
    from truckde_shared.config import get_settings

    settings = get_settings()
    llm_service_url = llm_service_url or settings.llm_service_url
    encoder = encoder or get_encoder(settings)
    index = index or FaissIndex.load(settings.faiss_index_path)

    results = _retrieve(engine_factory, encoder, index, question, top_k)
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