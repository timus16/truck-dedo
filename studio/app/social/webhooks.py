"""Unified WhatsApp Cloud API & Meta Social (IG/FB DM & Comment) webhooks."""

import hashlib
import hmac
import json
import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from truckde_shared.config import get_settings
from truckde_shared.models import Contact, Conversation, MessageEvent
from truckde_shared.whatsapp import WhatsAppClient

from app.agent.orchestrator import SalesAgentOrchestrator
from app.bus import bus
from app.deps import get_async_client, get_session
from app.models import SocialMediaAsset, WebhookEvent
from app.social.sync import WHATSAPP_VIDEO_LIMIT_BYTES

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/webhooks", tags=["webhooks"])


def _verify_meta_signature(raw_body: bytes, signature_header: str | None, secret: str) -> bool:
    settings = get_settings()
    if not secret:
        if settings.app_env.lower() in ("test", "dev", "development"):
            return True
        logger.error("Webhook app secret unset in %s; rejecting request", settings.app_env)
        return False
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header[len("sha256=") :])


def _claim_event(session: Session, provider: str, event_id: str | None) -> bool:
    """Return True if event is new and claimed, False if already processed (dedup)."""
    if not event_id:
        return True
    existing = session.execute(
        select(WebhookEvent.id).where(
            WebhookEvent.provider == provider,
            WebhookEvent.provider_event_id == event_id[:191],
        )
    ).first()
    if existing is not None:
        return False
    session.add(WebhookEvent(provider=provider, provider_event_id=event_id[:191]))
    session.commit()
    return True


def _extract_whatsapp_text(msg: dict[str, Any]) -> str:
    mtype = msg.get("type", "")
    if mtype == "text":
        return str((msg.get("text") or {}).get("body") or "").strip()
    if mtype == "interactive":
        inter = msg.get("interactive") or {}
        if "button_reply" in inter:
            return str((inter["button_reply"] or {}).get("title") or "").strip()
        if "list_reply" in inter:
            return str((inter["list_reply"] or {}).get("title") or "").strip()
    if mtype == "location":
        loc = msg.get("location") or {}
        return f"Location shared: {loc.get('name') or ''} {loc.get('address') or ''} ({loc.get('latitude')}, {loc.get('longitude')})".strip()
    if mtype == "image":
        return str((msg.get("image") or {}).get("caption") or "I shared a truck photo.").strip()
    if mtype == "video":
        return str((msg.get("video") or {}).get("caption") or "I shared a truck video.").strip()
    return ""


@router.get("/whatsapp")
async def verify_whatsapp_webhook(request: Request):
    params = request.query_params
    expected = get_settings().whatsapp_verify_token
    provided = params.get("hub.verify_token") or ""
    if params.get("hub.mode") == "subscribe" and expected and hmac.compare_digest(provided, expected):
        return PlainTextResponse(params.get("hub.challenge", ""))
    return PlainTextResponse("Forbidden", status_code=403)


@router.post("/whatsapp")
async def receive_whatsapp_webhook(
    request: Request,
    session: Session = Depends(get_session),  # noqa: B008
):
    settings = get_settings()
    raw_body = await request.body()
    if not _verify_meta_signature(
        raw_body, request.headers.get("X-Hub-Signature-256"), settings.whatsapp_app_secret
    ):
        return PlainTextResponse("Forbidden", status_code=403)
    try:
        payload = json.loads(raw_body or b"{}")
    except ValueError:
        return JSONResponse({"status": "ignored"}, status_code=200)

    processed = 0
    for entry in (payload.get("entry") or []):
        for change in (entry.get("changes") or []):
            value = change.get("value") or {}
            contacts = value.get("contacts") or []
            contact_name = ""
            if contacts and isinstance(contacts[0], dict):
                contact_name = str((contacts[0].get("profile") or {}).get("name") or "")[:160]
            for st in (value.get("statuses") or []):
                if not isinstance(st, dict):
                    continue
                _handle_whatsapp_status(session, st)
            for msg in (value.get("messages") or []):
                if not isinstance(msg, dict):
                    continue
                event_id = msg.get("id")
                if not _claim_event(session, "whatsapp", event_id):
                    continue
                phone = str(msg.get("from") or "")[:32]
                text = _extract_whatsapp_text(msg)
                if not phone or not text:
                    continue
                await _handle_inbound_message(
                    session=session,
                    phone=phone,
                    contact_name=contact_name,
                    text=text,
                    channel="whatsapp",
                    provider_event_id=event_id,
                )
                processed += 1
    return JSONResponse({"status": "ok", "processed": processed}, status_code=200)


