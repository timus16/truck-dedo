"""Scheduled tasks for the Truck Dede scheduler.

Tasks are registered on the Celery instance defined in scheduler.celery_app
and are safe to call synchronously (``tasks.scan_follow_ups()`` or
``tasks.scan_follow_ups.apply()``) - no broker required, which is how the
test-suite exercises them.

The DB engine is cached through the module-level :func:`get_engine` factory
so tests can monkeypatch it to point at a SQLite database without leaking pools.
"""

import logging
import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from truckde_shared import posthog_client
from truckde_shared.config import get_settings
from truckde_shared.db import make_engine, session_factory
from truckde_shared.models import Deal, FollowUp, KpiEvent, Task
from truckde_shared.tracking import track
from truckde_shared.whatsapp import WhatsAppClient, WhatsAppError

from scheduler.celery_app import celery

logger = logging.getLogger(__name__)

TEMPLATES: dict[str, str] = {
    "photo_request_24h": (
        "Hi! Just following up on the truck photos we sent yesterday. "
        "Still interested? Reply YES to see more options or tell us what "
        "you're looking for."
    ),
    "photo_request_followup": (
        "Hi! Just following up on the truck photos we sent yesterday. "
        "Still interested? Reply YES to see more options or tell us what "
        "you're looking for."
    ),
    "seller_followup_48h": (
        "Hi! Thanks for your vehicle listing request. Our team is reviewing "
        "it - we'll contact you within 24h. Anything you'd like to add?"
    ),
    "seller_request_followup": (
        "Hi! Thanks for your vehicle listing request. Our team is reviewing "
        "it - we'll contact you within 24h. Anything you'd like to add?"
    ),
    "group_join_followup": (
        "Hi! Welcome to the Truck Dede transport network. Share your route "
        "and vehicle type so we can match you with relevant loads and buyers."
    ),
    "location_followup": (
        "Hi! Could you share your preferred city or pin location so we can "
        "show you the nearest trucks and dealers?"
    ),
    "re_engagement": (
        "Hi! We have fresh trucks and video walkarounds available. Reply with "
        "your budget or model to see the latest deals."
    ),
    "user_request_followup": (
        "Hi! You asked to be reminded about trucks. Here to help - "
        "1) Buy a truck 2) Sell my truck 3) Join transport group "
        "4) Share location, or ask me anything about a vehicle."
    ),
    "general_72h": (
        "Hi! How can I help you today? 1) Buy a truck 2) Sell my truck "
        "3) Join transport group 4) Share location"
    ),
}

MAX_ATTEMPTS = 3
_cached_engine = None


def get_engine():
    """Cached engine factory; module-level so tests can monkeypatch it."""
    global _cached_engine
    if _cached_engine is None:
        _cached_engine = make_engine(get_settings().database_url)
    return _cached_engine


def resolve_template(name: str | None) -> str:
    """Map a follow_ups.template value to message text, falling back to general_72h."""
    return TEMPLATES.get(name) or TEMPLATES["general_72h"]


@celery.task(name="scheduler.tasks.scan_follow_ups")
def scan_follow_ups() -> dict[str, int]:
    """Send WhatsApp messages for every due, retryable pending follow-up."""
    settings = get_settings()
    engine = get_engine()
    now = datetime.now(timezone.utc)
    scanned = sent = failed = 0

    client = WhatsAppClient(
        settings.whatsapp_token,
        settings.whatsapp_phone_number_id,
        settings.whatsapp_graph_version,
    )
    session = session_factory(engine)()
    try:
        stmt = (
            select(FollowUp)
            .where(
                FollowUp.status == "pending",
                FollowUp.scheduled_at <= now,
                FollowUp.attempts < MAX_ATTEMPTS,
            )
            .order_by(FollowUp.scheduled_at)
        )
        due = session.execute(stmt).scalars().all()
        scanned = len(due)

        for fu in due:
            if not fu.phone_whatsapp:
                fu.attempts = MAX_ATTEMPTS
                fu.last_error = "missing phone_whatsapp"
                failed += 1
                session.commit()
                continue
            text = resolve_template(fu.template)
            try:
                client.send_text(fu.phone_whatsapp, text)
            except WhatsAppError as exc:
                fu.attempts = (fu.attempts or 0) + 1
                fu.last_error = str(exc)[:500]
                failed += 1
                logger.warning(
                    "Follow-up send failed id=%s attempts=%s error=%s",
                    fu.id,
                    fu.attempts,
                    fu.last_error,
                )
            else:
                fu.status = "sent"
                fu.sent_at = datetime.now(timezone.utc)
                sent += 1
            session.commit()
            if fu.status == "sent":
                track(
                    engine,
                    "followup_sent",
                    phone_whatsapp=fu.phone_whatsapp,
                    metadata={
                        "template": fu.template,
                        "follow_up_id": str(fu.id),
                    },
                )
    finally:
        session.close()

    logger.info(
        "scan_follow_ups done: scanned=%s sent=%s failed=%s", scanned, sent, failed
    )
    return {"scanned": scanned, "sent": sent, "failed": failed}


