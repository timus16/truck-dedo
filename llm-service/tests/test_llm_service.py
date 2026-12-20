"""Tests for llm-service: stub determinism, vLLM success/fallback, factory."""

import asyncio

import httpx
import pytest
from app import backends as backends_module
from app.backends import StubBackend, VllmBackend, get_backend
from app.main import create_app
from fastapi.testclient import TestClient
from truckde_shared.config import Settings


class FakeResponse:
    """Minimal stand-in for httpx.Response."""

    def __init__(self, status_code: int = 200, payload: dict | None = None) -> None:
        self.status_code = status_code
        self._payload = payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise httpx.HTTPError(f"status {self.status_code}")

    def json(self) -> dict:
        if self._payload is None:
            raise ValueError("no json body")
        return self._payload


class FakeAsyncClient:
    """Minimal stand-in for httpx.AsyncClient; records every post()."""

    def __init__(self, response: FakeResponse | None = None, error: Exception | None = None) -> None:
        self._response = response
        self._error = error
        self.calls: list[dict] = []

    async def post(self, url: str, json: dict | None = None, **kwargs) -> FakeResponse:
        self.calls.append({"url": url, "json": json, "kwargs": kwargs})
        if self._error is not None:
            raise self._error
        assert self._response is not None
        return self._response

    async def aclose(self) -> None:
        pass


def _completion_payload(content: str = "Nemotron says hi.") -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


def _client_with_backend(backend) -> TestClient:
    app = create_app(Settings(llm_backend="stub"))
    app.state.backend = backend
    return TestClient(app)


def test_module_app_exists() -> None:
    from app.main import app as module_app

    assert module_app.state.backend is not None


def test_generate_stub_default() -> None:
    client = _client_with_backend(StubBackend())
    response = client.post("/generate", json={"prompt": "What is the price of a truck?"})
    assert response.status_code == 200
    data = response.json()
    assert data["text"].startswith("[stub]")
    assert data["backend"] == "stub"


@pytest.mark.parametrize(
    "prompt",
    [
        "What is the price of a used tipper?",
        "Do you offer loans for vehicle buyers?",
        "I want to sell my truck",
        "How do I buy trucks in a group?",
        "Where is the nearest truck location?",
        "hello there",
    ],
)
def test_stub_keyword_variety(prompt: str) -> None:
    client = _client_with_backend(StubBackend())
    data = client.post("/generate", json={"prompt": prompt}).json()
    assert data["text"]
    assert data["text"].startswith("[stub]")
    assert data["backend"] == "stub"


def test_stub_deterministic() -> None:
    backend = StubBackend()
    first = asyncio.run(backend.generate("price of truck?", None, 256, 0.7))
    second = asyncio.run(backend.generate("price of truck?", None, 256, 0.7))
    assert first == second
    assert first.text.startswith("[stub] ")
    assert first.backend == "stub"


def test_health_includes_backend() -> None:
    client = _client_with_backend(StubBackend())
    data = client.get("/health").json()
    assert data["status"] == "ok"
    assert data["service"] == "llm-service"
    assert data["backend"] == "stub"


def test_vllm_success(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeAsyncClient(response=FakeResponse(200, _completion_payload()))
    monkeypatch.setattr(backends_module.httpx, "AsyncClient", lambda *a, **k: fake)
    backend = VllmBackend(base_url="http://vllm.test/v1", model="test-model")
    client = _client_with_backend(backend)
    data = client.post(
        "/generate",
        json={"prompt": "hello", "system": "You are helpful.", "max_tokens": 64, "temperature": 0.2},
    ).json()
    assert data["text"] == "Nemotron says hi."
    assert data["backend"] == "vllm"
    call = fake.calls[0]
    assert call["url"] == "http://vllm.test/v1/chat/completions"
    assert call["json"]["model"] == "test-model"
    assert call["json"]["max_tokens"] == 64
    assert call["json"]["temperature"] == 0.2
    assert call["json"]["stream"] is False
    assert call["json"]["messages"] == [
        {"role": "system", "content": "You are helpful."},
        {"role": "user", "content": "hello"},
    ]


def test_vllm_connection_error_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeAsyncClient(error=httpx.ConnectError("connection refused"))
    monkeypatch.setattr(backends_module.httpx, "AsyncClient", lambda *a, **k: fake)
    backend = VllmBackend(base_url="http://vllm.test/v1", model="test-model")
    client = _client_with_backend(backend)
    data = client.post("/generate", json={"prompt": "price of truck"}).json()
    assert data["backend"] == "stub(fallback)"
    assert data["text"].startswith("[stub]")


def test_vllm_http_error_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeAsyncClient(response=FakeResponse(500))
    monkeypatch.setattr(backends_module.httpx, "AsyncClient", lambda *a, **k: fake)
    backend = VllmBackend(base_url="http://vllm.test/v1", model="test-model")
    client = _client_with_backend(backend)
    data = client.post("/generate", json={"prompt": "sell my truck"}).json()
    assert data["backend"] == "stub(fallback)"
    assert data["text"].startswith("[stub]")


def test_vllm_bad_shape_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeAsyncClient(response=FakeResponse(200, {"unexpected": True}))
    monkeypatch.setattr(backends_module.httpx, "AsyncClient", lambda *a, **k: fake)
    backend = VllmBackend(base_url="http://vllm.test/v1", model="test-model")
    client = _client_with_backend(backend)
    data = client.post("/generate", json={"prompt": "buy a truck"}).json()
    assert data["backend"] == "stub(fallback)"
    assert data["text"].startswith("[stub]")


def test_get_backend_factory_env_driven(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_BACKEND", "stub")
    assert isinstance(get_backend(Settings()), StubBackend)

    monkeypatch.setenv("LLM_BACKEND", "vllm")
    monkeypatch.setenv("VLLM_BASE_URL", "http://gpu-host:9000/v1")
    monkeypatch.setenv("VLLM_MODEL", "some/model")
    backend = get_backend(Settings())
    assert isinstance(backend, VllmBackend)
    assert backend.base_url == "http://gpu-host:9000/v1"
    assert backend.model == "some/model"


def test_get_backend_unknown_falls_back_to_stub(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_BACKEND", "gpt5")
    assert isinstance(get_backend(Settings()), StubBackend)