def _handle_whatsapp_status(session: Session, st: dict[str, Any]) -> None:
    """Persist WhatsApp sent/delivered/read/failed webhook status updates."""
    from app.models import Distribution

    wamid = st.get("id")
    status_val = str(st.get("status") or "").lower()
    if not wamid or not status_val:
        return
    if status_val in ("delivered", "read", "failed"):
        mapped = "delivered" if status_val in ("delivered", "read") else "failed"
        dist = session.execute(
            select(Distribution).where(Distribution.provider_message_id == str(wamid))
        ).scalar_one_or_none()
        if dist is not None:
            dist.status = mapped
            if mapped == "failed":
                errs = st.get("errors") or []
                if errs and isinstance(errs[0], dict):
                    dist.error = str(errs[0].get("title") or errs[0].get("message") or "failed")[:500]
            session.commit()
    bus.publish(
        {
            "type": "message_status",
            "payload": {
                "message_id": str(wamid),
                "recipient": st.get("recipient_id"),
                "status": status_val,
            },
        }
    )


@router.get("/meta")
async def verify_meta_webhook(request: Request):
    params = request.query_params
    settings = get_settings()
    expected = settings.meta_verify_token or settings.whatsapp_verify_token
    provided = params.get("hub.verify_token") or ""
    if params.get("hub.mode") == "subscribe" and expected and hmac.compare_digest(provided, expected):
        return PlainTextResponse(params.get("hub.challenge", ""))
    return PlainTextResponse("Forbidden", status_code=403)


@router.post("/meta")
async def receive_meta_webhook(
    request: Request,
    session: Session = Depends(get_session),  # noqa: B008
):
    """Receive Instagram/Facebook DMs and Reel comment-to-DM triggers."""
    settings = get_settings()
    raw_body = await request.body()
    secret = settings.meta_app_secret or settings.whatsapp_app_secret
    if not _verify_meta_signature(raw_body, request.headers.get("X-Hub-Signature-256"), secret):
        return PlainTextResponse("Forbidden", status_code=403)
    try:
        payload = json.loads(raw_body or b"{}")
    except ValueError:
        return JSONResponse({"status": "ignored"}, status_code=200)

    obj = str(payload.get("object") or "instagram")
    channel = "instagram" if "instagram" in obj else "facebook"
    processed = 0

    for entry in (payload.get("entry") or []):
        # DMs
        for messaging in (entry.get("messaging") or []):
            msg = messaging.get("message") or {}
            text = str(msg.get("text") or "").strip()
            sender = str((messaging.get("sender") or {}).get("id") or "")[:32]
            mid = msg.get("mid")
            if not text or not sender or msg.get("is_echo"):
                continue
            if not _claim_event(session, channel, mid):
                continue
            await _handle_inbound_message(
                session=session,
                phone=f"{channel[:2]}:{sender}"[:32],
                contact_name="",
                text=text,
                channel=channel,
                provider_event_id=mid,
            )
            processed += 1
        # Comment-to-DM trigger (e.g. buyer comments "price" or "reel" on a Reel)
        for change in (entry.get("changes") or []):
            if change.get("field") != "comments":
                continue
            val = change.get("value") or {}
            cid = str(val.get("id") or "")
            text = str(val.get("text") or "").strip()
            sender = str((val.get("from") or {}).get("id") or "")[:24]
            if not text or not sender or not _claim_event(session, f"{channel}_comment", cid):
                continue
            await _handle_inbound_message(
                session=session,
                phone=f"{channel[:2]}:{sender}"[:32],
                contact_name=str((val.get("from") or {}).get("username") or "")[:160],
                text=text,
                channel=channel,
                provider_event_id=cid,
            )
            processed += 1
    return JSONResponse({"status": "ok", "processed": processed}, status_code=200)


