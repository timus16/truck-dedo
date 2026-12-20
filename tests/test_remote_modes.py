"""Integration tests for lightweight mode (remote NVIDIA NIM LLM + keyword RAG).

Proves, without any GPU/torch/faiss or network:
  * llm-service /generate resolves to "remote" and posts an OpenAI-compatible
    /chat/completions payload when LLM_API_KEY is set (falls back to stub(fallback) on error).
  * rag-service /search and /ask work in keyword mode with NO index and NO encoder
    (lexical retrieval), returning the documented result/ask schema.
  * rag-service /health reports embedding_mode and stays 200 without an index.

Heavy deps (faiss/torch) are never imported; the keyword path is pure httpx+sqlalchemy.
"""
from __future__ import annotations

import importlib
import sys
import uuid
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import ClassVar

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from truckde_shared.config import Settings
from truckde_shared.models import Vehicle, VehiclePhoto, create_all

REPO_ROOT = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------------- #
# llm-service remote backend (injected fake httpx client)
# --------------------------------------------------------------------------- #
class FakeAsyncResponse:
    def __init__(self, payload: dict, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def json(self) -> dict:
        return self._payload


class FakeAsyncClient:
    """Async httpx stand-in recording the last /chat/completions request."""

    calls: ClassVar[list[dict]] = []

    def __init__(self, *args, **kwargs) -> None:
        pass

    async def post(self, url, json=None, headers=None, **kwargs) -> FakeAsyncResponse:
        FakeAsyncClient.calls.append({"url": url, "json": json, "headers": headers})
        return FakeAsyncResponse({"choices": [{"message": {"role": "assistant", "content": "remote answer"}}]})

    async def aclose(self) -> None:
        pass


@pytest.fixture()
def llm_remote_module():
    """Import llm-service app.main (top-level ``app``) and its backends module."""
    service = str(REPO_ROOT / "llm-service")
    while service in sys.path:
        sys.path.remove(service)
    sys.path.insert(0, service)
    for name in [n for n in sys.modules if n == "app" or n.startswith("app.")]:
        del sys.modules[name]
    main = importlib.import_module("app.main")
    backends = importlib.import_module("app.backends")
    yield main, backends
    for name in [n for n in sys.modules if n == "app" or n.startswith("app.")]:
        del sys.modules[name]


def test_llm_generate_remote_posts_chat_completions(llm_remote_module) -> None:
    main, backends = llm_remote_module
    FakeAsyncClient.calls = []
    settings = Settings(
        llm_backend="remote",
        llm_api_key="test-key",
        llm_base_url="https://llm.example.test/v1",
        llm_model="test-model",
    )
    app = main.create_app(settings)
    app.state.backend = backends.OpenAICompatibleBackend(
        base_url="https://llm.example.test/v1",
        api_key="test-key",
        model="test-model",
        client=FakeAsyncClient(),
        backoff=0,
    )
    with TestClient(app) as client:
        resp = client.post("/generate", json={"prompt": "price of a Volvo", "max_tokens": 32})
    assert resp.status_code == 200
    body = resp.json()
    assert body["backend"] == "remote"
    assert body["text"] == "remote answer"
    assert len(FakeAsyncClient.calls) == 1
    call = FakeAsyncClient.calls[0]
    assert call["url"] == "https://llm.example.test/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer test-key"
    assert call["json"]["model"] == "test-model"
    assert call["json"]["max_tokens"] == 32
    assert call["json"]["messages"][-1] == {"role": "user", "content": "price of a Volvo"}


# --------------------------------------------------------------------------- #
# rag-service keyword mode (no index, no encoder/torch/faiss)
# --------------------------------------------------------------------------- #
def _seed_keyword_engine():
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    create_all(eng)
    with Session(eng) as session:
        volvo = Vehicle(
            id=uuid.UUID("b2000000-0000-4000-8000-000000000001"),
            make="Volvo",
            model="FH16",
            year=2021,
            price_usd=Decimal("145000.00"),
            condition="used",
            transmission="automated manual",
            fuel="diesel",
            location="Rotterdam, Netherlands",
            description="Flagship FH16 750, full service history.",
            status="available",
        )
        session.add(volvo)
        session.add(
            VehiclePhoto(
                vehicle_id=volvo.id,
                url="https://example.com/1a.jpg",
                caption="Volvo FH16 front view",
                sort_order=0,
                is_primary=True,
            )
        )
        session.commit()
    return eng


class _FakeResponse:
    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        pass

    def json(self) -> dict:
        return self._payload


class _FakeSyncClient:
    calls: ClassVar[list[dict]] = []

    def __init__(self, *args, **kwargs) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args) -> bool:
        return False

    def post(self, url, json=None, **kwargs):
        _FakeSyncClient.calls.append({"url": url, "json": json})
        return _FakeResponse({"text": "The Volvo FH16 costs $145,000.", "backend": "remote"})


