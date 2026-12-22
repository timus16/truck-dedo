"""FastAPI dependencies for the studio service."""

import threading
from collections.abc import Iterator

import httpx
from sqlalchemy import Engine
from sqlalchemy.orm import Session
from truckde_shared.config import get_settings
from truckde_shared.db import make_engine, session_factory

from app.agents.pitch_generator import PitchGenerator
from app.agents.publisher import Publisher
from app.storage import build_storage

_engine: Engine | None = None
_engine_lock = threading.Lock()
_http_client: httpx.AsyncClient | None = None


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        with _engine_lock:
            if _engine is None:
                _engine = make_engine(get_settings().database_url)
    return _engine


def get_async_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(timeout=60)
    return _http_client


def get_session() -> Iterator[Session]:
    """Yield a Session bound to the global engine; close it afterwards."""
    session = session_factory(get_engine())()
    try:
        yield session
    finally:
        session.close()


def get_storage():
    return build_storage()


def get_pitch_generator() -> PitchGenerator:
    settings = get_settings()
    return PitchGenerator(settings, get_async_client())


def get_publisher() -> Publisher:
    settings = get_settings()
    return Publisher(settings, build_storage())
