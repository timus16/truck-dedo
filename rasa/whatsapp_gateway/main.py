"""WhatsApp Cloud API gateway: Meta webhook -> Rasa -> WhatsApp."""

import hashlib
import hmac
import json
import logging
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import Engine
from truckde_shared.config import get_settings
from truckde_shared.db import make_engine, session_scope
from truckde_shared.models import Contact, Conversation, MessageEvent
from truckde_shared.observability import add_observability
from truckde_shared.tracking import track
from truckde_shared.whatsapp import WhatsAppClient

logger = logging.getLogger(__name__)

_engine: Engine | None = None


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = make_engine(get_settings().database_url)
    return _engine


def set_engine(engine: Engine | None) -> None:
    global _engine
    _engine = engine


def build_whatsapp_client() -> WhatsAppClient:
    settings = get_settings()
    return WhatsAppClient(
        token=settings.whatsapp_token,
        phone_number_id=settings.whatsapp_phone_number_id,
        graph_version=settings.whatsapp_graph_version,
    )


def post_to_rasa(phone: str, text: str) -> list[dict[str, Any]]:
    settings = get_settings()
    with httpx.Client(timeout=30) as client:
        resp = client.post(
            f"{settings.rasa_url}/webhooks/rest/webhook",
            json={"sender": phone, "message": text},
        )
        resp.raise_for_status()
        data = resp.json()
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    return []


def _verify_signature(raw_body: bytes, signature_header: str | None) -> bool:
    secret = get_settings().whatsapp_app_secret
    if not secret:
        return True
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header[len("sha256=") :])


def _extract_messages(
    payload: dict[str, Any],
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    found: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            for message in value.get("messages") or []:
                if isinstance(message, dict):
                    found.append((message, value))
    return found


def _record_outgoing(
    engine: Engine,
    conversation_id: UUID | None,
    text: str | None = None,
    payload: dict[str, Any] | None = None,
) -> None:
    try:
        with session_scope(engine) as session:
            session.add(
                MessageEvent(
                    conversation_id=conversation_id,
                    direction="out",
                    channel="whatsapp",
                    text=text,
                    payload=payload,
                )
            )
    except Exception:
        logger.exception("Failed to record outgoing message")


def _handle_message(message: dict[str, Any], value: dict[str, Any]) -> None:
    if message.get("type") != "text":
        return
    body = (message.get("text") or {}).get("body")
    if not body:
        return
    phone = message.get("from")
    contact_name = ""
    contacts = value.get("contacts") or []
    if contacts and isinstance(contacts[0], dict):
        if not phone:
            phone = contacts[0].get("wa_id")
        profile = contacts[0].get("profile") or {}
        if isinstance(profile, dict):
            contact_name = profile.get("name") or ""
    if not phone:
        logger.warning("Message without sender phone ignored: %r", message.get("id"))
        return

    engine = get_engine()
    conversation_id: UUID | None = None
    try:
        with session_scope(engine) as session:
            conv = (
                session.query(Conversation)
                .filter(Conversation.phone_whatsapp == phone)
                .one_or_none()
            )
            if conv is None:
                conv = Conversation(phone_whatsapp=phone, state={})
                session.add(conv)
                session.flush()
            conversation_id = conv.id
            session.add(
                MessageEvent(
                    conversation_id=conv.id,
                    direction="in",
                    channel="whatsapp",
                    text=str(body),
                    payload={"message_id": message.get("id")},
                )
            )
            # Task A: upsert Contact from inbound message (separate scope so a
            # failure here never affects the conversation/message-event row).
            try:
                with session_scope(
                    make_engine(get_settings().database_url)
                ) as contact_session:
                    contact = (
                        contact_session.query(Contact)
                        .filter_by(phone_whatsapp=phone)
                        .first()
                    )
                    if contact is None:
                        contact = Contact(
                            phone_whatsapp=phone,
                            name=contact_name or "",
                            lead_status="lead",
                        )
                    else:
                        contact.name = contact_name or contact.name
                        contact.updated_at = datetime.now(timezone.utc)
                    contact_session.add(contact)
                    contact_session.commit()
            except Exception:
                logger.exception("Failed to upsert contact for phone=%s", phone)
    except Exception:
        logger.exception("Failed to persist incoming message for phone=%s", phone)

    try:
        track(
            engine,
            "reply",
            phone_whatsapp=phone,
            conversation_id=conversation_id,
            metadata={"channel": "whatsapp"},
        )
    except Exception:
        logger.exception("Failed to track reply event for phone=%s", phone)

    try:
        replies = post_to_rasa(str(phone), str(body))
    except Exception:
        logger.exception("Rasa forward failed for phone=%s", phone)
        return

    client = build_whatsapp_client()
    for reply in replies:
        try:
            text = reply.get("text")
            if text:
                client.send_text(str(phone), str(text))
                _record_outgoing(engine, conversation_id, text=str(text))
            for attachment in reply.get("attachments") or []:
                if not isinstance(attachment, dict):
                    continue
                if attachment.get("type") != "image":
                    continue
                url = (attachment.get("payload") or {}).get("url")
                if not url:
                    continue
                caption = attachment.get("title")
                client.send_image(str(phone), str(url), caption=caption)
                _record_outgoing(
                    engine, conversation_id, text=caption, payload=attachment
                )
        except Exception:
            logger.exception("Outgoing send failed for phone=%s", phone)


def create_app() -> FastAPI:
    app = FastAPI(title="whatsapp-gateway")
    add_observability(app, "whatsapp-gateway")

    @app.get("/webhooks/whatsapp")
    async def verify_webhook(request: Request):
        params = request.query_params
        settings = get_settings()
        if (
            params.get("hub.mode") == "subscribe"
            and params.get("hub.verify_token") == settings.whatsapp_verify_token
        ):
            return PlainTextResponse(params.get("hub.challenge", ""))
        return PlainTextResponse("Forbidden", status_code=403)

    @app.post("/webhooks/whatsapp")
    async def receive_webhook(request: Request):
        raw_body = await request.body()
        if not _verify_signature(raw_body, request.headers.get("X-Hub-Signature-256")):
            return PlainTextResponse("Forbidden", status_code=403)
        try:
            payload = json.loads(raw_body or b"{}")
        except ValueError:
            logger.warning("Invalid JSON webhook payload ignored")
            return JSONResponse({"status": "ignored"}, status_code=200)
        try:
            if isinstance(payload, dict):
                for message, value in _extract_messages(payload):
                    try:
                        _handle_message(message, value)
                    except Exception:
                        logger.exception("Failed handling WhatsApp message")
        except Exception:
            logger.exception("Webhook processing failed")
        return JSONResponse({"status": "ok"}, status_code=200)

    return app


app = create_app()