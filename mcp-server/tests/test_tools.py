"""Unit tests for the 5 pure tool functions on sqlite."""

import uuid
from datetime import datetime, timezone

from mcp_server import tools
from sqlalchemy import select
from truckde_shared.db import session_factory
from truckde_shared.models import (
    KpiEvent,
    SellerRequest,
    TransportGroupMember,
    UserLocation,
)

from tests.conftest import VEHICLE_1_ID, VEHICLE_2_ID


def test_get_vehicle_info_by_id(engine):
    result = tools.get_vehicle_info(engine, vehicle_id=VEHICLE_1_ID)
    assert "vehicle" in result
    v = result["vehicle"]
    assert v["id"] == VEHICLE_1_ID
    assert v["make"] == "Volvo"
    assert v["model"] == "FH16"
    assert v["year"] == 2021
    assert v["price_usd"] == 145000.0
    assert v["status"] == "available"


def test_get_vehicle_info_by_query(engine):
    result = tools.get_vehicle_info(engine, query="actros")
    assert result["vehicle"]["id"] == VEHICLE_2_ID
    assert result["vehicle"]["make"] == "Mercedes-Benz"


def test_get_vehicle_info_prefers_available(engine):
    # Both vehicles match "manual" via description? no; use query matching both:
    result = tools.get_vehicle_info(engine, query="20")  # matches years? no, description text
    # Instead: match both vehicles by common term "diesel"? descriptions differ.
    # Use empty-ish match that hits both: query "e" matches make/model of both.
    result = tools.get_vehicle_info(engine, query="e")
    # Volvo FH16 (available) should win over Actros (reserved)
    assert result["vehicle"]["status"] == "available"
    assert result["vehicle"]["id"] == VEHICLE_1_ID


def test_get_vehicle_info_not_found(engine):
    assert tools.get_vehicle_info(engine, vehicle_id="00000000-0000-0000-0000-000000000099") == {
        "error": "vehicle not found"
    }
    assert tools.get_vehicle_info(engine, query="nonexistent-xyz") == {
        "error": "vehicle not found"
    }
    assert tools.get_vehicle_info(engine) == {"error": "vehicle not found"}


def test_get_vehicle_photos_order_and_limit(engine):
    result = tools.get_vehicle_photos(engine, vehicle_id=VEHICLE_1_ID)
    assert result["vehicle_id"] == VEHICLE_1_ID
    imgs = result["images"]
    assert len(imgs) == 2
    # primary first
    assert imgs[0]["caption"] == "Volvo FH16 front view"
    assert imgs[0]["url"].endswith("truck1a/800/600")
    assert imgs[1]["caption"] == "FH16 cabin interior"
    assert all("price_usd" in i and "caption" in i and "url" in i for i in imgs)


def test_get_vehicle_photos_limit(engine):
    result = tools.get_vehicle_photos(engine, vehicle_id=VEHICLE_1_ID, limit=1)
    assert len(result["images"]) == 1
    assert result["images"][0]["caption"] == "Volvo FH16 front view"


def test_get_vehicle_photos_missing(engine):
    result = tools.get_vehicle_photos(engine, vehicle_id="00000000-0000-0000-0000-000000000099")
    assert "error" in result


def test_submit_seller_request_inserts_row_and_event(engine):
    result = tools.submit_seller_request(
        engine,
        phone_whatsapp="+15550109999",
        name="Test Seller",
        vehicle_details="Volvo FM 2017",
        location="Accra, Ghana",
        notes="nice truck",
        photos=["https://example.com/a.jpg"],
    )
    assert result["status"] == "new"
    assert result["request_id"]

    session = session_factory(engine)()
    try:
        row = session.get(SellerRequest, uuid.UUID(result["request_id"]))
        assert row is not None

        assert row.phone_whatsapp == "+15550109999"
        assert row.seller_name == "Test Seller"
        assert row.vehicle_make == "Volvo FM 2017"
        assert row.location == "Accra, Ghana"
        assert row.status == "new"

        ev = session.execute(
            select(KpiEvent).where(
                KpiEvent.event_type == "seller_request",
                KpiEvent.phone_whatsapp == "+15550109999",
            )
        ).scalars().one()
        assert ev.event_metadata["request_id"] == result["request_id"]
        assert ev.event_metadata["name"] == "Test Seller"
    finally:
        session.close()


def test_join_transport_group_insert_then_idempotent(engine):
    r1 = tools.join_transport_group(
        engine, phone_whatsapp="+15550108888", name="First Name", location="Kumasi"
    )
    assert r1["status"] == "joined"
    assert r1["phone_whatsapp"] == "+15550108888"
    assert r1["member_id"]

    session = session_factory(engine)()
    try:
        evs = session.execute(
            select(KpiEvent).where(KpiEvent.event_type == "group_join")
        ).scalars().all()
        assert len(evs) == 1
        assert evs[0].event_metadata["member_id"] == r1["member_id"]
    finally:
        session.close()

    # second call: same member_id, name/location updated, active=True
    r2 = tools.join_transport_group(
        engine, phone_whatsapp="+15550108888", name="Updated Name", location="Accra"
    )
    assert r2["member_id"] == r1["member_id"]

    session = session_factory(engine)()
    try:
        members = session.execute(
            select(TransportGroupMember).where(
                TransportGroupMember.phone_whatsapp == "+15550108888"
            )
        ).scalars().all()
        assert len(members) == 1
        assert members[0].name == "Updated Name"
        assert members[0].location == "Accra"
        assert members[0].active is True

        evs = session.execute(
            select(KpiEvent).where(KpiEvent.event_type == "group_join")
        ).scalars().all()
        assert len(evs) == 2
    finally:
        session.close()


def test_get_location_by_phone(engine):
    with engine.begin() as conn:
        conn.execute(
            UserLocation.__table__.insert().values(
                phone_whatsapp="+15550107777",
                vehicle_id=None,
                lat=5.6037,
                lng=-0.1870,
                address="Kumasi, Ghana",
                source="whatsapp",
                created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            )
        )
        conn.execute(
            UserLocation.__table__.insert().values(
                phone_whatsapp="+15550107777",
                vehicle_id=None,
                lat=6.70,
                lng=-1.60,
                address="Tamale, Ghana",
                source="manual",
                created_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
            )
        )
    result = tools.get_location(engine, phone_whatsapp="+15550107777")
    assert result["phone_whatsapp"] == "+15550107777"
    locs = result["locations"]
    assert len(locs) == 2
    for loc in locs:
        assert set(loc.keys()) == {"lat", "lng", "address", "source", "created_at"}
    # most recent first
    assert locs[0]["address"] == "Tamale, Ghana"


def test_get_location_by_vehicle(engine):
    with engine.begin() as conn:
        conn.execute(
            UserLocation.__table__.insert().values(
                phone_whatsapp=None,
                vehicle_id=uuid.UUID(VEHICLE_1_ID),
                lat=51.9244,
                lng=4.4777,
                address="Waalhaven, Rotterdam",
                source="whatsapp",
            )
        )
    result = tools.get_location(engine, vehicle_id=VEHICLE_1_ID)
    assert result["vehicle_id"] == VEHICLE_1_ID
    assert result["vehicle_location"] == "Rotterdam, Netherlands"
    assert len(result["locations"]) == 1
    assert result["locations"][0]["address"] == "Waalhaven, Rotterdam"


def test_get_location_no_args_error(engine):
    assert tools.get_location(engine) == {"error": "provide phone_whatsapp or vehicle_id"}