class _FakeHTTPX:
    Client = _FakeSyncClient


@pytest.fixture()
def rag_keyword_client(monkeypatch) -> Iterator[TestClient]:
    """rag-service in keyword mode: no index, no encoder, seeded engine."""
    import rag.app as rag_app
    import rag.pipeline as rag_pipeline

    FakeAsyncClient.calls = []
    _FakeSyncClient.calls = []
    rag_app.app.state.index = None
    rag_app.app.state.engine = _seed_keyword_engine()
    rag_app.app.state.encoder = None
    rag_app.app.state.index_path = None
    monkeypatch.setattr(rag_app, "get_settings", lambda: Settings(embedding_backend="keyword"))
    monkeypatch.setattr(rag_pipeline, "httpx", _FakeHTTPX)
    with TestClient(rag_app.app) as client:
        yield client
    rag_app.app.state.index = None
    rag_app.app.state.engine = None
    rag_app.app.state.encoder = None


def test_rag_search_keyword_no_index(rag_keyword_client) -> None:
    resp = rag_keyword_client.post("/search", json={"query": "Volvo FH16", "top_k": 3})
    assert resp.status_code == 200
    body = resp.json()
    assert "results" in body
    assert len(body["results"]) >= 1
    first = body["results"][0]
    assert set(first.keys()) == {"text", "score", "vehicle_id", "extra"}
    assert isinstance(first["score"], float)
    assert "Volvo" in first["text"]


def test_rag_ask_keyword_no_index_with_mocked_llm(rag_keyword_client, monkeypatch) -> None:

    _FakeSyncClient.calls = []
    resp = rag_keyword_client.post(
        "/ask", json={"question": "How much is the Volvo FH16?", "top_k": 3}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["answer"] == "The Volvo FH16 costs $145,000."
    assert len(body["sources"]) >= 1
    assert set(body["sources"][0].keys()) == {"vehicle_id", "text", "score"}
    # the llm /generate call received retrieved context
    assert len(_FakeSyncClient.calls) == 1
    assert "Context:" in _FakeSyncClient.calls[0]["json"]["prompt"]
    assert "Question: How much is the Volvo FH16?" in _FakeSyncClient.calls[0]["json"]["prompt"]


def test_rag_health_reports_embedding_mode_without_index(rag_keyword_client) -> None:
    resp = rag_keyword_client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["service"] == "rag-service"
    assert body["embedding_mode"] == "keyword"
    assert body["index_ready"] is False


def test_rag_search_vector_mode_still_503_without_index(rag_keyword_client, monkeypatch) -> None:
    import rag.app as rag_app

    monkeypatch.setattr(
        rag_app,
        "get_settings",
        lambda: Settings(
            embedding_backend="remote", embeddings_api_key="k", faiss_index_path="/nonexistent"
        ),
    )
    rag_keyword_client.app.state.index = None
    resp = rag_keyword_client.post("/search", json={"query": "Volvo"})
    assert resp.status_code == 503
    assert "index not built" in resp.json()["detail"]