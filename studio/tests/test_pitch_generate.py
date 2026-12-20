import uuid

import httpx
import pytest

from app.repo import get_pitches

VEHICLE_ID = uuid.UUID("c1000000-0000-4000-8000-000000000001")


class _StubResponse:
    status_code = 200

    def raise_for_status(self):
        pass

    def json(self):
        return {"text": "Great Volvo FH16 for sale!", "backend": "stub"}


async def _fake_post(self, url, **kwargs):
    return _StubResponse()


async def _error_post(self, url, **kwargs):
    raise httpx.RequestError("boom", request=None)


def test_pitch_generate_stub(client, session_factory, monkeypatch):
    monkeypatch.setattr(httpx.AsyncClient, "post", _fake_post)
    resp = client.post("/pitches/generate", json={"vehicle_id": str(VEHICLE_ID)})
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 4
    for p in data:
        assert p["fallback"] is False
        assert p["status"] == "draft"
        assert p["body"]
        assert p["pitch_id"]
    with session_factory() as s:
        pitches = get_pitches(s)
        assert len(pitches) == 4
        assert {p.channel for p in pitches} == {"whatsapp", "facebook", "instagram", "generic"}


def test_pitch_generate_fallback(client, session_factory, monkeypatch):
    monkeypatch.setattr(httpx.AsyncClient, "post", _error_post)
    resp = client.post("/pitches/generate", json={"vehicle_id": str(VEHICLE_ID)})
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 4
    assert all(p["fallback"] is True for p in data)
    assert all("Reply to buy" in p["body"] for p in data)
