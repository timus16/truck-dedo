import os
import uuid

import pytest
from sqlalchemy import select

from app.deps import get_publisher, get_settings
from app.repo import create_pitch
from app.storage import LocalStorage
from app.agents.publisher import Publisher
from truckde_shared.models import KpiEvent, MessageEvent
from truckde_shared.whatsapp import WhatsAppClient

VEHICLE_ID = uuid.UUID("c1000000-0000-4000-8000-000000000001")


def _make_publisher(whatsapp_client):
    settings = get_settings()
    storage = LocalStorage(os.environ.get("UPLOAD_DIR", "/app/data/uploads"))
    return Publisher(settings, storage, whatsapp_client=whatsapp_client)


def test_publish_whatsapp_dry_run(app_client, session_factory):
    with session_factory() as s:
        pitch = create_pitch(s, VEHICLE_ID, "whatsapp", "Title", "Body text", images=["/uploads/local/photo-1"])
        pitch_id = str(pitch.id)
    overrides = {get_publisher: lambda: _make_publisher(WhatsAppClient("", ""))}
    with app_client(overrides) as c:
        resp = c.post(f"/publish/{pitch_id}", json={})
    assert resp.status_code == 200
    dists = resp.json()
    assert dists[0]["status"] == "sent"
    with session_factory() as s:
        outs = s.execute(select(MessageEvent).where(MessageEvent.direction == "out")).scalars().all()
        assert any(o.text == "Body text" for o in outs)
        kpis = s.execute(select(KpiEvent)).scalars().all()
        assert any(k.event_type == "photo_sent" for k in kpis)


def test_publish_whatsapp_real_client(app_client, session_factory, fake_whatsapp_client):
    with session_factory() as s:
        pitch = create_pitch(s, VEHICLE_ID, "whatsapp", "Title", "Body text")
        pitch_id = str(pitch.id)
    overrides = {get_publisher: lambda: _make_publisher(fake_whatsapp_client)}
    with app_client(overrides) as c:
        resp = c.post(f"/publish/{pitch_id}", json={})
    assert resp.status_code == 200
    dists = resp.json()
    assert dists[0]["status"] == "sent"
    assert dists[0]["provider_message_id"] == "msg_123"
