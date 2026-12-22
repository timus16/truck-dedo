"""AI pitch generation: per-channel prompts with template fallback."""

from typing import Any

import httpx


class PitchGenerator:
    def __init__(self, settings, httpx_client=None) -> None:
        self.settings = settings
        self._client = httpx_client

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=60)
        return self._client

    async def generate_for_channels(
        self, vehicle, photos: list[dict], channels: list[str], target_phone: str | None = None
    ) -> list[dict]:
        results: list[dict] = []
        make = self._field(vehicle, "make")
        model = self._field(vehicle, "model")
        year = self._field(vehicle, "year")
        price = self._field(vehicle, "price_usd")
        condition = self._field(vehicle, "condition")
        location = self._field(vehicle, "location")
        description = self._field(vehicle, "description") or ""
        captions = "; ".join(p.get("caption", "") for p in (photos or [])) if photos else "none"
        price_str = f"${price}" if price is not None else "price on request"

        for channel in channels:
            prompt = (
                f"You are a truck sales rep. Vehicle: {make} {model} {year}, {price_str}, "
                f"{condition}, {location}. {description}. Photos: {captions}. "
                f"Write a {channel} sales pitch..."
            )
            body, fallback = await self._generate(prompt)
            if fallback:
                body = f"{make} {model} {year} - ${price}. {location}. Reply to buy."
            title = f"{make} {model} {year} - {channel} pitch"
            results.append({"channel": channel, "title": title, "body": body, "fallback": bool(fallback)})
        return results

    async def _generate(self, prompt: str) -> tuple[str, bool]:
        try:
            resp = await self.client.post(
                f"{self.settings.llm_service_url.rstrip('/')}/generate",
                json={
                    "prompt": prompt,
                    "system": "short sales copy, include price and call to action",
                    "max_tokens": 300,
                },
            )
            resp.raise_for_status()
            data = resp.json() if hasattr(resp, "json") else {}
            text = data.get("text") if isinstance(data, dict) else str(data)
            return text or "", False
        except Exception:  # noqa: BLE001 - fall back to deterministic sales copy on LLM failure
            return "", True

    @staticmethod
    def _field(obj: Any, name: str) -> Any:
        if isinstance(obj, dict):
            return obj.get(name)
        return getattr(obj, name, None)
