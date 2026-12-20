"""End-to-end inbound WhatsApp flow through the gateway, with mocked Rasa.

A realistic Meta Cloud API webhook payload is POSTed to /webhooks/whatsapp;
Rasa is monkeypatched at the gateway's post_to_rasa boundary and the WhatsApp
sender stays in dry-run mode, so the whole path (webhook -> persistence ->
KPI tracking -> Rasa forward -> outgoing record) runs in-process.
"""

import hashlib
import hmac
import json

from sqlalchemy import select
from truckde_shared.config import get_settings
from truckde_shared.db import session_scope
from truckde_shared.models import Conversation, KpiEvent, MessageEvent

META_PAYLOAD = {
    "object": "whatsapp_business_account",
    "entry": [
        {
            "id": "PHONE_NUMBER_ID",
            "changes": [
                {
                    "value": {
                        "messaging_product": "whatsapp",
                        "metadata": {
                            "phone_number_id": "PHONE_NUMBER_ID",
                            "display_phone_number": "15550001111",
                        },
                        "contacts": [
                            {"profile": {"name": "Test User"}, "wa_id": "15551234567"}
                        ],
                        "messages": [
                            {
                                "from": "15551234567",
                                "id": "wamid.E2E0001",
                                "timestamp": "1700000000",
                                "text": {"body": "I want to buy a truck"},
                                "type": "text",
                            }
                        ],
                    },
                    "field": "messages",
                }
            ],
        }
    ],
}

PHONE = "15551234567"


def test_inbound_text_full_flow(gateway_client, engine, rasa_reply_text):
    resp = gateway_client.post("/webhooks/whatsapp", json=META_PAYLOAD)
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}

    with session_scope(engine) as session:
        conv = session.execute(
            select(Conversation).where(Conversation.phone_whatsapp == PHONE)
        ).scalar_one()
        events = (
            session.execute(
                select(MessageEvent)
                .where(MessageEvent.conversation_id == conv.id)
                .order_by(MessageEvent.id)
            )
            .scalars()
            .all()
        )
        assert [event.direction for event in events] == ["in", "out"]
        assert events[0].text == "I want to buy a truck"
        assert events[0].channel == "whatsapp"
        assert events[1].text == rasa_reply_text

        kpi = session.execute(
            select(KpiEvent).where(KpiEvent.event_type == "reply")
        ).scalar_one()
        assert kpi.phone_whatsapp == PHONE
        assert kpi.conversation_id == conv.id
        assert kpi.event_metadata["channel"] == "whatsapp"


def test_conversation_upserted_on_repeat_message(gateway_client, engine, rasa_reply_text):
    first = gateway_client.post("/webhooks/whatsapp", json=META_PAYLOAD)
    assert first.status_code == 200

    second_payload = json.loads(json.dumps(META_PAYLOAD))
    second_payload["entry"][0]["changes"][0]["value"]["messages"][0]["id"] = "wamid.E2E0002"
    second = gateway_client.post("/webhooks/whatsapp", json=second_payload)
    assert second.status_code == 200

    with session_scope(engine) as session:
        conversations = session.execute(select(Conversation)).scalars().all()
        assert len(conversations) == 1
        assert conversations[0].phone_whatsapp == PHONE
        events = session.execute(select(MessageEvent)).scalars().all()
        directions = sorted(event.direction for event in events)
        assert directions == ["in", "in", "out", "out"]


def test_verify_wrong_token_forbidden(gateway_client):
    resp = gateway_client.get(
        "/webhooks/whatsapp",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong-token",
            "hub.challenge": "12345",
        },
    )
    assert resp.status_code == 403


def test_verify_correct_token_echoes_challenge(gateway_client):
    resp = gateway_client.get(
        "/webhooks/whatsapp",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "verify-me",
            "hub.challenge": "12345",
        },
    )
    assert resp.status_code == 200
    assert resp.text == "12345"


def test_signature_verification(gateway_client, engine, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "whatsapp_app_secret", "s3cret", raising=False)
    body = json.dumps(META_PAYLOAD).encode("utf-8")
    good = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()

    resp = gateway_client.post(
        "/webhooks/whatsapp",
        content=body,
        headers={"X-Hub-Signature-256": good, "Content-Type": "application/json"},
    )
    assert resp.status_code == 200

    resp = gateway_client.post(
        "/webhooks/whatsapp",
        content=body,
        headers={
            "X-Hub-Signature-256": "sha256=deadbeef",
            "Content-Type": "application/json",
        },
    )
    assert resp.status_code == 403

    resp = gateway_client.post(
        "/webhooks/whatsapp",
        content=body,
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 403

    with session_scope(engine) as session:
        assert session.execute(select(Conversation)).scalars().all() != []
