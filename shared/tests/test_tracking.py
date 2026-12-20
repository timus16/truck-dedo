"""Tests for tracking.track()."""

from truckde_shared.db import make_engine
from truckde_shared.models import KpiEvent, create_all
from truckde_shared.tracking import track


def test_track_inserts_row(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 't.db'}")
    create_all(engine)
    track(engine, "reply", phone_whatsapp="+1555", posthog_enabled=False)
    with engine.connect() as conn:
        rows = conn.execute(KpiEvent.__table__.select()).fetchall()
    assert len(rows) == 1
    assert rows[0].event_type == "reply"
    assert rows[0].phone_whatsapp == "+1555"


def test_track_bad_event_type_no_raise(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 't2.db'}")
    create_all(engine)
    track(engine, "nonexistent_type_xyz", phone_whatsapp="+1555", posthog_enabled=False)


def test_no_posthog_without_key(tmp_path, monkeypatch):
    from truckde_shared import config

    config.get_settings.cache_clear()
    monkeypatch.setenv("POSTHOG_API_KEY", "")
    engine = make_engine(f"sqlite:///{tmp_path / 't3.db'}")
    create_all(engine)
    track(engine, "reply", phone_whatsapp="+1555", posthog_enabled=True)
    with engine.connect() as conn:
        rows = conn.execute(KpiEvent.__table__.select()).fetchall()
    assert len(rows) == 1
