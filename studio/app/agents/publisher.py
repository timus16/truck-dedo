"""Publishing: WhatsApp Cloud API (text/image/video/reel) + fixed Meta social Graph API."""

import asyncio
import logging
import os
from datetime import UTC, datetime
from typing import Any

import httpx
from starlette.concurrency import run_in_threadpool
from truckde_shared.tracking import track
from truckde_shared.whatsapp import WhatsAppClient

from app.bus import bus
from app.repo import (
    create_distribution,
    create_outbound_event,
    get_vehicle_contact_phone,
    upsert_conversation,
)

logger = logging.getLogger(__name__)
GRAPH_BASE = "https://graph.facebook.com"


class Publisher:
    def __init__(self, settings, storage, whatsapp_client=None) -> None:
        self.settings = settings
        self.storage = storage
        self.whatsapp = whatsapp_client or WhatsAppClient(
            settings.whatsapp_token,
            settings.whatsapp_phone_number_id,
            settings.whatsapp_graph_version,
        )

    async def publish(self, session, pitch, target_phone: str | None = None) -> dict:
        channel = pitch.channel
        body = pitch.body
        target = (
            target_phone
            or get_vehicle_contact_phone(session, pitch.vehicle_id)
            or ""
        )
        now = datetime.now(UTC)
        dist: dict[str, Any] = {
            "pitch_id": str(pitch.id),
            "channel": channel,
            "target": target,
            "status": "pending",
            "provider_message_id": None,
            "error": None,
            "sent_at": None,
        }
        try:
            if channel == "whatsapp":
                res = await run_in_threadpool(self._publish_whatsapp, target, body, pitch)
                dist.update(res)
                dist["status"] = "sent"
                dist["sent_at"] = now
                pitch.status = "sent"
                pitch.published_at = now
                pitch.error = None
                conv = upsert_conversation(session, target) if target else None
                if conv is not None:
                    create_outbound_event(session, conv, body, channel="whatsapp")
                engine = session.get_bind()
                track(
                    engine,
                    "photo_sent" if pitch.images else "reply",
                    phone_whatsapp=target,
                    metadata={"pitch_id": str(pitch.id), "channel": "whatsapp"},
                )
            elif channel in ("facebook", "instagram"):
                if self._meta_configured_for(channel):
                    dist.update(await self._publish_social(channel, body, pitch))
                    dist["status"] = "sent"
                    dist["sent_at"] = now
                    pitch.status = "published"
                    pitch.published_at = now
                    pitch.error = None
                else:
                    dist["status"] = "draft-only"
            else:
                dist["status"] = "draft-only"
        except Exception as exc:
            logger.exception("Publish failed channel=%s pitch_id=%s", channel, pitch.id)
            dist["status"] = "failed"
            dist["error"] = "Publishing failed; check server logs for provider details."
            pitch.status = "failed"
            pitch.error = f"{type(exc).__name__}"

        session.commit()
        row = create_distribution(
            session,
            pitch.id,
            channel,
            target,
            dist["status"],
            dist.get("provider_message_id"),
            dist.get("error"),
            sent_at=dist.get("sent_at"),
        )
        bus.publish(
            {
                "type": "publish",
                "payload": {
                    "pitch_id": str(pitch.id),
                    "channel": channel,
                    "target": target,
                    "status": dist["status"],
                    "provider_message_id": dist.get("provider_message_id"),
                    "error": dist.get("error"),
                },
            }
        )
        return self._distribution_dict(row)

    def _publish_whatsapp(self, target: str, body: str, pitch) -> dict:
        result = self.whatsapp.send_text(target, body)
        provider_message_id = None
        if not self.whatsapp.dry_run:
            provider_message_id = (result or {}).get("messages", [{}])[0].get("id")
        if pitch.images and isinstance(pitch.images, list):
            first_media = pitch.images[0]
            if first_media and str(first_media).startswith(("http://", "https://")):
                lower = str(first_media).lower()
                if lower.endswith((".mp4", ".mov", ".webm")):
                    self.whatsapp.send_video(target, str(first_media), caption=body)
                else:
                    self.whatsapp.send_image(target, str(first_media), caption=body)
        return {"provider_message_id": provider_message_id}

    def _meta_token(self) -> str:
        return os.environ.get("META_ACCESS_TOKEN", "") or getattr(self.settings, "meta_access_token", "")

    def _meta_version(self) -> str:
        return os.environ.get("META_API_VERSION", "") or getattr(self.settings, "meta_api_version", "v21.0")

    def _meta_configured_for(self, channel: str) -> bool:
        token = self._meta_token()
        if not token:
            return False
        if channel == "instagram":
            return bool(os.environ.get("META_IG_USER_ID", "") or getattr(self.settings, "meta_ig_user_id", ""))
        if channel == "facebook":
            return bool(os.environ.get("META_PAGE_ID", "") or getattr(self.settings, "meta_page_id", ""))
        return False

    async def _publish_social(self, channel: str, body: str, pitch) -> dict:
        token = self._meta_token()
        version = self._meta_version()
        page_id = os.environ.get("META_PAGE_ID", "") or getattr(self.settings, "meta_page_id", "")
        ig_user_id = os.environ.get("META_IG_USER_ID", "") or getattr(self.settings, "meta_ig_user_id", "")
        first_media = pitch.images[0] if isinstance(pitch.images, list) and pitch.images else None
        is_video = bool(first_media and str(first_media).lower().endswith((".mp4", ".mov", ".webm")))

        async with httpx.AsyncClient(timeout=30) as client:
            if channel == "facebook":
                if not page_id:
                    raise ValueError("META_PAGE_ID is not configured")
                if is_video:
                    resp = await client.post(
                        f"{GRAPH_BASE}/{version}/{page_id}/videos",
                        data={"file_url": first_media, "description": body, "access_token": token},
                    )
                elif first_media:
                    resp = await client.post(
                        f"{GRAPH_BASE}/{version}/{page_id}/photos",
                        data={"url": first_media, "caption": body, "access_token": token},
                    )
                else:
                    resp = await client.post(
                        f"{GRAPH_BASE}/{version}/{page_id}/feed",
                        data={"message": body, "access_token": token},
                    )
                resp.raise_for_status()
                return {"provider_message_id": resp.json().get("post_id") or resp.json().get("id")}

            # Instagram Business publishing (image or REELS container + publish)
            if not ig_user_id:
                raise ValueError("META_IG_USER_ID is not configured")
            if not first_media:
                raise ValueError("Instagram requires a public image or video URL")
            container_payload: dict[str, Any] = {"caption": body, "access_token": token}
            if is_video:
                container_payload["media_type"] = "REELS"
                container_payload["video_url"] = first_media
            else:
                container_payload["image_url"] = first_media
            resp = await client.post(
                f"{GRAPH_BASE}/{version}/{ig_user_id}/media",
                data=container_payload,
            )
            resp.raise_for_status()
            creation_id = resp.json().get("id")
            if is_video and creation_id:
                await self._poll_ig_container(client, version, creation_id, token)
            resp2 = await client.post(
                f"{GRAPH_BASE}/{version}/{ig_user_id}/media_publish",
                data={"creation_id": creation_id, "access_token": token},
            )
            resp2.raise_for_status()
            return {"provider_message_id": resp2.json().get("id")}

    @staticmethod
    async def _poll_ig_container(
        client: httpx.AsyncClient, version: str, creation_id: str, token: str, attempts: int = 10
    ) -> None:
        for _ in range(attempts):
            r = await client.get(
                f"{GRAPH_BASE}/{version}/{creation_id}",
                params={"fields": "status_code", "access_token": token},
            )
            r.raise_for_status()
            code = r.json().get("status_code")
            if code == "FINISHED":
                return
            if code in ("ERROR", "EXPIRED"):
                raise RuntimeError(f"Instagram media container failed with status {code}")
            await asyncio.sleep(2)

    @staticmethod
    def _distribution_dict(row) -> dict:
        return {
            "id": str(row.id),
            "pitch_id": str(row.pitch_id),
            "channel": row.channel,
            "target": row.target,
            "status": row.status,
            "sent_at": row.sent_at,
            "provider_message_id": row.provider_message_id,
            "error": row.error,
        }
