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

# --- lightweight mode: remote OpenAI-compatible (NIM) backend ---

from app.backends import OpenAICompatibleBackend


class SeqResponse:
    """Minimal httpx.Response stand-in carrying a status code and JSON body."""

    def __init__(self, status_code: int = 200, payload: dict | None = None) -> None:
        self.status_code = status_code
        self._payload = payload if payload is not None else {
            "choices": [{"message": {"role": "assistant", "content": "ok"}}]
        }

    def json(self) -> dict:
        return self._payload


class SequenceClient:
    """Returns queued responses/errors on successive post() calls (repeats last)."""

    def __init__(self, items: list) -> None:
        self.items = list(items)
        self.last = items[-1] if items else None
        self.calls: list[dict] = []

    async def post(self, url: str, json: dict | None = None, headers=None, **kwargs) -> SeqResponse:
        self.calls.append({"url": url, "json": json, "headers": headers})
        if self.items:
            item = self.items.pop(0)
            self.last = item
        else:
            item = self.last
        if isinstance(item, Exception):
            raise item
        return item

    async def aclose(self) -> None:
        pass


def _remote_client(backend) -> TestClient:
    app = create_app(Settings(llm_backend="remote", llm_api_key="test-key"))
    app.state.backend = backend
    return TestClient(app)


def test_remote_success_posts_openai_compatible_payload() -> None:
    fake = SequenceClient([SeqResponse(200, {"choices": [{"message": {"content": "NIM says hi."}}]})])
    backend = OpenAICompatibleBackend(
        base_url="https://integrate.api.nvidia.com/v1",
        api_key="test-key",
        model="nvidia/nemotron-4-3b-instruct",
        client=fake,
        backoff=0,
    )
    data = _remote_client(backend).post(
        "/generate", json={"prompt": "hello", "max_tokens": 32, "temperature": 0.3}
    ).json()
    assert data["backend"] == "remote"
    assert data["text"] == "NIM says hi."
    call = fake.calls[0]
    assert call["url"] == "https://integrate.api.nvidia.com/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer test-key"
    assert call["json"]["model"] == "nvidia/nemotron-4-3b-instruct"
    assert call["json"]["max_tokens"] == 32
    assert call["json"]["temperature"] == 0.3
    assert call["json"]["messages"] == [{"role": "user", "content": "hello"}]


def test_remote_429_then_200_retries_once() -> None:
    fake = SequenceClient([
        SeqResponse(429, {"error": {"message": "rate limited"}}),
        SeqResponse(200, {"choices": [{"message": {"content": "after retry"}}]}),
    ])
    backend = OpenAICompatibleBackend(
        base_url="https://integrate.api.nvidia.com/v1",
        api_key="k",
        model="m",
        client=fake,
        backoff=0,
    )
    data = _remote_client(backend).post("/generate", json={"prompt": "hello"}).json()
    assert data["backend"] == "remote"
    assert data["text"] == "after retry"
    assert len(fake.calls) == 2


def test_remote_500_falls_back_to_stub() -> None:
    fake = SequenceClient([SeqResponse(500, {"error": "boom"})])
    backend = OpenAICompatibleBackend(
        base_url="https://integrate.api.nvidia.com/v1",
        api_key="k",
        model="m",
        client=fake,
        backoff=0,
    )
    data = _remote_client(backend).post("/generate", json={"prompt": "sell my truck"}).json()
    assert data["backend"] == "stub(fallback)"
    assert data["text"].startswith("[stub]")


def test_remote_401_does_not_retry_and_falls_back() -> None:
    fake = SequenceClient([SeqResponse(401, {"error": "unauthorized"})])
    backend = OpenAICompatibleBackend(
        base_url="https://integrate.api.nvidia.com/v1",
        api_key="bad",
        model="m",
        client=fake,
        backoff=0,
    )
    data = _remote_client(backend).post("/generate", json={"prompt": "hello"}).json()
    assert data["backend"] == "stub(fallback)"
    assert len(fake.calls) == 1  # 401 is not retryable


def test_get_backend_auto_requires_key() -> None:
    assert isinstance(get_backend(Settings(llm_backend="auto", llm_api_key="")), StubBackend)
    backend = get_backend(Settings(llm_backend="auto", llm_api_key="k"))
    assert isinstance(backend, OpenAICompatibleBackend)
    assert backend.name == "remote"


def test_get_backend_remote_requires_key() -> None:
    assert isinstance(get_backend(Settings(llm_backend="remote", llm_api_key="")), StubBackend)
    assert isinstance(get_backend(Settings(llm_backend="remote", llm_api_key="k")), OpenAICompatibleBackend)


def test_health_reports_effective_remote_backend() -> None:
    backend = OpenAICompatibleBackend(
        base_url="https://integrate.api.nvidia.com/v1",
        api_key="k",
        model="m",
        client=SequenceClient([SeqResponse(200, {"choices": [{"message": {"content": "hi"}}]})]),
        backoff=0,
    )
    app = create_app(Settings(llm_backend="auto", llm_api_key="k"))
    app.state.backend = backend
    data = TestClient(app).get("/health").json()
    assert data["backend"] == "remote"
