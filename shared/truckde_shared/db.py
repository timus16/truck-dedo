"""Database engine and session helpers."""

from contextlib import contextmanager

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from truckde_shared.config import get_settings

_engine: Engine | None = None


def make_engine(url: str) -> Engine:
    """Create an Engine; sqlite gets check_same_thread=False for tests."""
    if url.startswith("sqlite"):
        return create_engine(url, connect_args={"check_same_thread": False})
    return create_engine(url)


def session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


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
        _engine = make_engine(get_settings().database_url)
    return _engine


def get_session():
    """FastAPI dependency: yields a Session bound to the lazy global engine."""
    session = session_factory(_get_engine())()
    try:
        yield session
    finally:
        session.close()
