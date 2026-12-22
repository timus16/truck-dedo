"""Shared pytest fixtures for the studio service.

In-memory SQLite (StaticPool) + seeded vehicle/photo, env overrides, and a
TestClient with overridden FastAPI dependencies.
"""

import os
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from truckde_shared.config import get_settings
from truckde_shared.models import (
    Seller,
    Vehicle,
    VehiclePhoto,
    create_all,
)

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.deps import get_session, get_storage
from app.main import create_app
from app.storage import LocalStorage

VEHICLE_ID = uuid.UUID("c1000000-0000-4000-8000-000000000001")
SELLER_PHONE = "+15550000001"


def _seed(session) -> uuid.UUID:
    seller = Seller(name="Test Seller", phone_whatsapp=SELLER_PHONE, status="approved")
    session.add(seller)
    session.flush()
    vehicle = Vehicle(
        id=VEHICLE_ID,
        make="Volvo",
        model="FH16",
        year=2021,
        price_usd=145000.0,
        condition="used",
        location="Rotterdam, Netherlands",
        description="Flagship FH16 750.",
        status="available",
        seller_id=seller.id,
    )
    session.add(vehicle)
    session.add(
        VehiclePhoto(
            vehicle_id=VEHICLE_ID,
            url="/uploads/local/photo-1",
            caption="FH16 front",
            is_primary=True,
        )
    )
    session.commit()
    return VEHICLE_ID


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("AUTH_REQUIRED", "false")
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("LLM_SERVICE_URL", "http://llm-test:8000")
    monkeypatch.setenv("WHATSAPP_TOKEN", "")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("META_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("META_PAGE_ID", raising=False)
    monkeypatch.delenv("META_IG_USER_ID", raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture()
def engine():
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


@pytest.fixture()
def session(session_factory):
    sess = session_factory()
    yield sess
    sess.close()


@pytest.fixture()
def seeded_session(session):
    _seed(session)
    return session


@pytest.fixture()
def client(engine, session_factory):
    """TestClient wired to the seeded in-memory database."""

    with session_factory() as s:
        _seed(s)

    app = create_app()

    def override_get_session() -> Iterator:
        s = session_factory()
        try:
            yield s
        finally:
            s.close()

    upload_dir = os.environ.get("UPLOAD_DIR", "/app/data/uploads")
    app.dependency_overrides[get_session] = override_get_session
    app.dependency_overrides[get_storage] = lambda: LocalStorage(upload_dir)
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def publisher(engine, session_factory):
    """Publisher bound to the test settings with a dry-run WhatsApp client."""
    from app.agents.publisher import Publisher
    from truckde_shared.whatsapp import WhatsAppClient

    settings = get_settings()
    storage = LocalStorage(os.environ.get("UPLOAD_DIR", "/app/data/uploads"))
    return Publisher(settings, storage, whatsapp_client=WhatsAppClient("", ""))


@pytest.fixture()
def fake_whatsapp_client():
    class Fake:
        dry_run = False

        def send_text(self, to, body):
            return {"messages": [{"id": "msg_123"}]}

        def send_image(self, to, url, caption=None):
            return {"messages": [{"id": "msg_img"}]}

    return Fake()


@pytest.fixture()
def app_client(engine, session_factory):
    """Return a factory that builds a TestClient with extra dependency overrides."""

    @contextmanager
    def factory(overrides):
        with session_factory() as s:
            _seed(s)

        app = create_app()

        def override_get_session() -> Iterator:
            s = session_factory()
            try:
                yield s
            finally:
                s.close()

        upload_dir = os.environ.get("UPLOAD_DIR", "/app/data/uploads")
        app.dependency_overrides[get_session] = override_get_session
        app.dependency_overrides[get_storage] = lambda: LocalStorage(upload_dir)
        for key, value in overrides.items():
            app.dependency_overrides[key] = value
        with TestClient(app) as c:
            yield c
        app.dependency_overrides.clear()

    return factory
