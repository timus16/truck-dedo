"""Tests for rag.app FastAPI endpoints using TestClient."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from truckde_shared.config import Settings

import rag.app as rag_app
from rag.app import app
from rag.embeddings import HashEncoder


class StubIndex:
    """Minimal index stand-in: app only uses .search() and .size."""

    def __init__(self) -> None:
        self.metadata: list[dict[str, Any]] = [
            {
                "vehicle_id": "v1",
                "text": "Volvo FH16 2021 | $145,000 | used | Rotterdam",
                "extra": {"make": "Volvo", "model": "FH16", "year": 2021},
            },
            {
                "vehicle_id": "v2",
                "text": "Isuzu NPR 2022 | $32,000 | new | Nairobi",
                "extra": {"make": "Isuzu", "model": "NPR", "year": 2022},
            },
        ]

    @property
    def size(self) -> int:
        return len(self.metadata)

    def search(self, query_vector, top_k: int = 5):
        results = []
        for meta in self.metadata[:top_k]:
            results.append(
                {
                    "text": meta["text"],
                    "score": 0.9,
                    "vehicle_id": meta["vehicle_id"],
                    "extra": meta["extra"],
                }
            )
        return results


@pytest.fixture()
def client():
    rag_app.app.state.index = StubIndex()
    rag_app.app.state.encoder = HashEncoder()
    rag_app.app.state.engine = None
    rag_app.app.state.index_path = None
    with TestClient(app) as c:
        yield c
    rag_app.app.state.index = None
    rag_app.app.state.encoder = None


def test_health(client) -> None:
    r = client.get("/health")
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "ok"
    assert data["service"] == "rag-service"
    assert data["index_ready"] is True


def test_metrics(client) -> None:
    r = client.get("/metrics")
    assert r.status_code == 200


def test_search_shape(client) -> None:
    r = client.post("/search", json={"query": "Volvo FH16", "top_k": 2})
    assert r.status_code == 200
    data = r.json()
    assert "results" in data
    assert len(data["results"]) == 2
    first = data["results"][0]
    assert set(first.keys()) == {"text", "score", "vehicle_id", "extra"}


def test_ask_shape(client, monkeypatch) -> None:
    monkeypatch.setattr(
        rag_app.rag_pipeline, "_call_llm", lambda url, prompt, max_tokens=300: "Volvo FH16 costs $145,000."
    )
    r = client.post("/ask", json={"question": "How much is the Volvo?", "top_k": 2})
    assert r.status_code == 200
    data = r.json()
    assert data["answer"] == "Volvo FH16 costs $145,000."
    assert isinstance(data["sources"], list)
    assert len(data["sources"]) == 2
    assert set(data["sources"][0].keys()) == {"vehicle_id", "text", "score"}


def test_search_503_when_no_index(client, monkeypatch, tmp_path) -> None:
    rag_app.app.state.index = None
    monkeypatch.setattr(
        rag_app, "get_settings",
        lambda: Settings(faiss_index_path=str(tmp_path / "missing")),
    )
    r = client.post("/search", json={"query": "Volvo"})
    assert r.status_code == 503
    assert "index not built" in r.json()["detail"]


def test_ingest_401_without_token(client, monkeypatch) -> None:
    monkeypatch.setattr(
        rag_app, "get_settings",
        lambda: Settings(ingest_token="secret123"),
    )
    r = client.post("/ingest")
    assert r.status_code == 401


def test_ingest_200_with_token(client, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(
        rag_app, "get_settings",
        lambda: Settings(ingest_token="secret123"),
    )
    monkeypatch.setattr(rag_app, "run_ingest", lambda url, path: 3)

    class FakeFaissIndex:
        @classmethod
        def load(cls, path):
            idx = FakeFaissIndex()
            idx.size = 3
            return idx

    monkeypatch.setattr(rag_app, "FaissIndex", FakeFaissIndex)
    rag_app.app.state.index_path = str(tmp_path / "idx")

    r = client.post("/ingest", headers={"X-Ingest-Token": "secret123"})
    assert r.status_code == 200
    data = r.json()
    assert data["documents"] == 3
    assert data["index_path"] == str(tmp_path / "idx")