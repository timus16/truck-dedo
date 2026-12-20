"""Publishing: WhatsApp Cloud API real sends + Meta social auto-publish (or draft-only)."""

import os

import httpx

from app.bus import bus
from app.repo import (
    create_distribution,
    create_outbound_event,
    get_vehicle_contact_phone,
    upsert_conversation,
)
from truckde_shared.tracking import track
from truckde_shared.whatsapp import WhatsAppClient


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
        dist = {
            "pitch_id": str(pitch.id),
            "channel": channel,
            "target": target,
            "status": "pending",
            "provider_message_id": None,
            "error": None,
        }
        try:
            if channel == "whatsapp":
                dist.update(self._publish_whatsapp(target, body, pitch))
                dist["status"] = "sent"
                conv = upsert_conversation(session, target) if target else None
                if conv is not None:
                    create_outbound_event(session, conv, body, channel="whatsapp")
                engine = session.get_bind()
                if pitch.images:
                    track(
                        engine,
                        "photo_sent",
                        phone_whatsapp=target,
                        metadata={"pitch_id": str(pitch.id), "channel": "whatsapp"},
                    )
                else:
                    track(
                        engine,
                        "reply",
                        phone_whatsapp=target,
                        metadata={"pitch_id": str(pitch.id), "channel": "whatsapp"},
                    )
            elif channel in ("facebook", "instagram"):
                if self._meta_configured():
                    dist.update(await self._publish_social(channel, body, pitch))
                    dist["status"] = "sent"
                else:
                    dist["status"] = "draft-only"
            else:
                dist["status"] = "draft-only"
        except Exception as exc:  # noqa: BLE001 - publish must not raise
            dist["status"] = "failed"
            dist["error"] = str(exc)

        row = create_distribution(
            session,
            pitch.id,
            channel,
            target,
            dist["status"],
            dist.get("provider_message_id"),
            dist.get("error"),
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
        if pitch.images:
            first_image = pitch.images[0] if isinstance(pitch.images, list) and pitch.images else None
            if first_image:
                self.whatsapp.send_image(target, first_image, caption=body)
        return {"provider_message_id": provider_message_id}

    def _meta_configured(self) -> bool:
        token = os.environ.get("META_ACCESS_TOKEN", "")
        page_id = os.environ.get("META_PAGE_ID", "")
        ig_user_id = os.environ.get("META_IG_USER_ID", "")
        return bool(token and (page_id or ig_user_id))

    async def _publish_social(self, channel: str, body: str, pitch) -> dict:
        token = os.environ.get("META_ACCESS_TOKEN", "")
        version = os.environ.get("META_API_VERSION", "v21.0")
        page_id = os.environ.get("META_PAGE_ID", "")
        ig_user_id = os.environ.get("META_IG_USER_ID", "")
        recipient = ig_user_id if channel == "instagram" else page_id
        first_image = pitch.images[0] if isinstance(pitch.images, list) and pitch.images else None
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                f"https://graph.facebook.com/{version}/{recipient}/media",
                data={"image_url": first_image, "caption": body, "access_token": token},
            )
            resp.raise_for_status()
            creation_id = resp.json().get("id")
            resp2 = await client.post(
                f"https://graph.facebook.com/{version}/{creation_id}/publish",
                data={"access_token": token},
            )
            resp2.raise_for_status()
            return {"provider_message_id": resp2.json().get("id")}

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
