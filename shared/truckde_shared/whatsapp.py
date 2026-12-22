"""WhatsApp Cloud API client with rich media, template, and dry-run support."""

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)

GRAPH_BASE = "https://graph.facebook.com"
MAX_TEXT_LENGTH = 4096


class WhatsAppError(Exception):
    """Raised when the WhatsApp Cloud API returns an error."""


def _mask_phone(phone: str) -> str:
    if len(phone) <= 4:
        return "***"
    return f"***{phone[-4:]}"


class WhatsAppClient:
    def __init__(
        self,
        token: str,
        phone_number_id: str,
        graph_version: str = "v23.0",
        timeout: float = 15.0,
    ) -> None:
        self.token = token
        self.phone_number_id = phone_number_id
        self.graph_version = graph_version
        self.timeout = timeout

    @staticmethod
    def _recipient_fields(to: str, bsuid: bool = False) -> dict[str, str]:
        """Support phone number (`to`) or Meta Business-Scoped User ID (`recipient`)."""
        if bsuid or (to and not any(ch.isdigit() for ch in to[:4]) and "." in to):
            return {"messaging_product": "whatsapp", "recipient_type": "individual", "recipient": to}
        return {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to}

    @property
    def dry_run(self) -> bool:
        return not (self.token and self.phone_number_id)

    def _url(self, suffix: str = "messages") -> str:
        return f"{GRAPH_BASE}/{self.graph_version}/{self.phone_number_id}/{suffix}"

    def _post(self, payload: dict[str, Any], retries: int = 1) -> dict[str, Any]:
        last_exc: Exception | None = None
        for attempt in range(retries + 1):
            try:
                with httpx.Client(timeout=self.timeout) as client:
                    resp = client.post(
                        self._url("messages"),
                        headers={"Authorization": f"Bearer {self.token}"},
                        json=payload,
                    )
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt < retries:
                    continue
                raise WhatsAppError(f"WhatsApp API request failed: {exc}") from exc
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries:
                continue
            if resp.status_code >= 400:
                raise WhatsAppError(
                    f"WhatsApp API error {resp.status_code}: {resp.text[:300]}"
                )
            try:
                return resp.json()
            except ValueError:
                return {"raw": resp.text}
        raise WhatsAppError(f"WhatsApp API request failed: {last_exc}")

    def send_text(
        self, to: str, body: str, preview_url: bool = False, bsuid: bool = False
    ) -> dict[str, Any]:
        text_body = (body or "")[:MAX_TEXT_LENGTH]
        if self.dry_run:
            logger.info(
                "WhatsApp dry-run send_text to=%s len=%d", _mask_phone(to), len(text_body)
            )
            return {"dry_run": True, "to": to}
        payload = {
            **self._recipient_fields(to, bsuid=bsuid),
            "type": "text",
            "text": {"body": text_body, "preview_url": preview_url},
        }
        return self._post(payload)

    def send_image(
        self,
        to: str,
        url: str,
        caption: str | None = None,
        media_id: str | None = None,
        bsuid: bool = False,
    ) -> dict[str, Any]:
        if self.dry_run:
            logger.info("WhatsApp dry-run send_image to=%s", _mask_phone(to))
            return {"dry_run": True, "to": to}
        image: dict[str, Any] = {"id": media_id} if media_id else {"link": url}
        if caption:
            image["caption"] = caption[:1024]
        payload = {
            **self._recipient_fields(to, bsuid=bsuid),
            "type": "image",
            "image": image,
        }
        return self._post(payload)

    def send_video(
        self, to: str, url: str, caption: str | None = None, media_id: str | None = None
    ) -> dict[str, Any]:
        if self.dry_run:
            logger.info("WhatsApp dry-run send_video to=%s", _mask_phone(to))
            return {"dry_run": True, "to": to, "type": "video"}
        video: dict[str, Any] = {"id": media_id} if media_id else {"link": url}
        if caption:
            video["caption"] = caption[:1024]
        payload = {
            **self._recipient_fields(to),
            "type": "video",
            "video": video,
        }
        return self._post(payload)

    def send_document(
        self,
        to: str,
        url: str,
        filename: str = "brochure.pdf",
        caption: str | None = None,
    ) -> dict[str, Any]:
        if self.dry_run:
            logger.info("WhatsApp dry-run send_document to=%s file=%s", _mask_phone(to), filename)
            return {"dry_run": True, "to": to, "type": "document"}
        document: dict[str, Any] = {"link": url, "filename": filename[:120]}
        if caption:
            document["caption"] = caption[:1024]
        payload = {
            **self._recipient_fields(to),
            "type": "document",
            "document": document,
        }
        return self._post(payload)

    def send_interactive_buttons(
        self, to: str, body: str, buttons: list[tuple[str, str]]
    ) -> dict[str, Any]:
        """Send up to 3 quick-reply buttons: [(button_id, title), ...]."""
        trimmed = buttons[:3]
        if self.dry_run:
            logger.info(
                "WhatsApp dry-run send_interactive_buttons to=%s count=%d",
                _mask_phone(to),
                len(trimmed),
            )
            return {"dry_run": True, "to": to, "type": "interactive"}
        payload = {
            **self._recipient_fields(to),
            "type": "interactive",
            "interactive": {
                "type": "button",
                "body": {"text": (body or "")[:1024]},
                "action": {
                    "buttons": [
                        {"type": "reply", "reply": {"id": bid[:256], "title": title[:20]}}
                        for bid, title in trimmed
                    ]
                },
            },
        }
        return self._post(payload)

    def send_template(
        self,
        to: str,
        template_name: str,
        language_code: str = "en_US",
        body_params: list[str] | None = None,
    ) -> dict[str, Any]:
        """Send an approved WhatsApp message template (required outside 24h window)."""
        if self.dry_run:
            logger.info(
                "WhatsApp dry-run send_template to=%s template=%s",
                _mask_phone(to),
                template_name,
            )
            return {"dry_run": True, "to": to, "type": "template", "template": template_name}
        components: list[dict[str, Any]] = []
        if body_params:
            components.append(
                {
                    "type": "body",
                    "parameters": [{"type": "text", "text": str(p)[:1024]} for p in body_params],
                }
            )
        template_obj: dict[str, Any] = {
            "name": template_name,
            "language": {"code": language_code},
        }
        if components:
            template_obj["components"] = components
        payload = {
            **self._recipient_fields(to),
            "type": "template",
            "template": template_obj,
        }
        return self._post(payload)

    def upload_media(self, data: bytes, mime_type: str, filename: str = "media") -> str | None:
        """Upload media bytes to WhatsApp Cloud API and return the media_id."""
        if self.dry_run:
            logger.info("WhatsApp dry-run upload_media file=%s bytes=%d", filename, len(data))
            return None
        try:
            with httpx.Client(timeout=30.0) as client:
                resp = client.post(
                    self._url("media"),
                    headers={"Authorization": f"Bearer {self.token}"},
                    data={"messaging_product": "whatsapp", "type": mime_type},
                    files={"file": (filename, data, mime_type)},
                )
        except httpx.HTTPError as exc:
            raise WhatsAppError(f"WhatsApp media upload failed: {exc}") from exc
        if resp.status_code >= 400:
            raise WhatsAppError(f"WhatsApp media upload error {resp.status_code}: {resp.text[:300]}")
        return resp.json().get("id")
