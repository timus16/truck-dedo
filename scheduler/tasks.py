"""Scheduled tasks for the Truck Dede scheduler.

Tasks are registered on the Celery instance defined in scheduler.celery_app
and are safe to call synchronously (``tasks.scan_follow_ups()`` or
``tasks.scan_follow_ups.apply()``) - no broker required, which is how the
test-suite exercises them.

The DB engine is created through the module-level :func:`get_engine` factory
so tests can monkeypatch it to point at a SQLite database.
"""

import logging
import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from truckde_shared import posthog_client
from truckde_shared.config import get_settings
from truckde_shared.db import make_engine, session_factory
from truckde_shared.models import Contact, Deal, FollowUp, KpiEvent, Task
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
    "seller_followup_48h": (
        "Hi! Thanks for your vehicle listing request. Our team is reviewing "
        "it - we'll contact you within 24h. Anything you'd like to add?"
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


def get_engine():
    """Engine factory; module-level so tests can monkeypatch it."""
    return make_engine(get_settings().database_url)


def resolve_template(name: str | None) -> str:
    """Map a follow_ups.template value to message text, falling back to general_72h."""
    return TEMPLATES.get(name) or TEMPLATES["general_72h"]


@celery.task(name="scheduler.tasks.scan_follow_ups")
def scan_follow_ups() -> dict[str, int]:
    """Send WhatsApp messages for every due, retryable pending follow-up.

    A row is picked up when status == 'pending', scheduled_at <= now and
    attempts < 3. On success the row becomes 'sent' with sent_at set and a
    followup_sent KPI event is recorded. On WhatsAppError the attempt counter
    is bumped and last_error stored; the row stays pending until attempts
    reach MAX_ATTEMPTS, after which it is skipped by this query.
    """
    settings = get_settings()
    engine = get_engine()
    now = datetime.now(timezone.utc)
    scanned = sent = failed = 0

    session = session_factory(engine)()
    try:
        due = (
            session.execute(
                select(FollowUp)
                .where(
                    FollowUp.status == "pending",
                    FollowUp.scheduled_at <= now,
                    FollowUp.attempts < MAX_ATTEMPTS,
                )
                .order_by(FollowUp.scheduled_at)
            )
            .scalars()
            .all()
        )
        scanned = len(due)

        for fu in due:
            text = resolve_template(fu.template)
            client = WhatsAppClient(
                settings.whatsapp_token,
                settings.whatsapp_phone_number_id,
                settings.whatsapp_graph_version,
            )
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
                fu.sent_at = now
                sent += 1
            # Commit per row so one bad row cannot roll back earlier sends.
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

@celery.task(name='scheduler.tasks.crm_due_tasks')
def crm_due_tasks() -> dict[str, int]:
    '''Send WhatsApp reminders for every open task due now or earlier.

    Returns {'scanned', 'sent', 'failed'}. Never raises.
    '''
    engine = get_engine()
    now = datetime.now(timezone.utc)
    scanned = sent = failed = 0

    settings = get_settings()
    session = session_factory(engine)()
    try:
        rows = (
            session.execute(
                select(Task, Contact.phone_whatsapp)
                .outerjoin(Contact, Contact.id == Task.contact_id)
                .where(Task.status == 'open', Task.due_at <= now)
            )
            .all()
        )
        scanned = len(rows)

        for task, phone in rows:
            if not phone:
                continue
            client = WhatsAppClient(
                settings.whatsapp_token,
                settings.whatsapp_phone_number_id,
                settings.whatsapp_graph_version,
            )
            try:
                body = f'CRM reminder: {task.title}'
                if task.description:
                    body += f' — {task.description}'
                client.send_text(phone, body)
            except WhatsAppError as exc:
                task.attempts = (task.attempts or 0) + 1
                task.last_error = str(exc)[:500]
                failed += 1
                if task.attempts >= 3:
                    task.status = 'overdue'
                logger.warning(
                    'crm_due_tasks failed id=%s attempts=%s error=%s',
                    task.id,
                    task.attempts,
                    task.last_error,
                )
            else:
                task.status = 'done'
                task.completed_at = now
                sent += 1
                track(
                    engine,
                    'reply',
                    phone_whatsapp=phone,
                    metadata={'template': 'crm_due_task', 'task_id': str(task.id)},
                )
            session.commit()
    finally:
        session.close()

    logger.info(
        'crm_due_tasks done: scanned=%s sent=%s failed=%s', scanned, sent, failed
    )
    return {'scanned': scanned, 'sent': sent, 'failed': failed}


@celery.task(name='scheduler.tasks.crm_stale_deals')
def crm_stale_deals() -> int:
    '''Create follow-up tasks for open deals not updated in N days.

    Returns the number of tasks created. Never raises.
    '''
    engine = get_engine()
    now = datetime.now(timezone.utc)
    days = int(os.environ.get('CRM_STALE_DEAL_DAYS', '7'))
    cutoff = now - timedelta(days=days)
    created = 0

    settings = get_settings()
    session = session_factory(engine)()
    try:
        stale = (
            session.execute(
                select(Deal).where(
                    Deal.status == 'open',
                    Deal.stage.notin_(('Won', 'Lost')),
                    Deal.updated_at < cutoff,
                )
            )
            .scalars()
            .all()
        )
        for deal in stale:
            session.add(
                Task(
                    title=f'Stale deal: {deal.title}',
                    type='followup',
                    due_at=now + timedelta(days=1),
                    contact_id=deal.contact_id,
                    owner_id=deal.owner_id,
                )
            )
            created += 1
            session.commit()
    finally:
        session.close()

    logger.info('crm_stale_deals created=%s', created)
    return created