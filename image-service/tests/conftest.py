"""Shared pytest fixtures: in-memory SQLite engine, seeded data, test client."""

import sys
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.deps import get_session
from app.main import app as module_app
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool
from truckde_shared.models import Vehicle, VehiclePhoto, create_all

VOLVO_ID = uuid.UUID("b2000000-0000-4000-8000-000000000001")
MERC_ID = uuid.UUID("b2000000-0000-4000-8000-000000000002")
ISUZU_ID = uuid.UUID("b2000000-0000-4000-8000-000000000004")


@pytest.fixture()
def engine():
    """In-memory SQLite engine with StaticPool so all sessions share one DB."""
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture()
def session_factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False)


def _ts(minutes_ago: int) -> datetime:
    """Fixed timestamp helper so created_at ordering is deterministic."""
    return datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)


def seed(session: Session) -> None:
    """Seed 3 vehicles + photos.

    Volvo: 3 photos, primary at sort_order=2 (tests is_primary-first ordering),
    one photo with a price override (tests price fallback vs override).
    Mercedes: reserved status, 3 photos, primary first.
    Isuzu: no photos at all (tests vehicle meta with empty images).
    """
    volvo = Vehicle(
        id=VOLVO_ID,
        make="Volvo",
        model="FH16",
        year=2021,
        price_usd=145000.00,
        condition="used",
        location="Rotterdam, Netherlands",
        description="Flagship FH16 750, full service history.",
        status="available",
        created_at=_ts(30),
    )
    merc = Vehicle(
        id=MERC_ID,
        make="Mercedes-Benz",
        model="Actros",
        year=2020,
        price_usd=120000.00,
        condition="used",
        location="Antwerp, Belgium",
        description="Actros 1845 LS, Euro 6.",
        status="reserved",
        created_at=_ts(20),
    )
    isuzu = Vehicle(
        id=ISUZU_ID,
        make="Isuzu",
        model="NPR",
        year=2022,
        price_usd=32000.00,
        condition="new",
        location="Nairobi, Kenya",
        description="NPR box truck, 3.5t GVW.",
        status="available",
        created_at=_ts(10),
    )
    session.add_all([volvo, merc, isuzu])
    session.add_all(
        [
            VehiclePhoto(
                vehicle_id=VOLVO_ID,
                url="https://img.test/volvo-a",
                caption="FH16 front",
                sort_order=0,
                is_primary=False,
            ),
            VehiclePhoto(
                vehicle_id=VOLVO_ID,
                url="https://img.test/volvo-b",
                caption="FH16 interior",
                price_usd=99999.50,
                sort_order=1,
                is_primary=False,
            ),
            VehiclePhoto(
                vehicle_id=VOLVO_ID,
                url="https://img.test/volvo-c",
                caption="FH16 primary",
                sort_order=2,
                is_primary=True,
            ),
            VehiclePhoto(
                vehicle_id=MERC_ID,
                url="https://img.test/merc-a",
                caption="Actros side",
                sort_order=0,
                is_primary=True,
            ),
            VehiclePhoto(
                vehicle_id=MERC_ID,
                url="https://img.test/merc-b",
                caption="Actros dash",
                sort_order=1,
                is_primary=False,
            ),
            VehiclePhoto(
                vehicle_id=MERC_ID,
                url="https://img.test/merc-c",
                caption="Actros tyres",
                sort_order=2,
                is_primary=False,
            ),
        ]
    )
    session.commit()


@pytest.fixture()
def client(engine, session_factory) -> Iterator[TestClient]:
    """TestClient wired to the seeded in-memory database."""
    with session_factory() as session:
        seed(session)

    app = module_app

    def override_get_session() -> Iterator[Session]:
        s = session_factory()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
