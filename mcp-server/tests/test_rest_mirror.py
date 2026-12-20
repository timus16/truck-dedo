"""Tests for the plain-REST mirror used by Rasa actions."""

import uuid

import pytest
from fastapi.testclient import TestClient
from mcp_server.app import app, set_engine
from truckde_shared.db import session_factory
from truckde_shared.models import SellerRequest

from tests.conftest import VEHICLE_1_ID


@pytest.fixture()
def client(engine):
    set_engine(engine)
    with TestClient(app) as c:
        yield c


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_get_vehicle_info_rest(client):
    r = client.post("/tools/get_vehicle_info", json={"query": "volvo"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["result"]["vehicle"]["id"] == VEHICLE_1_ID
    assert body["result"]["vehicle"]["make"] == "Volvo"


def test_get_vehicle_photos_rest(client):
    r = client.post("/tools/get_vehicle_photos", json={"vehicle_id": VEHICLE_1_ID})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["result"]["vehicle_id"] == VEHICLE_1_ID
    assert body["result"]["images"][0]["caption"] == "Volvo FH16 front view"


def test_join_transport_group_rest(client):
    r = client.post(
        "/tools/join_transport_group",
        json={"phone_whatsapp": "+15550106666", "name": "REST User", "location": "Lagos"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["result"]["status"] == "joined"
    assert body["result"]["phone_whatsapp"] == "+15550106666"


def test_get_location_rest_phone(client):
    r = client.post("/tools/get_location", json={"phone_whatsapp": "+15550000000"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["result"]["locations"] == []


def test_submit_seller_request_rest_creates_row(client, engine):
    r = client.post(
        "/tools/submit_seller_request",
        json={
            "phone_whatsapp": "+15550105555",
            "name": "REST Seller",
            "vehicle_details": "Scania R500 2019",
            "location": "Hamburg",
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["result"]["status"] == "new"
    request_id = body["result"]["request_id"]

    session = session_factory(engine)()
    try:
        row = session.get(SellerRequest, uuid.UUID(request_id))
        assert row is not None
        assert row.seller_name == "REST Seller"
        assert row.vehicle_make == "Scania R500 2019"
    finally:
        session.close()


def test_unknown_tool_404(client):
    r = client.post("/tools/no_such_tool", json={})
    assert r.status_code == 404
    body = r.json()
    assert body["ok"] is False
    assert body["error"] == "unknown tool"


def test_tool_error_dict_still_ok_true(client):
    # tool-level "errors" are business results, not transport failures
    r = client.post("/tools/get_vehicle_info", json={"query": "zzz-no-match"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["result"]["error"] == "vehicle not found"