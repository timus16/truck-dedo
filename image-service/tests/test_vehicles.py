"""GET /vehicles catalog tests."""

import uuid

# Mirrors the seed IDs in conftest.py; inlined because in a combined pytest
# run another suite's conftest can own the top-level ``conftest`` module name.
VOLVO_ID = uuid.UUID("b2000000-0000-4000-8000-000000000001")
MERC_ID = uuid.UUID("b2000000-0000-4000-8000-000000000002")
ISUZU_ID = uuid.UUID("b2000000-0000-4000-8000-000000000004")


def test_list_all(client):
    resp = client.get("/vehicles")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 3
    assert set(body[0].keys()) == {
        "id", "make", "model", "year", "price_usd", "status",
        "location", "primary_photo_url",
    }
    volvo = next(v for v in body if v["id"] == str(VOLVO_ID))
    assert volvo["primary_photo_url"] == "https://img.test/volvo-c"
    isuzu = next(v for v in body if v["id"] == str(ISUZU_ID))
    assert isuzu["primary_photo_url"] is None


def test_status_filter(client):
    resp = client.get("/vehicles", params={"status": "reserved"})
    assert resp.status_code == 200
    body = resp.json()
    assert [v["id"] for v in body] == [str(MERC_ID)]


def test_limit(client):
    resp = client.get("/vehicles", params={"limit": 2})
    assert resp.status_code == 200
    assert len(resp.json()) == 2


def test_order_created_at_desc(client):
    resp = client.get("/vehicles")
    ids = [v["id"] for v in resp.json()]
    assert ids == [str(ISUZU_ID), str(MERC_ID), str(VOLVO_ID)]
