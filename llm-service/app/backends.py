"""LLM backends for llm-service: a deterministic stub and an OpenAI-compatible vLLM client."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import httpx
from truckde_shared.config import Settings

logger = logging.getLogger(__name__)

STUB_MARKER = "[stub] "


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
            STUB_MARKER
            + "Truck Dede is running in deterministic stub mode (no LLM configured).",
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
            "Tip: on a GPU host set LLM_BACKEND=vllm and VLLM_BASE_URL for full generative answers."
        )
        return GenerateResult(text="\n".join(lines), backend=self.name)


class VllmBackend:
    """OpenAI-compatible chat-completions backend (vLLM, TGI, or any proxy).

    Posts to ``{base_url}/chat/completions`` with a 60s timeout. On ANY error
    (connection, timeout, non-2xx status, malformed response) it logs a warning
    and falls back to :class:`StubBackend`, reporting backend ``stub(fallback)``.
    """

    name = "vllm"

    def __init__(
        self,
        base_url: str,
        model: str,
        timeout: float = 60.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self._client = client
        self._fallback = StubBackend()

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
        client = self._client
        owns_client = client is None
        if owns_client:
            client = httpx.AsyncClient(timeout=self.timeout)
        try:
            response = await client.post(
                f"{self.base_url}/chat/completions", json=payload
            )
            response.raise_for_status()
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
        """Call the OpenAI-compatible endpoint; fall back to the stub on error."""
        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        try:
            text = await self._chat_completion(messages, max_tokens, temperature)
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
            logger.warning("vLLM backend failed (%s); falling back to stub", exc)
            fallback = await self._fallback.generate(
                prompt, system, max_tokens, temperature
            )
            return GenerateResult(text=fallback.text, backend="stub(fallback)")
        return GenerateResult(text=text, backend=self.name)


def get_backend(settings: Settings) -> Backend:
    """Build the backend selected by ``settings.llm_backend`` ("stub" or "vllm").

    Unknown values log a warning and resolve to the stub so the stack always
    stays functional.
    """
    selected = (settings.llm_backend or "stub").strip().lower()
    if selected == "vllm":
        return VllmBackend(
            base_url=settings.vllm_base_url, model=settings.vllm_model
        )
    if selected != "stub":
        logger.warning("Unknown LLM_BACKEND %r; using stub", settings.llm_backend)
    return StubBackend()