async def _handle_inbound_message(
    *,
    session: Session,
    phone: str,
    contact_name: str,
    text: str,
    channel: str,
    provider_event_id: str | None = None,
) -> dict[str, Any]:
    now = datetime.now(UTC)
    conv = session.execute(
        select(Conversation).where(Conversation.phone_whatsapp == phone)
    ).scalar_one_or_none()
    if conv is None:
        conv = Conversation(
            phone_whatsapp=phone,
            state={},
            source_channel=channel,
            last_inbound_at=now,
        )
        session.add(conv)
        session.flush()
    else:
        conv.last_inbound_at = now
        conv.updated_at = now

    contact = session.execute(
        select(Contact).where(Contact.phone_whatsapp == phone)
    ).scalar_one_or_none()
    if contact is None:
        contact = Contact(phone_whatsapp=phone, name=contact_name, lead_status="lead")
        session.add(contact)
    elif contact_name and not contact.name:
        contact.name = contact_name
        contact.updated_at = now

    session.add(
        MessageEvent(
            conversation_id=conv.id,
            direction="in",
            channel=channel,
            text=text,
            payload={"provider_event_id": provider_event_id},
        )
    )
    session.commit()

    bus.publish(
        {
            "type": "message_in",
            "payload": {
                "phone": phone,
                "channel": channel,
                "text": text[:300],
                "ai_paused": conv.ai_paused,
            },
        }
    )

    if conv.ai_paused:
        return {"skipped": True, "reason": "ai_paused"}

    # Build short conversation history
    recent = session.scalars(
        select(MessageEvent)
        .where(MessageEvent.conversation_id == conv.id)
        .order_by(MessageEvent.created_at.desc())
        .limit(8)
    ).all()
    history = [
        {"role": "user" if m.direction == "in" else "assistant", "content": m.text or ""}
        for m in reversed(recent)
        if m.text
    ]

    settings = get_settings()
    orchestrator = SalesAgentOrchestrator(settings, get_async_client())
    result = await orchestrator.run_turn(
        session=session,
        user_text=text,
        phone_whatsapp=phone,
        channel=channel,
        history=history,
        conversation=conv,
    )

    reply_text = result["reply"]
    session.add(
        MessageEvent(
            conversation_id=conv.id,
            direction="out",
            channel=channel,
            text=reply_text,
            payload={
                "language": result["language"],
                "strategy": result["strategy"],
                "action": result["action"],
                "triggered_rules": result["triggered_rules"],
                "tool_calls": result["tool_calls"],
                "media_count": len(result["media"]),
            },
        )
    )
    session.commit()

    if channel == "whatsapp":
        wa = WhatsAppClient(
            settings.whatsapp_token,
            settings.whatsapp_phone_number_id,
            settings.whatsapp_graph_version,
        )
        await run_in_threadpool(wa.send_text, phone, reply_text)
        for item in result["media"][:3]:
            media_url = item.get("url") or ""
            mtype = item.get("media_type") or "image"
            title = item.get("title") or ""
            if mtype in ("video", "reel"):
                size = item.get("size_bytes") or 0
                if media_url.startswith(("http://", "https://")) and size <= WHATSAPP_VIDEO_LIMIT_BYTES:
                    await run_in_threadpool(wa.send_video, phone, media_url, title)
                elif item.get("permalink") or media_url:
                    link_msg = f"{title}\nWatch Reel: {item.get('permalink') or media_url}".strip()
                    await run_in_threadpool(wa.send_text, phone, link_msg, True)
            elif media_url.startswith(("http://", "https://")):
                await run_in_threadpool(wa.send_image, phone, media_url, title)

    bus.publish(
        {
            "type": "message_out",
            "payload": {
                "phone": phone,
                "channel": channel,
                "text": reply_text[:300],
                "language": result["language"],
                "strategy": result["strategy"],
                "action": result["action"],
                "media_count": len(result["media"]),
                "escalated": result["escalated"],
            },
        }
    )
    return result


# Keep SocialMediaAsset imported cleanly for future lookup extensions
_ASSET_TYPE = SocialMediaAsset
