"""Tests for MCP client connections, JSON-RPC 2.0 protocol, and live reply tools."""

import json

from app.deps import get_session
from app.main import create_app
from app.models import PolicyAuditLog, SocialMediaAsset, SupportTicket
from app.policy.engine import seed_defaults
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from truckde_shared.config import get_settings
from truckde_shared.models import Conversation, Deal, MessageEvent, create_all


def _setup_mcp_client(monkeypatch, *, auth_required: bool = True):
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("AUTH_REQUIRED", "true" if auth_required else "false")
    monkeypatch.setenv("INTERNAL_API_TOKEN", "mcp-secret-token-1234567890")
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-jwt-1234567890")
    monkeypatch.setenv("WHATSAPP_TOKEN", "")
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
                external_media_id="reel_mcp_1",
                media_type="reel",
                title="Volvo FH16 Yard Reel",
                permalink="https://instagram.com/reel/volvo-fh16",
            )
        )
        s.commit()

    app = create_app()

    def _override():
        with sf() as s:
            yield s

    app.dependency_overrides[get_session] = _override
    return TestClient(app), sf


def test_mcp_auth_and_jsonrpc_handshake(monkeypatch):
    client, _sf = _setup_mcp_client(monkeypatch, auth_required=True)

    # Unauthenticated MCP requests are rejected
    assert client.get("/mcp/tools").status_code == 401
    assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"}).status_code == 401

    headers = {"X-MCP-Token": "mcp-secret-token-1234567890"}
    init_resp = client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
    )
    assert init_resp.status_code == 200
    assert init_resp.json()["result"]["serverInfo"]["name"] == "truck-dede-mcp"

    list_resp = client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    )
    assert list_resp.status_code == 200
    names = {t["name"] for t in list_resp.json()["result"]["tools"]}
    assert {"connect_client_channel", "list_client_connections", "live_reply", "get_active_policy"}.issubset(names)


def test_mcp_connect_client_and_live_reply_flow(monkeypatch):
    client, sf = _setup_mcp_client(monkeypatch, auth_required=True)
    headers = {"Authorization": "Bearer mcp-secret-token-1234567890"}

    # 1. Connect WhatsApp & Instagram client channels via MCP JSON-RPC
    r_wa = client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {
                "name": "connect_client_channel",
                "arguments": {
                    "platform": "whatsapp",
                    "account_name": "Truck Dede Main WA",
                    "external_id": "123456789012345",
                    "access_token": "wa_tok_test",
                },
            },
        },
    )
    assert r_wa.status_code == 200
    wa_data = json.loads(r_wa.json()["result"]["content"][0]["text"])
    assert wa_data["ok"] is True
    assert wa_data["webhook_url"].endswith("/webhooks/whatsapp")

    r_list = client.post("/mcp/tools/list_client_connections", headers=headers, json={})
    assert r_list.status_code == 200
    assert len(r_list.json()["connections"]) == 1

    # 2. Trigger live_reply in Hinglish via MCP
    r_reply = client.post(
        "/mcp/tools/live_reply",
        headers=headers,
        json={
            "phone_or_id": "+919876543210",
            "message": "Namaste bhai, Volvo gadi ka reel bhejo",
            "channel": "whatsapp",
            "send": True,
        },
    )
    assert r_reply.status_code == 200
    body = r_reply.json()
    assert body["ok"] is True
    assert body["delivered"] is True
    assert body["language"] == "hi-en"
    assert len(body["media"]) >= 1

    with sf() as s:
        events = s.scalars(select(MessageEvent)).all()
        assert len(events) == 2  # inbound + outbound
        audits = s.scalars(select(PolicyAuditLog)).all()
        assert len(audits) == 1

    # 3. Escalation pauses AI; subsequent live_reply skips
    r_esc = client.post(
        "/mcp/tools/live_reply",
        headers=headers,
        json={
            "phone_or_id": "+919876543210",
            "message": "I want a refund and talk to manager",
            "channel": "whatsapp",
            "send": True,
        },
    )
    assert r_esc.status_code == 200
    assert r_esc.json()["escalated"] is True

    r_paused = client.post(
        "/mcp/tools/live_reply",
        headers=headers,
        json={
            "phone_or_id": "+919876543210",
            "message": "Hello?",
            "channel": "whatsapp",
            "send": True,
        },
    )
    assert r_paused.status_code == 200
    assert r_paused.json()["skipped"] is True

    with sf() as s:
        conv = s.execute(select(Conversation).where(Conversation.phone_whatsapp == "+919876543210")).scalar_one()
        assert conv.ai_paused is True


def test_mcp_crm_deal_and_support_ticket(monkeypatch):
    client, sf = _setup_mcp_client(monkeypatch, auth_required=True)
    headers = {"X-MCP-Token": "mcp-secret-token-1234567890"}

    d_resp = client.post(
        "/mcp/tools/upsert_crm_deal",
        headers=headers,
        json={"phone_whatsapp": "+919811112222", "title": "Tata Prima Fleet", "value_usd": 3200000, "stage": "Qualified"},
    )
    assert d_resp.status_code == 200
    assert d_resp.json()["ok"] is True

    t_resp = client.post(
        "/mcp/tools/create_after_sales_ticket",
        headers=headers,
        json={"phone_whatsapp": "+919811112222", "subject": "RC transfer update", "category": "documents"},
    )
    assert t_resp.status_code == 200
    assert t_resp.json()["ok"] is True

    with sf() as s:
        assert len(s.scalars(select(Deal)).all()) == 1
        assert len(s.scalars(select(SupportTicket)).all()) == 1
