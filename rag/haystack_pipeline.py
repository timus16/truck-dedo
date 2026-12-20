"""Haystack 2.x backend for rag-service (RAG_BACKEND=haystack).

Lazy/guarded haystack import: importing this module never requires haystack-ai.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from rag.index import FaissIndex

logger = logging.getLogger(__name__)


def _require_haystack():
    try:
        from haystack import component  # noqa: F401

        return True
    except ImportError as exc:
        raise RuntimeError("pip install haystack-ai") from exc


def build_haystack_pipeline(index: FaissIndex, llm_service_url: str, encoder=None):
    """Build a Haystack 2.x Pipeline: FaissRetriever -> LLMCaller.

    Returns (pipeline, FaissRetriever, LLMCaller) so callers can run components
    directly in tests without the full pipeline serialization.
    """
    _require_haystack()
    from haystack import Pipeline, component

    @component
    @component.output_types(documents=list[dict[str, Any]])
    class FaissRetriever:
        """Retrieves top_k documents from a FaissIndex using the query text."""

        def __init__(self, index: FaissIndex, encoder: Any = None, top_k: int = 5) -> None:
            self.index = index
            self.encoder = encoder
            self.top_k = top_k

        def run(self, query: str) -> dict[str, list[dict[str, Any]]]:
            from truckde_shared.config import get_settings

            from rag.embeddings import get_encoder

            enc = self.encoder or get_encoder(get_settings())
            if enc is None:
                raise RuntimeError(
                    "haystack requires a vector encoder (remote or local); "
                    "keyword mode is not supported by the haystack backend"
                )
            vector = enc.encode([query])
            docs = self.index.search(vector, top_k=self.top_k)
            return {"documents": docs}

    @component
    @component.output_types(replies=str, documents=list[dict[str, Any]])
    class LLMCaller:
        """Calls llm-service /generate with retrieved context."""

        def __init__(self, llm_service_url: str) -> None:
            self.llm_service_url = llm_service_url

        def run(
            self, query: str, documents: list[dict[str, Any]]
        ) -> dict[str, Any]:
            context = "\n\n".join(f"[{i + 1}] {d['text']}" for i, d in enumerate(documents))
            prompt = (
                "Answer the question about trucks/vehicles using ONLY the context. "
                "If the answer is not in context, say so.\n"
                f"Context:\n{context}\n"
                f"Question: {query}"
            )
            url = self.llm_service_url.rstrip("/") + "/generate"
            payload = {"prompt": prompt, "max_tokens": 300, "temperature": 0.2}
            try:
                with httpx.Client(timeout=60.0) as client:
                    response = client.post(url, json=payload)
                    response.raise_for_status()
                    answer = response.json().get("text", "")
            except Exception as exc:  # noqa: BLE001 - intentional: extractive fallback when llm-service is down
                logger.warning("llm-service failed (%s); extractive fallback", exc)
                answer = documents[0]["text"] if documents else "No context available."
            return {"replies": answer, "documents": documents}

    retriever = FaissRetriever(index=index, encoder=encoder)
    llm_caller = LLMCaller(llm_service_url=llm_service_url)

    pipeline = Pipeline()
    pipeline.add_component("retriever", retriever)
    pipeline.add_component("llm", llm_caller)
    pipeline.connect("retriever.documents", "llm.documents")
    return pipeline, retriever, llm_caller


def run_haystack_query(
    index: FaissIndex,
    question: str,
    llm_service_url: str,
    encoder: Any | None = None,
    top_k: int = 4,
) -> dict[str, Any]:
    """Run the Haystack pipeline and return {"answer", "sources"}."""
    _pipeline, retriever, llm_caller = build_haystack_pipeline(
        index=index, llm_service_url=llm_service_url, encoder=encoder
    )
    docs = retriever.run(query=question)["documents"][:top_k]
    result = llm_caller.run(query=question, documents=docs)
    sources = [
        {"vehicle_id": d.get("vehicle_id", ""), "text": d.get("text", ""), "score": d.get("score", 0.0)}
        for d in docs
    ]
    return {"answer": result["replies"], "sources": sources}