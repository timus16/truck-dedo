"""LLM backends for llm-service.

Backends:
  * StubBackend - deterministic, dependency-free replies ("[stub] " prefix).
  * OpenAICompatibleBackend - OpenAI-compatible /chat/completions client used
    for the remote endpoint (default NVIDIA NIM / OpenAI) and for local vLLM.
    Retries once on 429/5xx/connect/timeout with a short backoff, then falls
    back to the stub and reports ``stub(fallback)``.
  * VllmBackend - subclass of OpenAICompatibleBackend for local vLLM (name "vllm").

get_backend(settings) implements the resolution policy:
  stub  -> StubBackend
  vllm  -> VllmBackend (local GPU, no auth)
  remote-> OpenAICompatibleBackend when LLM_API_KEY set, else StubBackend (warn)
  auto  -> OpenAICompatibleBackend when LLM_API_KEY set, else StubBackend (hint)
  any other value -> StubBackend (warn)
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Protocol

import httpx
from truckde_shared.config import Settings

logger = logging.getLogger(__name__)

STUB_MARKER = "[stub] "
HTTP_TIMEOUT = 60.0
RETRY_BACKOFF_SECONDS = 1.0


@dataclass(frozen=True)
class GenerateResult:
    """Outcome of a generation request: the text plus which backend produced it."""

    text: str
    backend: str


class Backend(Protocol):
    """Interface implemented by every llm-service backend."""

    name: str

    async def generate(
        self,
        prompt: str,
        system: str | None,
        max_tokens: int,
        temperature: float,
    ) -> GenerateResult:
        """Generate a reply for ``prompt``."""
        ...


class StubBackend:
    """Deterministic, dependency-free backend used when no GPU/LLM is available.

    Inspects the prompt for marketplace keywords (truck, vehicle, price, loan,
    sell, buy, group, location) and returns a templated, helpful answer. Every
    reply starts with ``[stub] `` so callers can detect stub mode. The output
    is pure Python, contains no randomness, and is stable across calls.
    ``max_tokens`` and ``temperature`` are intentionally ignored.
    """

    name = "stub"

    _TOPICS: tuple[tuple[str, str], ...] = (
        ("price", "Price: every listing shows the seller's asking price; ask \"price of <model>\" for details."),
        ("loan", "Loans: financing is arranged between buyer and seller; ask about loan options for your budget."),
        ("sell", "Selling: post your truck with photos, mileage and asking price; verified buyers review it within 24h."),
        ("buy", "Buying: browse listed trucks, filter by make, year and price, then message the seller directly."),
        ("truck", "Trucks: the marketplace covers tippers, tankers, flatbeds and box trucks from verified sellers."),
        ("vehicle", "Vehicles: all vehicle categories (trucks, trailers, parts) are searchable in the catalog."),
        ("group", "Groups: join dealer or buyer groups to broadcast a listing to a targeted audience."),
        ("location", "Location: listings carry city and state; share your location to see trucks near you."),
    )

    async def generate(
        self,
        prompt: str,
        system: str | None,
        max_tokens: int,
        temperature: float,
    ) -> GenerateResult:
        """Return a deterministic templated reply for the given prompt."""
        lowered = prompt.lower()
        hits = [answer for keyword, answer in self._TOPICS if keyword in lowered]
        question = prompt.strip()
        if len(question) > 160:
            question = question[:157] + "..."
        lines = [
            STUB_MARKER + "Truck Dede is running in deterministic stub mode (no LLM configured).",
            f'You asked: "{question}"',
        ]
        if hits:
            lines.extend(f"- {hit}" for hit in hits[:3])
        else:
            lines.append(
                "- Ask about trucks, vehicles, prices, loans, buying, selling, groups or locations."
            )
        if system:
            note = system.strip()
            if len(note) > 100:
                note = note[:97] + "..."
            lines.append(f"System context noted: {note}")
        lines.append(
            "Tip: set LLM_API_KEY for NVIDIA Nemotron-4-3B-Instruct, or "
            "LLM_BACKEND=vllm + VLLM_BASE_URL on a GPU host, for real generation."
        )
        return GenerateResult(text="\n".join(lines), backend=self.name)


class OpenAICompatibleBackend:
    """OpenAI-compatible chat-completions backend (NIM, OpenAI, vLLM, TGI, proxy).

    Posts to ``{base_url}/chat/completions`` with a 60s timeout and an optional
    ``Authorization: Bearer <api_key>`` header (omitted when the key is empty).
    Retries once on 429/5xx/ConnectError/Timeout with ``backoff`` seconds
    between attempts, then falls back to :class:`StubBackend` reporting
    ``stub(fallback)`` so the service never hard-fails.
    """

    name = "remote"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = HTTP_TIMEOUT,
        client: httpx.AsyncClient | None = None,
        backoff: float | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key or ""
        self.model = model
        self.timeout = timeout
        self._client = client
        self._fallback = StubBackend()
        self._backoff = RETRY_BACKOFF_SECONDS if backoff is None else backoff

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def _chat_completion(
        self,
        messages: list[dict[str, str]],
        max_tokens: int,
        temperature: float,
    ) -> str:
        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        url = f"{self.base_url}/chat/completions"
        client = self._client
        owns_client = client is None
        if owns_client:
            client = httpx.AsyncClient(timeout=self.timeout)
        try:
            response = await client.post(url, json=payload, headers=self._headers())
            if response.status_code >= 400:
                raise httpx.HTTPStatusError(
                    f"HTTP {response.status_code}",
                    request=httpx.Request("POST", url),
                    response=httpx.Response(response.status_code),
                )
            data = response.json()
            content = data["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                raise TypeError("chat completion content is not a string")
            return content
        finally:
            if owns_client:
                await client.aclose()

    async def generate(
        self,
        prompt: str,
        system: str | None,
        max_tokens: int,
        temperature: float,
    ) -> GenerateResult:
        """Call the endpoint with one retry on transient errors, then stub fallback."""
        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                text = await self._chat_completion(messages, max_tokens, temperature)
                return GenerateResult(text=text, backend=self.name)
            except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
                last_exc = exc
                if not _is_retryable(exc) or attempt >= 1:
                    break
                logger.warning(
                    "LLM call failed (%s); retrying in %.1fs", exc, self._backoff
                )
                await asyncio.sleep(self._backoff)
        logger.warning("LLM backend %s failed (%s); falling back to stub", self.name, last_exc)
        fallback = await self._fallback.generate(prompt, system, max_tokens, temperature)
        return GenerateResult(text=fallback.text, backend="stub(fallback)")


class VllmBackend(OpenAICompatibleBackend):
    """Local vLLM (or any OpenAI-compatible endpoint) backend.

    Thin subclass naming the backend "vllm"; talks to the same
    ``/chat/completions`` protocol with no auth by default.
    """

    name = "vllm"

    def __init__(
        self,
        base_url: str,
        model: str,
        timeout: float = HTTP_TIMEOUT,
        client: httpx.AsyncClient | None = None,
        backoff: float | None = None,
    ) -> None:
        super().__init__(
            base_url=base_url,
            api_key="",
            model=model,
            timeout=timeout,
            client=client,
            backoff=backoff,
        )


def _is_retryable(exc: Exception) -> bool:
    if isinstance(exc, httpx.ConnectError):
        return True
    if isinstance(exc, httpx.TimeoutException):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return status == 429 or 500 <= status < 600
    return False


def resolve_llm_backend_name(settings: Settings) -> str:
    """Return the EFFECTIVE backend name: "remote", "vllm", or "stub"."""
    selected = (settings.llm_backend or "auto").strip().lower()
    if selected == "vllm":
        return "vllm"
    if selected == "stub":
        return "stub"
    if selected in ("remote", "auto"):
        return "remote" if settings.llm_api_key else "stub"
    logger.warning("Unknown LLM_BACKEND %r; using stub", settings.llm_backend)
    return "stub"


def get_backend(settings: Settings) -> Backend:
    """Build the backend selected by ``settings.llm_backend``.

    Resolution (see module docstring): remote when a key is present, vLLM when
    explicitly selected, stub otherwise (including missing keys / unknown
    values) so the stack always stays functional.
    """
    selected = (settings.llm_backend or "auto").strip().lower()
    if selected == "vllm":
        return VllmBackend(
            base_url=settings.vllm_base_url, model=settings.vllm_model
        )
    if selected == "stub":
        return StubBackend()
    if selected in ("remote", "auto"):
        if settings.llm_api_key:
            return OpenAICompatibleBackend(
                base_url=settings.llm_base_url,
                api_key=settings.llm_api_key,
                model=settings.llm_model,
            )
        if selected == "remote":
            logger.warning(
                "LLM_BACKEND=remote but LLM_API_KEY is empty; using stub replies"
            )
        else:
            logger.info(
                "LLM_API_KEY not set - using stub replies; "
                "set LLM_API_KEY for NVIDIA Nemotron-4-3B-Instruct"
            )
        return StubBackend()
    logger.warning("Unknown LLM_BACKEND %r; using stub", settings.llm_backend)
    return StubBackend()