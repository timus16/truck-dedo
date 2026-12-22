"""Comprehensive tests for Truck Dede cloud platform features:
- Auth / RBAC & fail-closed webhook HMAC verification
- Path traversal protection & upload validation
- Policy Box (versioning, rollback, forbidden terms, discount cap, escalation, working hours, sandbox)
- Multilingual detection & sales playbooks (English, Hindi, Hinglish)
- NVIDIA NIM tool-calling orchestrator (mocked HTTP) + offline fallback
- Social media sync (IG/FB images, videos, Reels) + WhatsApp rich media & >16MB fallback
- After-sales support desk (tickets, SLA, internal vs WhatsApp, resolve + CSAT)
- Overview KPIs & unified dashboard HTML rendering
"""

import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from app.agent.language import detect_language, format_price
from app.agent.orchestrator import SalesAgentOrchestrator
from app.auth import hash_password
from app.deps import get_session
from app.main import create_app
from app.models import ChatPolicy, SocialAccount, SocialMediaAsset, SupportTicket, User
from app.policy.engine import seed_defaults, validate_output
from app.social.sync import send_asset_to_whatsapp, sync_social_account
from app.storage import LocalStorage, R2Storage, sanitize_filename
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from truckde_shared.config import get_settings
from truckde_shared.models import Conversation, create_all
from truckde_shared.whatsapp import WhatsAppClient


def _make_client_and_db(monkeypatch, *, auth_required: bool = False, app_env: str = "test"):
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.setenv("AUTH_REQUIRED", "true" if auth_required else "false")
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-jwt-123456")
    monkeypatch.setenv("WHATSAPP_APP_SECRET", "wa-secret-test")
    monkeypatch.setenv("WHATSAPP_VERIFY_TOKEN", "wa-verify-test")
    monkeypatch.setenv("WHATSAPP_TOKEN", "")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    get_settings.cache_clear()

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_all(eng)
    sf = sessionmaker(bind=eng, expire_on_commit=False)
    with sf() as s:
        seed_defaults(s)

    app = create_app()

    def _override():
        with sf() as s:
            yield s

    app.dependency_overrides[get_session] = _override
    return TestClient(app), sf, eng


def test_language_detection_and_currency():
    assert detect_language("Hello, I need a Volvo truck in Mumbai") == "en"
    assert detect_language("नमस्ते, मुझे टाटा ट्रक का दाम बताइए") == "hi"
    assert detect_language("Namaste bhai, Volvo gadi ka video bhejo") == "hi-en"
    assert detect_language("Hola, quiero el precio del camion") == "es"
    assert format_price(2500000, "INR") == "₹25.00 Lakh"
    assert format_price(145000, "USD") == "$145,000"


def test_auth_rbac_and_protected_routes(monkeypatch):
    client, sf, _eng = _make_client_and_db(monkeypatch, auth_required=True)
    # Protected endpoints return 401 when unauthenticated
    assert client.get("/policies").status_code == 401
    assert client.get("/overview/kpis").status_code == 401
    assert client.get("/dashboard", follow_redirects=False).status_code == 302

    with sf() as s:
        s.add(
            User(
                email="admin@example.com",
                name="Boss",
                role="admin",
                password_hash=hash_password("StrongPass123!"),
                active=True,
            )
        )
        s.commit()

    # Wrong password rejected
    assert client.post("/auth/login", json={"email": "admin@example.com", "password": "wrong"}).status_code == 401
    # Correct login sets cookie and returns JWT
    resp = client.post("/auth/login", json={"email": "admin@example.com", "password": "StrongPass123!"})
    assert resp.status_code == 200
    assert resp.json()["user"]["role"] == "admin"
    assert client.get("/auth/me").status_code == 200
    assert client.get("/policies").status_code == 200
    assert client.get("/dashboard").status_code == 200


def test_storage_path_traversal_and_r2_shadow_fix(tmp_path):
    assert sanitize_filename("../../etc/passwd") == "passwd"
    ls = LocalStorage(tmp_path)
    url = ls.upload(b"ok", "abc/photo.jpg", "image/jpeg")
    assert url == "/uploads/abc/photo.jpg"
    assert ls.get_bytes("abc/photo.jpg") == b"ok"
    with pytest.raises(ValueError, match="Path traversal"):
        ls.upload(b"bad", "../../evil.txt", "text/plain")
    with pytest.raises(ValueError, match="Path traversal"):
        ls.get_bytes("../../etc/passwd")
    # R2Storage._client shadowing bug is fixed (_get_client is callable)
    r2 = R2Storage("https://r2.example", "k", "s", "bucket")
    assert callable(r2._get_client)


