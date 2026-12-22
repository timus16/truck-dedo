"""CRM scheduler task tests: sqlite + fake WhatsAppClient + direct task calls (.apply())."""

from datetime import UTC, datetime, timedelta
from typing import ClassVar

import pytest
from sqlalchemy import select
from truckde_shared.db import make_engine, session_scope
from truckde_shared.models import Contact, Deal, KpiEvent, Task, create_all
from truckde_shared.whatsapp import WhatsAppError

import scheduler.tasks as tasks_mod


class RecordingClient:
    calls: ClassVar[list] = []

    def __init__(self, token, phone_number_id, graph_version="v21.0"):
        pass

    def send_text(self, to, body):
        RecordingClient.calls.append((to, body))
        return {"ok": True}


class FailingClient:
    def __init__(self, token, phone_number_id, graph_version="v21.0"):
        pass

    def send_text(self, to, body):
        raise WhatsAppError("graph API 500: upstream boom")


@pytest.fixture()
def engine(tmp_path, monkeypatch):
    db_path = tmp_path / "scheduler_crm_test.db"
    eng = make_engine(f"sqlite:///{db_path.as_posix()}")
    create_all(eng)
    monkeypatch.setattr(tasks_mod, "get_engine", lambda: eng)
    RecordingClient.calls = []
    yield eng
    eng.dispose()


def _seed_contact(session, phone, name):
    contact = Contact(
        phone_whatsapp=phone, name=name, owner_id="sales", lead_status="lead"
    )
    session.add(contact)
    session.flush()
    return contact


def test_crm_due_tasks_sends_reminder(engine, monkeypatch):
    monkeypatch.setattr(tasks_mod, "WhatsAppClient", RecordingClient)
    monkeypatch.setenv("REP_NOTIFY_PHONE", "+15550199999")
    from truckde_shared.config import get_settings

    get_settings.cache_clear()
    now = datetime.now(UTC)
    with session_scope(engine) as s:
        contact = _seed_contact(s, "+15550101001", "Amina")
        s.add(
            Task(
                contact_id=contact.id,
                title="Reminder",
                due_at=now - timedelta(hours=1),
                status="open",
                owner_id="sales",
            )
        )
    result = tasks_mod.crm_due_tasks.apply()
    assert result.successful()
    assert result.get() == {"scanned": 1, "sent": 1, "failed": 0}
    assert RecordingClient.calls == [
        ("+15550199999", "[Internal CRM Task Due] Reminder (owner: sales)")
    ]
    with session_scope(engine) as s:
        task = s.execute(select(Task).where(Task.title == "Reminder")).scalar_one()
        assert task.status == "overdue"
        kpis = s.execute(
            select(KpiEvent).where(KpiEvent.event_type == "followup_sent")
        ).scalars().all()
        assert len(kpis) == 1


def test_crm_due_tasks_not_due_untouched(engine, monkeypatch):
    monkeypatch.setattr(tasks_mod, "WhatsAppClient", RecordingClient)
    now = datetime.now(UTC)
    with session_scope(engine) as s:
        contact = _seed_contact(s, "+15550101002", "Carlos")
        s.add(
            Task(
                contact_id=contact.id,
                title="Future",
                due_at=now + timedelta(hours=5),
                status="open",
                owner_id="sales",
            )
        )
    result = tasks_mod.crm_due_tasks.apply()
    assert result.successful()
    assert result.get() == {"scanned": 0, "sent": 0, "failed": 0}
    assert RecordingClient.calls == []
    with session_scope(engine) as s:
        task = s.execute(select(Task).where(Task.title == "Future")).scalar_one()
        assert task.status == "open"
        assert task.completed_at is None


def test_crm_due_tasks_failure_attempts(engine, monkeypatch):
    monkeypatch.setattr(tasks_mod, "WhatsAppClient", FailingClient)
    monkeypatch.setenv("REP_NOTIFY_PHONE", "+15550199999")
    from truckde_shared.config import get_settings

    get_settings.cache_clear()
    now = datetime.now(UTC)
    with session_scope(engine) as s:
        contact = _seed_contact(s, "+15550101003", "Wei")
        s.add(
            Task(
                contact_id=contact.id,
                title="Failing",
                due_at=now - timedelta(hours=1),
                status="open",
                owner_id="sales",
                attempts=0,
            )
        )
    result = tasks_mod.crm_due_tasks.apply()
    assert result.successful()
    assert result.get() == {"scanned": 1, "sent": 0, "failed": 1}
    with session_scope(engine) as s:
        task = s.execute(select(Task).where(Task.title == "Failing")).scalar_one()
        assert task.status == "overdue"
        assert task.attempts == 1
        assert task.last_error is not None
        assert "boom" in task.last_error
        assert task.completed_at is None


def test_crm_due_tasks_attempts_3_overdue(engine, monkeypatch):
    monkeypatch.setattr(tasks_mod, "WhatsAppClient", FailingClient)
    monkeypatch.setenv("REP_NOTIFY_PHONE", "+15550199999")
    from truckde_shared.config import get_settings

    get_settings.cache_clear()
    now = datetime.now(UTC)
    with session_scope(engine) as s:
        contact = _seed_contact(s, "+15550101004", "Amina")
        s.add(
            Task(
                contact_id=contact.id,
                title="Exhausted",
                due_at=now - timedelta(hours=1),
                status="open",
                owner_id="sales",
                attempts=2,
            )
        )
    result = tasks_mod.crm_due_tasks.apply()
    assert result.successful()
    assert result.get() == {"scanned": 1, "sent": 0, "failed": 1}
    with session_scope(engine) as s:
        task = s.execute(select(Task).where(Task.title == "Exhausted")).scalar_one()
        assert task.status == "overdue"
        assert task.attempts == 3


def test_crm_stale_deals_creates_task(engine, monkeypatch):
    monkeypatch.setenv("CRM_STALE_DEAL_DAYS", "7")
    now = datetime.now(UTC)
    with session_scope(engine) as s:
        contact = _seed_contact(s, "+15550101005", "Amina")
        s.add(
            Deal(
                contact_id=contact.id,
                title="Stale fleet deal",
                value_usd=100000,
                stage="Negotiation",
                status="open",
                owner_id="sales",
                updated_at=now - timedelta(days=8),
            )
        )
    result = tasks_mod.crm_stale_deals.apply()
    assert result.successful()
    assert result.get() == 1
    with session_scope(engine) as s:
        tasks = s.execute(
            select(Task).where(Task.title.like("Stale deal:%"))
        ).scalars().all()
        assert len(tasks) == 1
        assert tasks[0].contact_id == contact.id


def test_crm_stale_deals_fresh_untouched(engine, monkeypatch):
    monkeypatch.setenv("CRM_STALE_DEAL_DAYS", "7")
    now = datetime.now(UTC)
    with session_scope(engine) as s:
        contact = _seed_contact(s, "+15550101006", "Carlos")
        s.add(
            Deal(
                contact_id=contact.id,
                title="Fresh deal",
                value_usd=50000,
                stage="New Lead",
                status="open",
                owner_id="sales",
                updated_at=now - timedelta(days=1),
            )
        )
    result = tasks_mod.crm_stale_deals.apply()
    assert result.successful()
    assert result.get() == 0
    with session_scope(engine) as s:
        assert s.execute(select(Task)).scalars().all() == []
