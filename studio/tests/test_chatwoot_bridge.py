"""Tests for the free open-source Chatwoot CRM webhook and contact sync bridge."""

import httpx
from app.deps import get_session
from app.main import create_app
from app.models import SocialMediaAsset
from app.policy.engine import seed_defaults
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from truckde_shared.config import get_settings
from truckde_shared.models import Contact, MessageEvent, create_all


def _make_client(monkeypatch, *, secret: str = ""):
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("AUTH_REQUIRED", "false")
    monkeypatch.setenv("CHATWOOT_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("CHATWOOT_BASE_URL", "https://chatwoot.example")
    monkeypatch.setenv("CHATWOOT_API_TOKEN", "cw_tok_123")
    monkeypatch.setenv("CHATWOOT_ACCOUNT_ID", "1")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    get_settings.cache_clear()

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_all(eng)
    sf = sessionmaker(bind=eng, expire_on_commit=False)
    with sf() as s:
        seed_defaults(s)
        s.add(
            SocialMediaAsset(
                platform="instagram",
                external_media_id="cw_reel_1",
                media_type="reel",
                title="Tata Prima Reel",
                permalink="https://instagram.com/reel/tata-prima",
            )
        )
        s.commit()

    app = create_app()

    def _override():
        with sf() as s:
            yield s

    app.dependency_overrides[get_session] = _override
    return TestClient(app), sf


def test_chatwoot_webhook_incoming_reply_and_dedup(monkeypatch):
    sent_calls: list[tuple[str, dict]] = []

    async def fake_post(self, url, **kwargs):
        sent_calls.append((str(url), kwargs.get("json") or {}))
        return httpx.Response(200, json={"id": 999}, request=httpx.Request("POST", str(url)))

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    client, sf = _make_client(monkeypatch, secret="cw-secret")

    payload = {
        "event": "message_created",
        "id": 101,
        "message_type": "incoming",
        "content": "Namaste bhai, Tata truck ka reel bhejo",
        "conversation": {"id": 42, "meta": {"assignee": None}},
        "sender": {"id": 7, "name": "Ramesh", "phone_number": "+919876500001"},
    }

    # Wrong secret rejected
    assert client.post("/webhooks/chatwoot", json=payload).status_code == 403

    r = client.post("/webhooks/chatwoot", json=payload, headers={"X-Chatwoot-Token": "cw-secret"})
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert r.json()["language"] == "hi-en"
    assert len(sent_calls) == 1
    assert "/api/v1/accounts/1/conversations/42/messages" in sent_calls[0][0]
    assert "Media / Reels:" in sent_calls[0][1]["content"]

    # Duplicate message id ignored
    r_dup = client.post("/webhooks/chatwoot", json=payload, headers={"X-Chatwoot-Token": "cw-secret"})
    assert r_dup.status_code == 200
    assert r_dup.json()["status"] == "duplicate"

    # Human assigned in Chatwoot -> AI skips
    payload_human = {
        **payload,
        "id": 102,
        "conversation": {"id": 42, "meta": {"assignee": {"id": 5, "name": "Agent"}}},
    }
    r_hum = client.post("/webhooks/chatwoot", json=payload_human, headers={"X-Chatwoot-Token": "cw-secret"})
    assert r_hum.status_code == 200
    assert r_hum.json()["reason"] == "human_assigned"

    # Outgoing echo ignored
    payload_out = {**payload, "id": 103, "message_type": "outgoing"}
    r_out = client.post("/webhooks/chatwoot", json=payload_out, headers={"X-Chatwoot-Token": "cw-secret"})
    assert r_out.status_code == 200
    assert r_out.json()["status"] == "ignored"

    with sf() as s:
        assert len(s.scalars(select(MessageEvent)).all()) == 2
        assert len(s.scalars(select(Contact)).all()) == 1


def test_chatwoot_contact_sync(monkeypatch):
    synced_urls: list[str] = []

    async def fake_post(self, url, **kwargs):
        synced_urls.append(str(url))
        return httpx.Response(
            200,
            json={"payload": {"contact": {"id": 1}}},
            request=httpx.Request("POST", str(url)),
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    client, sf = _make_client(monkeypatch)
    with sf() as s:
        s.add(Contact(phone_whatsapp="+919800000001", name="Suresh", lead_status="lead"))
        s.commit()

    resp = client.post("/integrations/chatwoot/sync")
    assert resp.status_code == 200
    assert resp.json()["synced"] == 1
    assert synced_urls[0].endswith("/api/v1/accounts/1/contacts")