def test_policy_guardrails_versioning_rollback_and_sandbox(monkeypatch):
    client, sf, _eng = _make_client_and_db(monkeypatch)
    policies = client.get("/policies").json()
    assert len(policies) == 1
    pid = policies[0]["id"]

    # Update creates v2
    r = client.patch(f"/policies/{pid}", json={"max_discount_pct": 3.0, "forbidden_terms": ["guaranteed approval"]})
    assert r.status_code == 200
    assert r.json()["version"] == 2

    # Rollback to v1 creates v3
    rb = client.post(f"/policies/{pid}/rollback/1")
    assert rb.status_code == 200
    assert rb.json()["version"] == 3
    assert rb.json()["max_discount_pct"] == 5.0

    # Deterministic output validator blocks discount above cap & forbidden phrases
    with sf() as s:
        pol = s.get(ChatPolicy, uuid.UUID(pid))
        assert validate_output("We can give 20% discount today!", pol, "en").action == "block"
        assert validate_output("You have guaranteed approval on EMI!", pol, "en").action == "block"
        assert validate_output("Price is ₹25.00 Lakh with 3% discount.", pol, "en").action == "allow"

    # Sandbox escalation keyword detection
    sb = client.post("/policies/sandbox", json={"message": "This is fraud, I want a refund now!"})
    assert sb.status_code == 200
    assert sb.json()["action"] == "escalate"
    assert sb.json()["escalated"] is True

    # Sandbox Hinglish playbook selection
    sb_hi = client.post("/policies/sandbox", json={"message": "Namaste bhai, Volvo gadi ka reel bhejo"})
    assert sb_hi.status_code == 200
    assert sb_hi.json()["language"] == "hi-en"
    assert "Hinglish" in sb_hi.json()["strategy"]


def test_webhook_hmac_fail_closed_and_dedup(monkeypatch):
    client, sf, _eng = _make_client_and_db(monkeypatch, app_env="production")
    monkeypatch.setenv("WHATSAPP_APP_SECRET", "prod-secret")
    get_settings.cache_clear()

    # GET verify rejects wrong token
    assert client.get("/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=123").status_code == 403
    ok = client.get("/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=wa-verify-test&hub.challenge=abc")
    assert ok.status_code == 200 and ok.text == "abc"

    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "contacts": [{"wa_id": "919876543210", "profile": {"name": "Raj"}}],
                            "messages": [
                                {"id": "wamid.TEST001", "from": "919876543210", "type": "text", "text": {"body": "Hi, Volvo truck price?"}}
                            ],
                        }
                    }
                ]
            }
        ]
    }
    raw = json.dumps(payload).encode()
    # Missing signature rejected
    assert client.post("/webhooks/whatsapp", content=raw).status_code == 403

    sig = "sha256=" + hmac.new(b"prod-secret", raw, hashlib.sha256).hexdigest()
    r1 = client.post("/webhooks/whatsapp", content=raw, headers={"X-Hub-Signature-256": sig})
    assert r1.status_code == 200
    assert r1.json()["processed"] == 1

    # Duplicate wamid is skipped
    r2 = client.post("/webhooks/whatsapp", content=raw, headers={"X-Hub-Signature-256": sig})
    assert r2.status_code == 200
    assert r2.json()["processed"] == 0

    with sf() as s:
        conv = s.execute(select(Conversation).where(Conversation.phone_whatsapp == "919876543210")).scalar_one()
        assert conv.detected_language == "en"


@pytest.mark.anyio
async def test_nvidia_nim_tool_calling_orchestrator(monkeypatch):
    _client, sf, _eng = _make_client_and_db(monkeypatch)
    monkeypatch.setenv("LLM_API_KEY", "nvapi-fake-key")
    monkeypatch.setenv("LLM_BACKEND", "remote")
    get_settings.cache_clear()

    call_count = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        call_count["n"] += 1
        if call_count["n"] == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {
                                            "name": "get_vehicle_media",
                                            "arguments": json.dumps({"media_type": "reel"}),
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "Here is our latest truck Reel!"}}]},
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        with sf() as s:
            s.add(
                SocialMediaAsset(
                    platform="instagram",
                    external_media_id="reel_99",
                    media_type="reel",
                    title="Tata Prima Reel",
                    permalink="https://instagram.com/reel/abc",
                )
            )
            s.commit()
            orch = SalesAgentOrchestrator(get_settings(), http_client)
            res = await orch.run_turn(
                session=s,
                user_text="Send me a reel please",
                phone_whatsapp="+919999999999",
                sandbox=True,
            )
    assert res["backend"].startswith("nvidia_nim:")
    assert len(res["tool_calls"]) == 1
    assert res["tool_calls"][0]["name"] == "get_vehicle_media"
    assert len(res["media"]) == 1
    assert res["media"][0]["media_type"] == "reel"


