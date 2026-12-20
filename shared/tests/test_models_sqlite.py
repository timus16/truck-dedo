"""Tests for ORM models on SQLite."""

import uuid
from decimal import Decimal

from truckde_shared.db import make_engine, session_scope
from truckde_shared.models import (
    Conversation,
    FollowUp,
    KpiEvent,
    Seller,
    SellerRequest,
    Vehicle,
    VehiclePhoto,
    create_all,
)


def test_create_and_query(tmp_path):
    db_path = tmp_path / "test.db"
    engine = make_engine(f"sqlite:///{db_path}")
    create_all(engine)

    seller_id = uuid.uuid4()
    vehicle_id = uuid.uuid4()
    conv_id = uuid.uuid4()

    with session_scope(engine) as session:
        seller = Seller(id=seller_id, name="Acme Trucks", phone_whatsapp="+15550000001")
        session.add(seller)

        vehicle = Vehicle(
            id=vehicle_id,
            make="Volvo",
            model="FH16",
            year=2021,
            price_usd=Decimal("145000.00"),
            condition="used",
            status="available",
            seller_id=seller_id,
        )
        session.add(vehicle)

        photo = VehiclePhoto(
            vehicle_id=vehicle_id,
            url="https://example.com/photo.jpg",
            caption="Front view",
            is_primary=True,
        )
        session.add(photo)

        sr = SellerRequest(
            phone_whatsapp="+15550000002",
            seller_name="John",
            vehicle_make="Volvo",
            vehicle_model="FM",
            vehicle_year=2017,
            price_expectation=Decimal("45000.00"),
            photos=["https://example.com/p1.jpg"],
            status="new",
        )
        session.add(sr)

        conv = Conversation(
            id=conv_id,
            phone_whatsapp="+15550000001",
            state={"stage": "buyer"},
            last_intent="request_photos",
        )
        session.add(conv)

        fu = FollowUp(
            conversation_id=conv_id,
            phone_whatsapp="+15550000001",
            template="photo_request_followup",
            status="pending",
            attempts=0,
        )
        session.add(fu)

        kpi = KpiEvent(
            event_type="reply",
            conversation_id=conv_id,
            phone_whatsapp="+15550000001",
            event_metadata={"intent": "greet"},
        )
        session.add(kpi)

    with session_scope(engine) as session:
        v = session.get(Vehicle, vehicle_id)
        assert v is not None
        assert v.make == "Volvo"
        assert v.seller is not None
        assert v.seller.name == "Acme Trucks"
        assert len(v.photos) == 1
        assert v.photos[0].url == "https://example.com/photo.jpg"
        assert v.photos[0].is_primary is True
        assert v.price_usd == Decimal("145000.00")

        s = session.get(Seller, seller_id)
        assert len(s.vehicles) == 1

        c = session.get(Conversation, conv_id)
        assert c is not None
        assert c.state == {"stage": "buyer"}
        assert c.phone_whatsapp == "+15550000001"

        f = session.query(FollowUp).filter_by(conversation_id=conv_id).first()
        assert f is not None
        assert f.status == "pending"

        k = session.query(KpiEvent).filter_by(event_type="reply").first()
        assert k is not None
        assert k.event_metadata == {"intent": "greet"}
        assert k.phone_whatsapp == "+15550000001"

        r = session.query(SellerRequest).first()
        assert r is not None
        assert r.status == "new"
        assert r.photos == ["https://example.com/p1.jpg"]
        assert isinstance(r.vehicle_year, int)
