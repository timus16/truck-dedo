"""Tests for the Celery app configuration (no broker is ever contacted).

Note on task registration: ``@celery.task`` on a non-finalized app defers
registration (celery's lazy PromiseProxy + connect_on_app_finalize), so the
task callables are registered whenever any Celery app in the process is
finalized - e.g. on first access of ``app.tasks``. The tests therefore never
reload ``scheduler.tasks`` (a second reload would create a second callable
under the same task name); they only reload ``scheduler.celery_app`` to
re-evaluate the broker URL from a patched environment.
"""

import importlib

from truckde_shared.config import get_settings

import scheduler.celery_app as celery_app_mod


def _reload_app():
    return importlib.reload(celery_app_mod)


def test_broker_url_uses_sqlalchemy_transport(monkeypatch):
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+psycopg://scheduler:scheduler@db:5432/truckdedo"
    )
    get_settings.cache_clear()
    try:
        mod = _reload_app()
        broker_url = mod.celery.conf.broker_url
        assert broker_url.startswith("sqlalchemy+")
        assert "postgresql+psycopg://scheduler:scheduler@db:5432/truckdedo" in broker_url
    finally:
        monkeypatch.delenv("DATABASE_URL", raising=False)
        get_settings.cache_clear()
        _reload_app()


def test_build_broker_url_form():
    assert (
        celery_app_mod.build_broker_url("postgresql+psycopg://u:p@h:5432/db")
        == "sqlalchemy+postgresql+psycopg://u:p@h:5432/db"
    )
    # SQLite URLs keep a sqlalchemy+ form too (tests never touch the broker).
    assert (
        celery_app_mod.build_broker_url("sqlite:///celery.db")
        == "sqlalchemy+sqlite:///celery.db"
    )
    # Already a kombu transport URL: passed through untouched.
    assert (
        celery_app_mod.build_broker_url("redis://localhost:6379/0")
        == "redis://localhost:6379/0"
    )


def test_beat_schedule_entries():
    mod = _reload_app()
    schedule = mod.celery.conf.beat_schedule
    assert schedule["scan-follow-ups"]["task"] == "scheduler.tasks.scan_follow_ups"
    assert schedule["daily-kpi-rollup"]["task"] == "scheduler.tasks.daily_kpi_rollup"


def test_app_attribute_names_for_compose():
    mod = _reload_app()
    assert mod.celery is mod.app
    assert mod.celery.main == "truckdedo"


def test_task_names_registered():
    mod = _reload_app()
    # Accessing .tasks finalizes the app, which registers the tasks.
    names = set(mod.celery.tasks)
    assert "scheduler.tasks.scan_follow_ups" in names
    assert "scheduler.tasks.daily_kpi_rollup" in names