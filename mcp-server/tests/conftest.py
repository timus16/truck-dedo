"""Shared fixtures: sqlite engine seeded with 2 vehicles + photos."""

import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from truckde_shared.models import Vehicle, VehiclePhoto, create_all

VEHICLE_1_ID = "b2000000-0000-4000-8000-000000000001"
VEHICLE_2_ID = "b2000000-0000-4000-8000-000000000002"


@pytest.fixture()
def engine():
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    create_all(eng)
    with eng.begin() as conn:
        conn.execute(
            Vehicle.__table__.insert().values(
                id=uuid.UUID(VEHICLE_1_ID),
                make="Volvo",
                model="FH16",
                year=2021,
                price_usd=145000.00,
                mileage_km=320000,
                condition="used",
                transmission="automated manual",
                fuel="diesel",
                location="Rotterdam, Netherlands",
                description="Flagship FH16 750, full service history.",
                status="available",
            )
        )
        conn.execute(
            Vehicle.__table__.insert().values(
                id=uuid.UUID(VEHICLE_2_ID),
                make="Mercedes-Benz",
                model="Actros",
                year=2020,
                price_usd=120000.00,
                mileage_km=410000,
                condition="used",
                transmission="automated manual",
                fuel="diesel",
                location="Antwerp, Belgium",
                description="Actros 1845 LS, Euro 6, new tyres.",
                status="reserved",
            )
        )
        conn.execute(
            VehiclePhoto.__table__.insert().values(
                id=uuid.UUID("c3000000-0000-4000-8000-000000000002"),
                vehicle_id=uuid.UUID(VEHICLE_1_ID),
                url="https://picsum.photos/seed/truck1b/800/600",
                caption="FH16 cabin interior",
                sort_order=1,
                is_primary=False,
            )
        )
        conn.execute(
            VehiclePhoto.__table__.insert().values(
                id=uuid.UUID("c3000000-0000-4000-8000-000000000001"),
                vehicle_id=uuid.UUID(VEHICLE_1_ID),
                url="https://picsum.photos/seed/truck1a/800/600",
                caption="Volvo FH16 front view",
                sort_order=0,
                is_primary=True,
            )
        )
        conn.execute(
            VehiclePhoto.__table__.insert().values(
                id=uuid.UUID("c3000000-0000-4000-8000-000000000004"),
                vehicle_id=uuid.UUID(VEHICLE_2_ID),
                url="https://picsum.photos/seed/truck2a/800/600",
                caption="Mercedes-Benz Actros side",
                sort_order=0,
                is_primary=True,
            )
        )
    return eng