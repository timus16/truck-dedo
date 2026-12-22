import os
import uuid

import httpx
from app.agents.publisher import Publisher
from app.deps import get_publisher, get_settings
from app.repo import create_pitch
from app.storage import LocalStorage
from truckde_shared.whatsapp import WhatsAppClient

VEHICLE_ID = uuid.UUID("c1000000-0000-4000-8000-000000000001")


class _MediaResp:
    status_code = 200

    def raise_for_status(self):
        pass

    def json(self):
        return {"id": "creation_1"}


class _PublishResp:
    status_code = 200

    def raise_for_status(self):
        pass

    def json(self):
        return {"id": "publish_1"}


async def _social_post(self, url, **kwargs):
    if "/media_publish" in url:
        return _PublishResp()
    if "/media" in url:
        return _MediaResp()
    return _PublishResp()


def _make_publisher(whatsapp_client):
    settings = get_settings()
    storage = LocalStorage(os.environ.get("UPLOAD_DIR", "/app/data/uploads"))
    return Publisher(settings, storage, whatsapp_client=whatsapp_client)


def test_publish_social_draft_only(app_client, session_factory, monkeypatch):
    monkeypatch.setenv("META_ACCESS_TOKEN", "")
    monkeypatch.delenv("META_PAGE_ID", raising=False)
    monkeypatch.delenv("META_IG_USER_ID", raising=False)
    with session_factory() as s:
        pitch = create_pitch(s, VEHICLE_ID, "facebook", "T", "Body", images=["https://example.com/img.jpg"])
        pitch_id = str(pitch.id)
    overrides = {get_publisher: lambda: _make_publisher(WhatsAppClient("", ""))}
    with app_client(overrides) as c:
        resp = c.post(f"/publish/{pitch_id}", json={})
    assert resp.status_code == 200
    assert resp.json()["status"] == "draft-only"


def test_publish_social_with_creds(app_client, session_factory, monkeypatch):
    monkeypatch.setenv("META_ACCESS_TOKEN", "tok")
    monkeypatch.setenv("META_IG_USER_ID", "ig_1")
    monkeypatch.delenv("META_PAGE_ID", raising=False)
    monkeypatch.setattr(httpx.AsyncClient, "post", _social_post)
    with session_factory() as s:
        pitch = create_pitch(s, VEHICLE_ID, "instagram", "T", "Body", images=["https://example.com/img.jpg"])
        pitch_id = str(pitch.id)
    overrides = {get_publisher: lambda: _make_publisher(WhatsAppClient("", ""))}
    with app_client(overrides) as c:
        resp = c.post(f"/publish/{pitch_id}", json={})
    assert resp.status_code == 200
    d = resp.json()
    assert d["status"] == "sent"
    assert d["provider_message_id"] == "publish_1"
