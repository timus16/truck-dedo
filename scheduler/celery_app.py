"""Celery application for the Truck Dede scheduler.

Broker choice
=============
This project runs on PostgreSQL ONLY - there is no Redis anywhere. Celery's
broker is therefore the SQLAlchemy transport shipped with Kombu, pointed at
the same Postgres database the rest of the app uses:

    broker_url = "sqlalchemy+" + DATABASE_URL
    e.g.        sqlalchemy+postgresql+psycopg://user:pass@host:5432/truckdedo

Kombu creates its own `celery queue backend`-style tables in the same
database; no extra infra is needed. The result backend is set explicitly to
``rpc://`` (Celery's default) purely to silence the "beat sends tasks but no
result backend configured" style warnings - results are not consumed anywhere.

Fallback guidance (if the SQLAlchemy transport misbehaves in a real deploy)
===========================================================================
The kombu SQLAlchemy broker is fine at this project's scale (a few tasks per
15 minutes), but if you ever see lock contention, missed beats, or kombu URL
parsing problems, options in order of preference:

1. Run a tiny Redis container just for Celery (broker + result backend) and
   set broker_url/result_backend accordingly. No application code changes are
   needed beyond config; the tasks themselves are broker-agnostic.
2. Drop Celery beat entirely and trigger the same tasks from a plain cron
   job (or a scheduler-side HTTP call) with
   ``celery -A scheduler.celery_app call scheduler.tasks.scan_follow_ups``.
   The worker still consumes from whatever broker is configured.
3. Switch the beat schedule to a different transport (e.g. SQS) while keeping
   the worker on SQLAlchemy - supported but adds a second broker to operate.

The code below works with any of these: only ``build_broker_url`` and the
``celery.conf.update`` block need touching.

Module attribute names
======================
docker-compose / CLI use ``-A scheduler.celery_app``, which resolves the
Celery instance named ``celery`` (or ``app``) in this module. Both exist:
``celery`` is the canonical instance, ``app`` is an alias.
"""

from celery import Celery
from celery.schedules import crontab
from truckde_shared.config import get_settings


def build_broker_url(database_url: str) -> str:
    """Translate a SQLAlchemy database URL into kombu's SQLAlchemy transport URL.

    ``postgresql+psycopg://u:p@h/db`` -> ``sqlalchemy+postgresql+psycopg://u:p@h/db``.
    URLs that already name a kombu transport (sqlalchemy+, amqp://, redis://,
    sqs://, memory://) are passed through untouched.
    """
    already_kombu = (
        "sqlalchemy+",
        "amqp://",
        "amqps://",
        "redis://",
        "rediss://",
        "sqs://",
        "memory://",
    )
    if database_url.startswith(already_kombu):
        return database_url
    return "sqlalchemy+" + database_url


_settings = get_settings()

# Canonical Celery instance; compose/CLI resolve it via `-A scheduler.celery_app`.
celery = Celery("truckdedo")
# Alias so either well-known attribute name resolves.
app = celery

celery.conf.update(
    broker_url=build_broker_url(_settings.database_url),
    # Explicit default to avoid Celery warnings about an unset result backend.
    result_backend="rpc://",
    timezone="UTC",
    enable_utc=True,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    beat_schedule={
        "scan-follow-ups": {
            "task": "scheduler.tasks.scan_follow_ups",
            "schedule": crontab(minute="*/15"),
        },
        "daily-kpi-rollup": {
            "task": "scheduler.tasks.daily_kpi_rollup",
            "schedule": crontab(hour=6, minute=0),
        },
        "crm-due-tasks": {
            "task": "scheduler.tasks.crm_due_tasks",
            "schedule": crontab(minute="*/15"),
        },
        "crm-stale-deals": {
            "task": "scheduler.tasks.crm_stale_deals",
            "schedule": crontab(hour=9, minute=0),
        },
    },
)

# Import tasks so they register on this instance for every entry point
# (worker, beat, `celery call`). tasks.py imports `celery` from this module,
# so this import must stay at the bottom of the file.
from scheduler import tasks as _tasks  # noqa: F401