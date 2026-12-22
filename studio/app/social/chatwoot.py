"""Free open-source Chatwoot CRM bridge: Agent Bot webhook + contact sync."""

import hmac
import logging
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from truckde_shared.config import get_settings
from truckde_shared.models import Contact, Conversation, MessageEvent

from app.agent.orchestrator import SalesAgentOrchestrator
from app.auth import get_current_user
from app.bus import bus
from app.deps import get_async_client, get_session
from app.models import WebhookEvent

logger = logging.getLogger(__name__)
router = APIRouter(tags=["chatwoot"])


class ChatwootClient:
    """Minimal async client for self-hosted / open-source Chatwoot API."""

    def __init__(self, base_url: str, api_token: str, account_id: str = "1") -> None:
        self.base_url = base_url.rstrip("/")
        self.api_token = api_token
        self.account_id = account_id

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.api_token)

    def _headers(self) -> dict[str, str]:
        return {"api_access_token": self.api_token, "Content-Type": "application/json"}

    async def send_message(
        self,
        conversation_id: int | str,
        content: str,
        *,
        private: bool = False,
        http_client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        if not self.configured:
            return {"dry_run": True, "conversation_id": conversation_id, "content": content}
        url = f"{self.base_url}/api/v1/accounts/{self.account_id}/conversations/{conversation_id}/messages"
        owns = http_client is None
        client = httpx.AsyncClient(timeout=15.0) if owns else http_client
        try:
            resp = await client.post(
                url,
                headers=self._headers(),
                json={"content": content, "message_type": "outgoing", "private": private},
            )
            resp.raise_for_status()
            return resp.json()
        finally:
            if owns and client is not None:
                await client.aclose()

    async def upsert_contact(
        self,
        *,
        name: str,
        phone_number: str,
        email: str | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        if not self.configured:
            return {"dry_run": True, "phone_number": phone_number}
        url = f"{self.base_url}/api/v1/accounts/{self.account_id}/contacts"
        payload: dict[str, Any] = {"name": name or phone_number, "phone_number": phone_number}
        if email:
            payload["email"] = email
        owns = http_client is None
        client = httpx.AsyncClient(timeout=15.0) if owns else http_client
        try:
            resp = await client.post(url, headers=self._headers(), json=payload)
            if resp.status_code == 422:
                return {"status": "exists", "phone_number": phone_number}
            resp.raise_for_status()
            return resp.json()
        finally:
            if owns and client is not None:
                await client.aclose()


@router.post("/webhooks/chatwoot")
async def receive_chatwoot_webhook(
    request: Request,
    session: Session = Depends(get_session),  # noqa: B008
) -> JSONResponse:
    """Receive Chatwoot Agent Bot / Webhook events and reply via NVIDIA NIM + Policy Box."""
    settings = get_settings()
    if settings.chatwoot_webhook_secret:
        provided = (
            request.headers.get("X-Chatwoot-Token")
            or request.query_params.get("token")
            or ""
        )
        if not provided or not hmac.compare_digest(provided, settings.chatwoot_webhook_secret):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})

    try:
        payload = await request.json()
    except ValueError:
        return JSONResponse(status_code=200, content={"status": "ignored"})

    event = str(payload.get("event") or "")
    if event != "message_created":
        return JSONResponse(status_code=200, content={"status": "ignored", "event": event})

    # Ignore outgoing/agent/activity messages to avoid feedback loops
    msg_type = payload.get("message_type")
    if msg_type not in ("incoming", 0):
        return JSONResponse(status_code=200, content={"status": "ignored", "reason": "not_incoming"})

    content = str(payload.get("content") or "").strip()
    if not content:
        return JSONResponse(status_code=200, content={"status": "ignored", "reason": "empty"})

    cw_conv = payload.get("conversation") or {}
    cw_conv_id = cw_conv.get("id") or payload.get("conversation_id")
    sender = payload.get("sender") or {}
    phone = str(
        sender.get("phone_number")
        or sender.get("identifier")
        or f"cw:{sender.get('id') or cw_conv_id}"
    )[:32]
    sender_name = str(sender.get("name") or "")[:160]

    # Deduplicate Chatwoot message ID
    cw_msg_id = payload.get("id")
    if cw_msg_id is not None:
        ev_id = f"cw_{cw_msg_id}"
        exists = session.execute(
            select(WebhookEvent.id).where(
                WebhookEvent.provider == "chatwoot",
                WebhookEvent.provider_event_id == ev_id,
            )
        ).first()
        if exists is not None:
            return JSONResponse(status_code=200, content={"status": "duplicate"})
        session.add(WebhookEvent(provider="chatwoot", provider_event_id=ev_id))
        session.commit()

    # Respect human takeover if a human agent is already assigned in Chatwoot
    meta = cw_conv.get("meta") or {}
    if meta.get("assignee") is not None:
        return JSONResponse(status_code=200, content={"status": "skipped", "reason": "human_assigned"})

    now = datetime.now(UTC)
    conv = session.execute(
        select(Conversation).where(Conversation.phone_whatsapp == phone)
    ).scalar_one_or_none()
    if conv is None:
        conv = Conversation(
            phone_whatsapp=phone,
            state={"chatwoot_conversation_id": cw_conv_id},
            source_channel="whatsapp",
            last_inbound_at=now,
        )
        session.add(conv)
        session.flush()
    else:
        conv.last_inbound_at = now
        conv.state = {**(conv.state or {}), "chatwoot_conversation_id": cw_conv_id}

    contact = session.execute(
        select(Contact).where(Contact.phone_whatsapp == phone)
    ).scalar_one_or_none()
    if contact is None:
        session.add(Contact(phone_whatsapp=phone, name=sender_name, lead_status="lead"))

    session.add(
        MessageEvent(
            conversation_id=conv.id,
            direction="in",
            channel="whatsapp",
            text=content,
            payload={"chatwoot_conversation_id": cw_conv_id},
        )
    )
    session.commit()

    if conv.ai_paused:
        return JSONResponse(status_code=200, content={"status": "skipped", "reason": "ai_paused"})

    orchestrator = SalesAgentOrchestrator(settings, get_async_client())
    result = await orchestrator.run_turn(
        session=session,
        user_text=content,
        phone_whatsapp=phone,
        channel="whatsapp",
        conversation=conv,
    )

    reply_text = result["reply"]
    if result["media"]:
        links = [m.get("permalink") or m.get("url") for m in result["media"][:2] if (m.get("permalink") or m.get("url"))]
        if links:
            reply_text += "\n\nMedia / Reels:\n" + "\n".join(links)

    session.add(
        MessageEvent(
            conversation_id=conv.id,
            direction="out",
            channel="whatsapp",
            text=reply_text,
            payload={"source": "chatwoot", "language": result["language"], "action": result["action"]},
        )
    )
    session.commit()

    cw_client = ChatwootClient(
        settings.chatwoot_base_url,
        settings.chatwoot_api_token,
        settings.chatwoot_account_id,
    )
    send_res: dict[str, Any] = {"dry_run": True}
    if cw_conv_id is not None:
        send_res = await cw_client.send_message(
            cw_conv_id, reply_text, http_client=get_async_client()
        )

    bus.publish(
        {
            "type": "chatwoot_reply",
            "payload": {
                "phone": phone,
                "chatwoot_conversation_id": cw_conv_id,
                "language": result["language"],
                "action": result["action"],
            },
        }
    )
    return JSONResponse(
        status_code=200,
        content={
            "status": "ok",
            "language": result["language"],
            "action": result["action"],
            "dry_run": bool(send_res.get("dry_run", False)),
        },
    )


@router.post("/integrations/chatwoot/sync")
async def sync_contacts_to_chatwoot(
    _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> dict[str, Any]:
    """Push Truck Dede CRM contacts into open-source Chatwoot."""
    settings = get_settings()
    cw = ChatwootClient(
        settings.chatwoot_base_url,
        settings.chatwoot_api_token,
        settings.chatwoot_account_id,
    )
    if not cw.configured:
        raise HTTPException(
            status_code=400,
            detail="Set CHATWOOT_BASE_URL and CHATWOOT_API_TOKEN to sync contacts",
        )
    contacts = session.scalars(select(Contact).limit(200)).all()
    synced = 0
    for c in contacts:
        await cw.upsert_contact(
            name=c.name or c.phone_whatsapp,
            phone_number=c.phone_whatsapp,
            email=c.email,
            http_client=get_async_client(),
        )
        synced += 1
    return {"ok": True, "synced": synced}
