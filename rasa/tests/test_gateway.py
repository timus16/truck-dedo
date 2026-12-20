import copy
import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from truckde_shared.config import get_settings
from truckde_shared.db import make_engine, session_scope
from truckde_shared.models import Base, Conversation, KpiEvent, MessageEvent
from truckde_shared.whatsapp import WhatsAppClient

import whatsapp_gateway.main as gw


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
                                "id": "wamid.TEST123",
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


@pytest.fixture()
def engine(tmp_path):
    eng = make_engine(f"sqlite:///{(tmp_path / 'gateway.db').as_posix()}")
    Base.metadata.create_all(eng)
    gw.set_engine(eng)
    yield eng
    gw.set_engine(None)
    eng.dispose()


@pytest.fixture()
def settings():
    return get_settings()


@pytest.fixture()
def client(engine, settings, monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_verify_token", "verify-me", raising=False)
    monkeypatch.setattr(settings, "whatsapp_app_secret", "", raising=False)
    monkeypatch.setattr(settings, "whatsapp_token", "", raising=False)
    monkeypatch.setattr(settings, "rasa_url", "http://rasa.test", raising=False)
    monkeypatch.setattr(
        gw, "post_to_rasa", lambda phone, text: [{"text": "Hello"}]
    )
    monkeypatch.setattr(gw, "build_whatsapp_client", lambda: WhatsAppClient("", ""))
    return TestClient(gw.app)


def test_verify_token_challenge_echoed(client):
    resp = client.get(
        "/webhooks/whatsapp",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "verify-me",
            "hub.challenge": "12345",
        },
    )
    assert resp.status_code == 200
    assert resp.text == "12345"


def test_verify_wrong_token_forbidden(client):
    resp = client.get(
        "/webhooks/whatsapp",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong",
            "hub.challenge": "12345",
        },
    )
    assert resp.status_code == 403


def test_incoming_text_message_full_flow(client, engine):
    resp = client.post("/webhooks/whatsapp", json=META_PAYLOAD)
    assert resp.status_code == 200

    with session_scope(engine) as session:
        conv = session.query(Conversation).one()
        assert conv.phone_whatsapp == "15551234567"

        events = (
            session.query(MessageEvent).order_by(MessageEvent.id).all()
        )
        assert [event.direction for event in events] == ["in", "out"]
        assert events[0].text == "I want to buy a truck"
        assert events[1].text == "Hello"

        kpi = session.query(KpiEvent).filter(KpiEvent.event_type == "reply").one()
        assert kpi.phone_whatsapp == "15551234567"


def test_non_text_message_ignored(client, engine):
    payload = copy.deepcopy(META_PAYLOAD)
    payload["entry"][0]["changes"][0]["value"]["messages"][0]["type"] = "image"
    resp = client.post("/webhooks/whatsapp", json=payload)
    assert resp.status_code == 200
    with session_scope(engine) as session:
        assert session.query(Conversation).count() == 0


def test_rasa_failure_still_returns_200(client, engine, monkeypatch):
    def boom(phone, text):
        raise RuntimeError("rasa down")

    monkeypatch.setattr(gw, "post_to_rasa", boom)
    resp = client.post("/webhooks/whatsapp", json=META_PAYLOAD)
    assert resp.status_code == 200
    with session_scope(engine) as session:
        assert session.query(Conversation).count() == 1
        assert session.query(MessageEvent).count() == 1


def test_signature_verification(client, engine, settings, monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_app_secret", "s3cret", raising=False)
    body = json.dumps(META_PAYLOAD).encode("utf-8")
    good = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()

    resp = client.post(
        "/webhooks/whatsapp",
        content=body,
        headers={"X-Hub-Signature-256": good, "Content-Type": "application/json"},
    )
    assert resp.status_code == 200

    resp = client.post(
        "/webhooks/whatsapp",
        content=body,
        headers={"X-Hub-Signature-256": "sha256=deadbeef", "Content-Type": "application/json"},
    )
    assert resp.status_code == 403


def test_health_endpoint(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["service"] == "whatsapp-gateway"