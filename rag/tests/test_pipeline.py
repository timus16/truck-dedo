"""Tests for rag.pipeline: search ranking, ask prompt/LLM call, fallback."""

from __future__ import annotations

from typing import ClassVar

import numpy as np
import pytest
from truckde_shared.db import session_scope

from rag import pipeline as rag_pipeline
from rag.embeddings import HashEncoder
from rag.ingest import build_documents, vehicle_document


class NumpyIndex:
    """Pure-numpy stand-in for FaissIndex (Inner Product over normalized vecs)."""

    def __init__(self) -> None:
        self.vectors: np.ndarray | None = None
        self.metadata: list = []

    @property
    def size(self) -> int:
        return len(self.metadata)

    def build(self, vectors: np.ndarray, metadata: list) -> NumpyIndex:
        self.vectors = np.ascontiguousarray(vectors, dtype=np.float32)
        self.metadata = metadata
        return self

    def search(self, query_vector, top_k: int = 5):
        q = np.asarray(query_vector, dtype=np.float32).reshape(1, -1)
        scores = (self.vectors @ q.T).reshape(-1)
        order = np.argsort(-scores)[:top_k]
        return [
            {
                "text": self.metadata[int(i)]["text"],
                "score": float(scores[int(i)]),
                "vehicle_id": self.metadata[int(i)]["vehicle_id"],
                "extra": self.metadata[int(i)]["extra"],
            }
            for i in order
        ]


@pytest.fixture()
def built_index(engine):
    with session_scope(engine) as session:
        docs = build_documents(session)
    enc = HashEncoder()
    vectors = enc.encode([d["text"] for d in docs])
    return NumpyIndex().build(vectors, docs)


def test_search_ranks_exact_make_first(engine, built_index) -> None:
    results = rag_pipeline.search(
        lambda: session_scope(engine),
        "Volvo FH16",
        top_k=3,
        encoder=HashEncoder(),
        index=built_index,
    )
    assert len(results) == 3
    assert "Volvo" in results[0]["text"]
    assert results[0]["score"] >= results[1]["score"]
    assert set(results[0].keys()) == {"text", "score", "vehicle_id", "extra"}


def test_build_documents_from_db(engine) -> None:
    with session_scope(engine) as session:
        docs = build_documents(session)
    assert len(docs) == 3
    volvo = next(d for d in docs if d["extra"]["make"] == "Volvo")
    assert "Volvo FH16 2021" in volvo["text"]
    assert "$145,000" in volvo["text"]
    assert "Photos: Volvo FH16 front view; FH16 cabin interior." in volvo["text"]
    assert volvo["extra"]["year"] == 2021
    assert volvo["extra"]["status"] == "available"


class FakeResponse:
    def __init__(self, payload) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        pass

    def json(self):
        return self._payload


class FakeClient:
    calls: ClassVar[list] = []
    fail: ClassVar[bool] = False

    def __init__(self, *args, **kwargs) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args) -> bool:
        return False

    def post(self, url, json):
        FakeClient.calls.append((url, json))
        if FakeClient.fail:
            raise RuntimeError("llm-service down")
        return FakeResponse({"text": "The Volvo FH16 costs $145,000.", "backend": "stub"})


class FakeHTTPX:
    Client = FakeClient


@pytest.fixture(autouse=True)
def _reset_fake_client():
    FakeClient.calls = []
    FakeClient.fail = False
    yield
    FakeClient.calls = []
    FakeClient.fail = False


def test_ask_prompt_contains_context_and_calls_llm(engine, built_index, monkeypatch) -> None:
    monkeypatch.setattr(rag_pipeline, "httpx", FakeHTTPX)
    result = rag_pipeline.ask(
        lambda: session_scope(engine),
        "How much is the Volvo FH16?",
        top_k=2,
        llm_service_url="http://llm-test:8000",
        encoder=HashEncoder(),
        index=built_index,
    )
    assert result["answer"] == "The Volvo FH16 costs $145,000."
    assert len(result["sources"]) == 2
    assert set(result["sources"][0].keys()) == {"vehicle_id", "text", "score"}

    assert len(FakeClient.calls) == 1
    url, payload = FakeClient.calls[0]
    assert url == "http://llm-test:8000/generate"
    assert "Context:" in payload["prompt"]
    assert "Volvo FH16 2021" in payload["prompt"]
    assert "Question: How much is the Volvo FH16?" in payload["prompt"]
    assert payload["max_tokens"] == 300


def test_ask_llm_error_extractive_fallback(engine, built_index, monkeypatch) -> None:
    monkeypatch.setattr(rag_pipeline, "httpx", FakeHTTPX)
    FakeClient.fail = True
    result = rag_pipeline.ask(
        lambda: session_scope(engine),
        "Volvo trucks?",
        top_k=2,
        llm_service_url="http://llm-test:8000",
        encoder=HashEncoder(),
        index=built_index,
    )
    assert "Volvo" in result["answer"]
    assert result["answer"] == built_index.metadata[0]["text"] or result["answer"].endswith("...")
    assert len(result["sources"]) == 2


def test_vehicle_document_shape() -> None:
    class V:
        make = "Tata"; model = "LPT 1613"; year = 2018
        price_usd = None; condition = "used"
        transmission = None; fuel = None; location = None
        description = None

    text = vehicle_document(V(), ["LPT tipper"])
    assert text == "Tata LPT 1613 2018 | $0 | used | unknown transmission | unknown fuel | unknown location. Photos: LPT tipper."