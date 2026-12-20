"""Root integration-test fixtures.

Shared SQLite engine (StaticPool), catalog seed data, settings overrides and
per-service TestClient factories for in-process cross-service testing.

image-service and llm-service both ship a top-level ``app`` package, so only
one can occupy ``sys.modules['app']`` at a time; each service's client fixture
evicts stale ``app*`` entries before importing that service's app (see
``_import_service_app``). Constants are exposed through fixtures, not imports:
in a combined pytest run another suite's conftest can own the top-level
``conftest`` module name, so ``from conftest import X`` is unreliable here.
"""

import importlib
import sys
import uuid
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

REPO_ROOT = Path(__file__).resolve().parents[1]
for _path in (
    REPO_ROOT,
    REPO_ROOT / "rasa",
    REPO_ROOT / "image-service",
    REPO_ROOT / "llm-service",
    REPO_ROOT / "mcp-server",
):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from truckde_shared.config import Settings, get_settings
from truckde_shared.models import (
    Vehicle,
    VehiclePhoto,
    create_all,
)

VOLVO_ID = uuid.UUID("b2000000-0000-4000-8000-000000000001")
MERC_ID = uuid.UUID("b2000000-0000-4000-8000-000000000002")

RASA_REPLY_TEXT = "Sure! Here are some trucks..."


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


def seed_catalog(engine: Engine) -> None:
    """Seed 2 vehicles + photos: Volvo (available, 2 photos) and
    Mercedes-Benz (available, 1 photo). The Volvo primary photo carries a
    price override; the secondary photo has none (price falls back to the
    vehicle price), mirroring production data shapes."""
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        volvo = Vehicle(
            id=VOLVO_ID,
            make="Volvo",
            model="FH16",
            year=2021,
            price_usd=Decimal("145000.00"),
            condition="used",
            location="Rotterdam, Netherlands",
            description="Flagship FH16 750, full service history.",
            status="available",
        )
        merc = Vehicle(
            id=MERC_ID,
            make="Mercedes-Benz",
            model="Actros",
            year=2020,
            price_usd=Decimal("120000.00"),
            condition="used",
            location="Antwerp, Belgium",
            description="Actros 1845 LS, Euro 6.",
            status="available",
        )
        session.add_all([volvo, merc])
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
                    caption="FH16 primary",
                    price_usd=Decimal("139500.00"),
                    sort_order=1,
                    is_primary=True,
                ),
                VehiclePhoto(
                    vehicle_id=MERC_ID,
                    url="https://img.test/merc-a",
                    caption="Actros side",
                    sort_order=0,
                    is_primary=True,
                ),
            ]
        )
        session.commit()


@pytest.fixture()
def vehicle_ids():
    """Seeded catalog ids as strings (fixture access avoids conftest imports)."""
    return {"volvo": str(VOLVO_ID), "merc": str(MERC_ID)}


@pytest.fixture()
def override_settings(monkeypatch):
    """Apply env-var overrides (e.g. DATABASE_URL=...) and refresh settings."""

    def _apply(**overrides):
        for key, value in overrides.items():
            monkeypatch.setenv(key.upper(), str(value))
        get_settings.cache_clear()
        return get_settings()

    yield _apply
    get_settings.cache_clear()


def _import_service_app(service_dir: Path):
    """Import ``<service_dir>/app/main.py`` as the top-level ``app`` package.

    Only one ``app`` package can be cached in ``sys.modules`` at a time, so
    stale ``app*`` entries from another service are evicted first. The
    returned module object (and its FastAPI ``app``) stay valid regardless of
    later evictions.
    """
    service = str(service_dir)
    while service in sys.path:
        sys.path.remove(service)
    sys.path.insert(0, service)
    for name in [n for n in sys.modules if n == "app" or n.startswith("app.")]:
        del sys.modules[name]
    return importlib.import_module("app.main")


