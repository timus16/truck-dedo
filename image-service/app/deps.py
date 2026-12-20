"""FastAPI dependencies: engine and session, overridable for tests."""

from collections.abc import Iterator

from sqlalchemy import Engine
from sqlalchemy.orm import Session
from truckde_shared.config import get_settings
from truckde_shared.db import make_engine, session_factory

_engine: Engine | None = None


def get_engine() -> Engine:
    """Return the lazily-created global engine built from settings.database_url."""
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
