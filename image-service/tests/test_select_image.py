"""POST /select_image behaviour tests."""

import uuid

# Mirrors the seed IDs in conftest.py; inlined because in a combined pytest
# run another suite's conftest can own the top-level ``conftest`` module name.
VOLVO_ID = uuid.UUID("b2000000-0000-4000-8000-000000000001")
MERC_ID = uuid.UUID("b2000000-0000-4000-8000-000000000002")
ISUZU_ID = uuid.UUID("b2000000-0000-4000-8000-000000000004")


def test_select_by_vehicle_id_exact_shape(client):
    resp = client.post("/select_image", json={"vehicle_id": str(VOLVO_ID)})
    assert resp.status_code == 200
    body = resp.json()
    assert set(body.keys()) == {"vehicle_id", "make", "model", "images"}
    assert body["vehicle_id"] == str(VOLVO_ID)
    assert body["make"] == "Volvo"
    assert body["model"] == "FH16"
    assert len(body["images"]) == 3
    for img in body["images"]:
        assert set(img.keys()) == {"url", "caption", "price_usd"}


def test_photo_ordering_primary_first(client):
    resp = client.post("/select_image", json={"vehicle_id": str(VOLVO_ID)})
    urls = [img["url"] for img in resp.json()["images"]]
    assert urls == [
        "https://img.test/volvo-c",
        "https://img.test/volvo-a",
        "https://img.test/volvo-b",
    ]


def test_price_override_and_fallback(client):
    resp = client.post("/select_image", json={"vehicle_id": str(VOLVO_ID)})
    prices = {img["url"]: img["price_usd"] for img in resp.json()["images"]}
    assert prices["https://img.test/volvo-b"] == 99999.50
    assert prices["https://img.test/volvo-a"] == 145000.00
    assert prices["https://img.test/volvo-c"] == 145000.00


def test_select_by_query_keyword(client):
    resp = client.post("/select_image", json={"query": "actros"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["vehicle_id"] == str(MERC_ID)
    assert body["make"] == "Mercedes-Benz"
    assert len(body["images"]) == 3


def test_query_matches_description(client):
    resp = client.post("/select_image", json={"query": "box truck"})
    assert resp.status_code == 200
    assert resp.json()["vehicle_id"] == str(ISUZU_ID)


def test_random_fallback_when_both_null(client):
    resp = client.post("/select_image", json={})
    assert resp.status_code == 200
    body = resp.json()
    assert body["vehicle_id"] in {str(VOLVO_ID), str(ISUZU_ID)}


def test_count_clamping(client):
    r0 = client.post("/select_image", json={"vehicle_id": str(VOLVO_ID), "count": 0})
    assert r0.status_code == 200
    assert len(r0.json()["images"]) == 1
    r100 = client.post("/select_image", json={"vehicle_id": str(VOLVO_ID), "count": 100})
    assert r100.status_code == 200
    assert len(r100.json()["images"]) == 3


def test_unknown_vehicle_id_404(client):
    resp = client.post(
        "/select_image", json={"vehicle_id": "11111111-2222-3333-4444-555555555555"}
    )
    assert resp.status_code == 404
    assert resp.json() == {"detail": "vehicle not found"}


def test_malformed_vehicle_id_404(client):
    resp = client.post("/select_image", json={"vehicle_id": "not-a-uuid"})
    assert resp.status_code == 404
    assert resp.json() == {"detail": "vehicle not found"}


def test_vehicle_with_no_photos(client):
    resp = client.post("/select_image", json={"vehicle_id": str(ISUZU_ID)})
    assert resp.status_code == 200
    body = resp.json()
    assert body["vehicle_id"] == str(ISUZU_ID)
    assert body["make"] == "Isuzu"
    assert body["model"] == "NPR"
    assert body["images"] == []
