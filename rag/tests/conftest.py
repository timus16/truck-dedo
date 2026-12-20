"""Shared fixtures: sqlite engine (StaticPool) seeded with vehicles + photos."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from truckde_shared.models import Base, Vehicle, VehiclePhoto


def _seed(engine) -> None:
    with Session(engine) as session:
        v1 = Vehicle(
            id=uuid.UUID("b2000000-0000-4000-8000-000000000001"),
            make="Volvo", model="FH16", year=2021,
            price_usd=Decimal("145000.00"), mileage_km=320000, condition="used",
            transmission="automated manual", fuel="diesel",
            location="Rotterdam, Netherlands",
            description="Flagship FH16 750, full service history.",
            status="available",
        )
        v2 = Vehicle(
            id=uuid.UUID("b2000000-0000-4000-8000-000000000002"),
            make="Mercedes-Benz", model="Actros", year=2020,
            price_usd=Decimal("120000.00"), mileage_km=410000, condition="used",
            transmission="automated manual", fuel="diesel",
            location="Antwerp, Belgium",
            description="Actros 1845 LS, Euro 6, new tyres.",
            status="available",
        )
        v3 = Vehicle(
            id=uuid.UUID("b2000000-0000-4000-8000-000000000004"),
            make="Isuzu", model="NPR", year=2022,
            price_usd=Decimal("32000.00"), mileage_km=45000, condition="new",
            transmission="manual", fuel="diesel",
            location="Nairobi, Kenya",
            description="NPR box truck, 3.5t GVW, warranty included.",
            status="available",
        )
        session.add_all([v1, v2, v3])
        session.flush()
        session.add_all([
            VehiclePhoto(id=uuid.UUID("c3000000-0000-4000-8000-000000000001"),
                         vehicle_id=v1.id, url="https://example.com/1a.jpg",
                         caption="Volvo FH16 front view", sort_order=0, is_primary=True),
            VehiclePhoto(id=uuid.UUID("c3000000-0000-4000-8000-000000000002"),
                         vehicle_id=v1.id, url="https://example.com/1b.jpg",
                         caption="FH16 cabin interior", sort_order=1),
            VehiclePhoto(id=uuid.UUID("c3000000-0000-4000-8000-000000000004"),
                         vehicle_id=v2.id, url="https://example.com/2a.jpg",
                         caption="Mercedes-Benz Actros side", sort_order=0, is_primary=True),
            VehiclePhoto(id=uuid.UUID("c3000000-0000-4000-8000-000000000009"),
                         vehicle_id=v3.id, url="https://example.com/4a.jpg",
                         caption="Isuzu NPR box truck", sort_order=0, is_primary=True),
        ])
        session.commit()


@pytest.fixture()
def engine():
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(eng)
    _seed(eng)
    yield eng
    eng.dispose()


@pytest.fixture()
def index_path(tmp_path):
    return str(tmp_path / "faiss")