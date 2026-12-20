"""Engine override helper so tests can inject a sqlite engine."""


from sqlalchemy import Engine
from truckde_shared.config import get_settings
from truckde_shared.db import make_engine

_engine: Engine | None = None


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = make_engine(get_settings().database_url)
    return _engine


def set_engine(engine: Engine | None) -> None:
    global _engine
    _engine = engine