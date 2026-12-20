"""Task-level tests: SQLite engine + fake WhatsApp client, no broker involved."""

from datetime import datetime, timedelta, timezone
from typing import ClassVar

import pytest
from sqlalchemy import select
from truckde_shared.db import make_engine, session_scope
from truckde_shared.models import FollowUp, KpiEvent, create_all
from truckde_shared.whatsapp import WhatsAppError

import scheduler.tasks as tasks_mod


class RecordingClient:
    calls: ClassVar[list] = []

    def __init__(self, token, phone_number_id, graph_version="v21.0"):
        self.token = token
        self.phone_number_id = phone_number_id
        self.graph_version = graph_version

    def send_text(self, to, body):
        RecordingClient.calls.append((to, body))
        return {"ok": True, "to": to}


class FailingClient:
    calls: ClassVar[list] = []

    def __init__(self, token, phone_number_id, graph_version="v21.0"):
        pass

    def send_text(self, to, body):
        FailingClient.calls.append((to, body))
        raise WhatsAppError("graph API 500: upstream boom")


@pytest.fixture()
def engine(tmp_path, monkeypatch):
    db_path = tmp_path / "scheduler_test.db"
    eng = make_engine(f"sqlite:///{db_path.as_posix()}")
    create_all(eng)
    monkeypatch.setattr(tasks_mod, "get_engine", lambda: eng)
    RecordingClient.calls = []
    FailingClient.calls = []
    yield eng
    eng.dispose()


def test_due_pending_followup_is_sent(engine, monkeypatch):
    monkeypatch.setattr(tasks_mod, "WhatsAppClient", RecordingClient)
    now = datetime.now(timezone.utc)
    with session_scope(engine) as s:
        s.add(
            FollowUp(
                phone_whatsapp="+15550001111",
                template="photo_request_24h",
                scheduled_at=now - timedelta(hours=1),
                status="pending",
                attempts=0,
            )
        )

    result = tasks_mod.scan_follow_ups()

    assert result == {"scanned": 1, "sent": 1, "failed": 0}
    assert RecordingClient.calls == [
        ("+15550001111", tasks_mod.TEMPLATES["photo_request_24h"])
    ]
    with session_scope(engine) as s:
        fu = s.execute(select(FollowUp)).scalar_one()
        assert fu.status == "sent"
        assert fu.sent_at is not None
        kpis = s.execute(select(KpiEvent)).scalars().all()
        assert len(kpis) == 1
        kpi = kpis[0]
        assert kpi.event_type == "followup_sent"
        assert kpi.phone_whatsapp == "+15550001111"
        assert kpi.event_metadata["template"] == "photo_request_24h"
        assert kpi.event_metadata["follow_up_id"] == str(fu.id)


def test_future_scheduled_row_untouched(engine, monkeypatch):
    monkeypatch.setattr(tasks_mod, "WhatsAppClient", RecordingClient)
    now = datetime.now(timezone.utc)
    with session_scope(engine) as s:
        s.add(
            FollowUp(
                phone_whatsapp="+15550002222",
                template="general_72h",
                scheduled_at=now + timedelta(hours=5),
                status="pending",
                attempts=0,
            )
        )

    result = tasks_mod.scan_follow_ups.apply()  # eager, no broker

    assert result.successful()
    assert result.get() == {"scanned": 0, "sent": 0, "failed": 0}
    assert RecordingClient.calls == []
    with session_scope(engine) as s:
        fu = s.execute(select(FollowUp)).scalar_one()
        assert fu.status == "pending"
        assert fu.sent_at is None
        assert fu.attempts == 0


def test_whatsapp_error_increments_attempts(engine, monkeypatch):
    monkeypatch.setattr(tasks_mod, "WhatsAppClient", FailingClient)
    now = datetime.now(timezone.utc)
    with session_scope(engine) as s:
        s.add(
            FollowUp(
                phone_whatsapp="+15550003333",
                template="seller_followup_48h",
                scheduled_at=now - timedelta(minutes=10),
                status="pending",
                attempts=0,
            )
        )

    result = tasks_mod.scan_follow_ups()

    assert result == {"scanned": 1, "sent": 0, "failed": 1}
    with session_scope(engine) as s:
        fu = s.execute(select(FollowUp)).scalar_one()
        assert fu.status == "pending"
        assert fu.attempts == 1
        assert fu.last_error is not None
        assert "boom" in fu.last_error
        assert len(fu.last_error) <= 500
        assert fu.sent_at is None
        assert s.execute(select(KpiEvent)).scalars().all() == []


def test_exhausted_row_is_skipped(engine, monkeypatch):
    monkeypatch.setattr(tasks_mod, "WhatsAppClient", RecordingClient)
    now = datetime.now(timezone.utc)
    with session_scope(engine) as s:
        s.add(
            FollowUp(
                phone_whatsapp="+15550004444",
                template="general_72h",
                scheduled_at=now - timedelta(days=1),
                status="pending",
                attempts=3,
            )
        )

    result = tasks_mod.scan_follow_ups()

    assert result == {"scanned": 0, "sent": 0, "failed": 0}
    assert RecordingClient.calls == []


def test_daily_kpi_rollup_counts_yesterday(engine, monkeypatch):
    captured = {}
    monkeypatch.setattr(
        tasks_mod.posthog_client,
        "capture",
        lambda event, distinct_id, properties=None: captured.update(
            event=event, distinct_id=distinct_id, properties=properties
        ),
    )
    now = datetime.now(timezone.utc)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    yesterday_midday = today_start - timedelta(days=1) + timedelta(hours=12)
    with session_scope(engine) as s:
        s.add(
            KpiEvent(
                event_type="reply",
                phone_whatsapp="+15550006661",
                created_at=yesterday_midday,
            )
        )
        s.add(
            KpiEvent(
                event_type="reply",
                phone_whatsapp="+15550006662",
                created_at=yesterday_midday + timedelta(minutes=5),
            )
        )
        s.add(
            KpiEvent(
                event_type="followup_sent",
                phone_whatsapp="+15550006663",
                created_at=today_start + timedelta(hours=1),
            )
        )

    result = tasks_mod.daily_kpi_rollup.apply()  # eager, no broker

    assert result.successful()
    assert result.get() == {"reply": 2}
    assert captured["event"] == "kpi_daily_rollup"
    assert captured["distinct_id"] == "system"
    assert captured["properties"]["counts"]["reply"] == 2
    assert captured["properties"]["total"] == 2