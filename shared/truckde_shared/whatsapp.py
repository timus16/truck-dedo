"""WhatsApp Cloud API client with dry-run support."""

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)

GRAPH_BASE = "https://graph.facebook.com"


class WhatsAppError(Exception):
    """Raised when the WhatsApp Cloud API returns an error."""


class WhatsAppClient:
    def __init__(
        self,
        token: str,
        phone_number_id: str,
        graph_version: str = "v21.0",
    ) -> None:
        self.token = token
        self.phone_number_id = phone_number_id
        self.graph_version = graph_version

    @property
    def dry_run(self) -> bool:
        return not self.token

    def _url(self) -> str:
        return f"{GRAPH_BASE}/{self.graph_version}/{self.phone_number_id}/messages"

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            with httpx.Client(timeout=15) as client:
                resp = client.post(
                    self._url(),
                    headers={"Authorization": f"Bearer {self.token}"},
                    json=payload,
                )
        except httpx.HTTPError as exc:
            raise WhatsAppError(f"WhatsApp API request failed: {exc}") from exc
        if resp.status_code >= 400:
            raise WhatsAppError(
                f"WhatsApp API error {resp.status_code}: {resp.text}"
            )
        try:
            return resp.json()
        except ValueError:
            return {"raw": resp.text}

    def send_text(self, to: str, body: str) -> dict[str, Any]:
        if self.dry_run:
            logger.info("WhatsApp dry-run send_text to=%s body=%r", to, body)
            return {"dry_run": True, "to": to}
        payload = {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "text",
            "text": {"body": body},
        }
        return self._post(payload)

    def send_image(
        self, to: str, url: str, caption: str | None = None
    ) -> dict[str, Any]:
        if self.dry_run:
            logger.info("WhatsApp dry-run send_image to=%s url=%s", to, url)
            return {"dry_run": True, "to": to}
        image: dict[str, Any] = {"link": url}
        if caption:
            image["caption"] = caption
        payload = {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "image",
            "image": image,
        }
        return self._post(payload)
