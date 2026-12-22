"""Database engine and session helpers."""

import threading
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from truckde_shared.config import get_settings

_engine: Engine | None = None
_engine_lock = threading.Lock()
_factory_cache: dict[int, sessionmaker[Session]] = {}


def normalize_database_url(url: str) -> str:
    """Normalize postgres:// / postgresql:// URLs to use psycopg v3 driver."""
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


def make_engine(url: str) -> Engine:
    """Create an Engine; sqlite gets check_same_thread=False for tests."""
    normalized = normalize_database_url(url)
    if normalized.startswith("sqlite"):
        return create_engine(normalized, connect_args={"check_same_thread": False})
    return create_engine(normalized, pool_pre_ping=True, pool_size=5, max_overflow=10)


def session_factory(engine: Engine) -> sessionmaker[Session]:
    key = id(engine)
    factory = _factory_cache.get(key)
    if factory is None:
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        _factory_cache[key] = factory
    return factory


@contextmanager
def session_scope(engine: Engine):
    """Transactional scope: commit on success, rollback on error, always close."""
    session = session_factory(engine)()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _get_engine() -> Engine:
    global _engine
    if _engine is None:
        with _engine_lock:
            if _engine is None:
                _engine = make_engine(get_settings().database_url)
    return _engine


def get_session():
    """FastAPI dependency: yields a Session bound to the lazy global engine."""
    session = session_factory(_get_engine())()
    try:
        yield session
    finally:
        session.close()