@celery.task(name="scheduler.tasks.daily_kpi_rollup")
def daily_kpi_rollup() -> dict[str, int]:
    """Count yesterday's (UTC) kpi_events per event_type and report to PostHog."""
    engine = get_engine()
    now = datetime.now(timezone.utc)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    yesterday_start = today_start - timedelta(days=1)

    session = session_factory(engine)()
    try:
        rows = (
            session.execute(
                select(KpiEvent.event_type, func.count())
                .where(
                    KpiEvent.created_at >= yesterday_start,
                    KpiEvent.created_at < today_start,
                )
                .group_by(KpiEvent.event_type)
            )
            .all()
        )
    finally:
        session.close()

    counts: dict[str, int] = {
        str(event_type): int(count) for event_type, count in rows if event_type is not None
    }

    posthog_client.capture(
        "kpi_daily_rollup",
        distinct_id="system",
        properties={
            "date": yesterday_start.date().isoformat(),
            "counts": counts,
            "total": sum(counts.values()),
        },
    )
    logger.info(
        "daily_kpi_rollup for %s: %s", yesterday_start.date().isoformat(), counts
    )
    return counts


@celery.task(name="scheduler.tasks.crm_due_tasks")
def crm_due_tasks() -> dict[str, int]:
    """Notify the internal sales rep for overdue CRM tasks (never sends internal notes to customers).

    Marks tasks past due with ``overdue`` status so they surface in the dashboard
    instead of leaking internal CRM task descriptions to customer WhatsApp numbers.
    Returns {'scanned', 'sent', 'failed'}. Never raises.
    """
    engine = get_engine()
    now = datetime.now(timezone.utc)
    scanned = sent = failed = 0
    settings = get_settings()
    rep_phone = settings.rep_notify_phone.strip()

    client = WhatsAppClient(
        settings.whatsapp_token,
        settings.whatsapp_phone_number_id,
        settings.whatsapp_graph_version,
    )
    session = session_factory(engine)()
    try:
        due_tasks = (
            session.execute(
                select(Task).where(
                    Task.status == "open",
                    Task.due_at <= now,
                    Task.attempts < MAX_ATTEMPTS,
                )
            )
            .scalars()
            .all()
        )
        scanned = len(due_tasks)

        for task in due_tasks:
            task.status = "overdue"
            if not rep_phone:
                # Surface in dashboard only when no internal rep phone is configured.
                session.commit()
                continue
            try:
                body = f"[Internal CRM Task Due] {task.title} (owner: {task.owner_id})"
                if task.description:
                    body += f" - {task.description}"
                client.send_text(rep_phone, body[:4096])
            except WhatsAppError as exc:
                task.attempts = (task.attempts or 0) + 1
                task.last_error = str(exc)[:500]
                failed += 1
                logger.warning(
                    "crm_due_tasks failed id=%s attempts=%s error=%s",
                    task.id,
                    task.attempts,
                    task.last_error,
                )
            else:
                sent += 1
                track(
                    engine,
                    "followup_sent",
                    phone_whatsapp=rep_phone,
                    metadata={"template": "crm_due_task", "task_id": str(task.id)},
                )
            session.commit()
    except Exception:
        logger.exception("crm_due_tasks unexpected error")
    finally:
        session.close()

    logger.info(
        "crm_due_tasks done: scanned=%s sent=%s failed=%s", scanned, sent, failed
    )
    return {"scanned": scanned, "sent": sent, "failed": failed}


@celery.task(name="scheduler.tasks.crm_stale_deals")
def crm_stale_deals() -> int:
    """Idempotently create follow-up tasks for open deals untouched for N days.

    Returns the number of tasks created. Never raises.
    """
    engine = get_engine()
    now = datetime.now(timezone.utc)
    raw_days = os.environ.get("CRM_STALE_DEAL_DAYS", "7")
    try:
        days = max(1, int(raw_days))
    except ValueError:
        days = 7
    cutoff = now - timedelta(days=days)
    created = 0

    session = session_factory(engine)()
    try:
        stale = (
            session.execute(
                select(Deal).where(
                    Deal.status == "open",
                    Deal.stage.notin_(("Won", "Lost")),
                    Deal.updated_at < cutoff,
                )
            )
            .scalars()
            .all()
        )
        for deal in stale:
            # Skip if an open/overdue follow-up task already exists for this deal.
            existing = session.execute(
                select(Task.id).where(
                    Task.deal_id == deal.id,
                    Task.status.in_(("open", "overdue")),
                )
            ).first()
            if existing is not None:
                continue
            session.add(
                Task(
                    title=f"Stale deal: {deal.title}",
                    type="followup",
                    due_at=now + timedelta(days=1),
                    contact_id=deal.contact_id,
                    deal_id=deal.id,
                    owner_id=deal.owner_id,
                    created_at=now,
                )
            )
            created += 1
            session.commit()
    except Exception:
        logger.exception("crm_stale_deals unexpected error")
    finally:
        session.close()

    logger.info("crm_stale_deals created=%s", created)
    return created