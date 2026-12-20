"""FastAPI dependencies for the studio service."""

import httpx
from collections.abc import Iterator
from sqlalchemy import Engine
from sqlalchemy.orm import Session
from truckde_shared.config import get_settings
from truckde_shared.db import make_engine, session_factory

from app.agents.pitch_generator import PitchGenerator
from app.agents.publisher import Publisher
from app.storage import build_storage

_engine: Engine | None = None


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = make_engine(get_settings().database_url)
    return _engine


def get_session() -> Iterator[Session]:
    """Yield a Session bound to the global engine; close it afterwards.

    Tests override this dependency via app.dependency_overrides.
    """
    session = session_factory(get_engine())()
    try:
        yield session
    finally:
        session.close()


def get_storage():
    return build_storage()


def get_pitch_generator() -> PitchGenerator:
    settings = get_settings()
    return PitchGenerator(settings, httpx.AsyncClient(timeout=60))


def get_publisher() -> Publisher:
    settings = get_settings()
    return Publisher(settings, build_storage())