@pytest.fixture()
def image_client(engine) -> Iterator[TestClient]:
    """image-service TestClient wired to the seeded sqlite engine."""
    mod = _import_service_app(REPO_ROOT / "image-service")
    seed_catalog(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    deps = importlib.import_module("app.deps")

    def override_get_session() -> Iterator[Session]:
        s = factory()
        try:
            yield s
        finally:
            s.close()

    mod.app.dependency_overrides[deps.get_session] = override_get_session
    with TestClient(mod.app) as client:
        yield client
    mod.app.dependency_overrides.clear()


@pytest.fixture()
def llm_client() -> Iterator[TestClient]:
    """llm-service TestClient forced onto the deterministic stub backend."""
    mod = _import_service_app(REPO_ROOT / "llm-service")
    app = mod.create_app(Settings(llm_backend="stub"))
    with TestClient(app) as client:
        yield client


@pytest.fixture()
def mcp_client(engine) -> Iterator[TestClient]:
    """mcp-server REST mirror TestClient wired to the seeded sqlite engine."""
    seed_catalog(engine)
    from mcp_server import app as mcp_app

    mcp_app.set_engine(engine)
    with TestClient(mcp_app.app) as client:
        yield client


class StubIndex:
    """Minimal index stand-in: rag.app only uses .search() and .size."""

    def __init__(self) -> None:
        self.metadata = [
            {
                "vehicle_id": str(VOLVO_ID),
                "text": "Volvo FH16 2021 | $145,000 | used | Rotterdam",
                "extra": {"make": "Volvo", "model": "FH16", "year": 2021},
            },
            {
                "vehicle_id": str(MERC_ID),
                "text": "Mercedes-Benz Actros 2020 | $120,000 | used | Antwerp",
                "extra": {"make": "Mercedes-Benz", "model": "Actros", "year": 2020},
            },
        ]

    @property
    def size(self) -> int:
        return len(self.metadata)

    def search(self, query_vector, top_k: int = 5):
        return [
            {
                "text": meta["text"],
                "score": 0.9,
                "vehicle_id": meta["vehicle_id"],
                "extra": meta["extra"],
            }
            for meta in self.metadata[:top_k]
        ]


@pytest.fixture()
def rag_client(engine) -> Iterator[TestClient]:
    """rag-service TestClient with a stub index + HashEncoder (no faiss/torch)."""
    import rag.app as rag_app
    from rag.embeddings import HashEncoder

    rag_app.app.state.index = StubIndex()
    rag_app.app.state.encoder = HashEncoder()
    rag_app.app.state.engine = engine
    rag_app.app.state.index_path = None
    with TestClient(rag_app.app) as client:
        yield client
    rag_app.app.state.index = None
    rag_app.app.state.encoder = None
    rag_app.app.state.engine = None


@pytest.fixture()
def rasa_reply_text():
    """The fixed reply text the mocked Rasa backend returns in e2e tests."""
    return RASA_REPLY_TEXT


@pytest.fixture()
def gateway_client(engine, monkeypatch) -> Iterator[TestClient]:
    """whatsapp-gateway TestClient: sqlite engine, mocked Rasa, dry-run sender.

    ``post_to_rasa`` returns a single text reply (RASA_REPLY_TEXT); the
    WhatsApp client is constructed with an empty token so it stays in dry-run
    mode (no network). Verify token is "verify-me", app secret empty.
    """
    import whatsapp_gateway.main as gw
    from truckde_shared.whatsapp import WhatsAppClient

    settings = get_settings()
    monkeypatch.setattr(settings, "whatsapp_verify_token", "verify-me", raising=False)
    monkeypatch.setattr(settings, "whatsapp_app_secret", "", raising=False)
    monkeypatch.setattr(settings, "whatsapp_token", "", raising=False)
    monkeypatch.setattr(settings, "rasa_url", "http://rasa.test", raising=False)
    monkeypatch.setattr(
        gw, "post_to_rasa", lambda phone, text: [{"text": RASA_REPLY_TEXT}]
    )
    monkeypatch.setattr(gw, "build_whatsapp_client", lambda: WhatsAppClient("", ""))
    gw.set_engine(engine)
    with TestClient(gw.app) as client:
        yield client
    gw.set_engine(None)