@pytest.mark.anyio
async def test_social_sync_and_whatsapp_reel_fallback(monkeypatch):
    _client, sf, _eng = _make_client_and_db(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": "ig_reel_1",
                        "caption": "Tata Prima Walkaround",
                        "media_type": "VIDEO",
                        "media_product_type": "REELS",
                        "media_url": "https://cdn.example/reel1.mp4",
                        "thumbnail_url": "https://cdn.example/thumb1.jpg",
                        "permalink": "https://instagram.com/reel/1",
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        with sf() as s:
            acct = SocialAccount(platform="instagram", account_name="@td", external_id="123", access_token="tok")
            s.add(acct)
            s.commit()
            res = await sync_social_account(s, acct, mirror_media=False, http_client=http_client)
            assert res["synced"] == 1
            asset = s.execute(select(SocialMediaAsset)).scalar_one()
            assert asset.media_type == "reel"

            # Direct video send when under 16 MB
            wa = WhatsAppClient(token="", phone_number_id="")
            r_direct = send_asset_to_whatsapp(wa, "+919876543210", asset)
            assert r_direct["mode"] == "direct_video"

            # Permalink fallback when > 16 MB
            asset.size_bytes = 25 * 1024 * 1024
            r_fb = send_asset_to_whatsapp(wa, "+919876543210", asset)
            assert r_fb["mode"] == "thumbnail_permalink_fallback"


def test_after_sales_tickets_sla_and_csat(monkeypatch):
    client, sf, _eng = _make_client_and_db(monkeypatch)
    t = client.post(
        "/support/tickets",
        json={"subject": "RC transfer pending", "category": "documents", "priority": "high"},
    )
    assert t.status_code == 201
    tid = t.json()["id"]

    # Simulate SLA breach
    with sf() as s:
        row = s.get(SupportTicket, uuid.UUID(tid))
        row.sla_due_at = datetime.now(UTC) - timedelta(hours=2)
        s.commit()

    summary = client.get("/support/summary").json()
    assert summary["open"] == 1
    assert summary["sla_breached"] == 1

    # Add internal note
    m = client.post(f"/support/tickets/{tid}/messages", json={"body": "Checked with RTO", "is_internal": True})
    assert m.status_code == 201
    assert m.json()["sent_whatsapp"] is False

    # Resolve + CSAT
    r = client.post(f"/support/tickets/{tid}/resolve")
    assert r.status_code == 200 and r.json()["status"] == "resolved"
    c = client.post(f"/support/tickets/{tid}/csat", json={"score": 5, "comment": "Super fast!"})
    assert c.status_code == 200 and c.json()["csat_score"] == 5

    # Overview KPIs reflect ticket CSAT
    kpis = client.get("/overview/kpis").json()
    assert kpis["avg_csat"] == 5.0


def test_whatsapp_v23_bsuid_and_status_webhook(monkeypatch):
    from app.models import Distribution, Pitch

    assert WhatsAppClient._recipient_fields("15551234567") == {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": "15551234567",
    }
    assert WhatsAppClient._recipient_fields("IN.1234567890", bsuid=True) == {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "recipient": "IN.1234567890",
    }

    client, sf, _eng = _make_client_and_db(monkeypatch, app_env="production")
    monkeypatch.setenv("WHATSAPP_APP_SECRET", "prod-secret")
    get_settings.cache_clear()

    with sf() as s:
        pitch = Pitch(channel="whatsapp", title="T", body="B", status="sent")
        s.add(pitch)
        s.flush()
        s.add(
            Distribution(
                pitch_id=pitch.id,
                channel="whatsapp",
                target="919876543210",
                status="sent",
                provider_message_id="wamid.STATUS01",
            )
        )
        s.commit()

    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "statuses": [
                                {"id": "wamid.STATUS01", "status": "delivered", "recipient_id": "919876543210"}
                            ]
                        }
                    }
                ]
            }
        ]
    }
    raw = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(b"prod-secret", raw, hashlib.sha256).hexdigest()
    res = client.post("/webhooks/whatsapp", content=raw, headers={"X-Hub-Signature-256": sig})
    assert res.status_code == 200

    with sf() as s:
        dist = s.execute(select(Distribution).where(Distribution.provider_message_id == "wamid.STATUS01")).scalar_one()
        assert dist.status == "delivered"

