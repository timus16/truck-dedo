"""Cross-service integration: Rasa follow-up scheduling -> scheduler scan ->
WhatsApp send, and the mcp submit_seller_request -> SellerRequest + KPI flow.

The follow-up row is created by running Rasa's real ActionVehicleSearch with
a mocked image-service response (exactly what action_vehicle_search does in
production), then the scheduler task runs synchronously against the same
sqlite engine with a fake WhatsApp client.
"""

import uuid
from datetime import datetime, timedelta, timezone
from typing import ClassVar

import httpx
from sqlalchemy import select
from truckde_shared.db import session_scope
from truckde_shared.models import FollowUp, KpiEvent, SellerRequest

PHONE = "+15551234567"

IMAGE_SERVICE_PHOTOS = [
    {
        "caption": "Volvo FH16 2021",
        "price_usd": 145000,
        "url": "https://img.test/volvo-a",
    },
    {
        "caption": "Mercedes-Benz Actros 2020",
        "price_usd": 120000,
        "url": "https://img.test/merc-a",
    },
]


class FakeDispatcher:
    def __init__(self):
        self.texts = []

    def utter_texts(self, texts):
        self.texts.extend(texts)

    @property
    def joined(self):
        return "\n".join(self.texts)


class FakeTracker:
    def __init__(self, sender, text, intent):
        self.sender_id = sender
        self.latest_message = {
            "text": text,
            "intent": {"name": intent},
            "entities": [],
        }

    def get_slot(self, name):
        return None


class RecordingClient:
    calls: ClassVar[list] = []

    def __init__(self, token, phone_number_id, graph_version="v21.0"):
        self.token = token
        self.phone_number_id = phone_number_id
        self.graph_version = graph_version

    def send_text(self, to, body):
        RecordingClient.calls.append((to, body))
        return {"ok": True, "to": to}


def test_rasa_vehicle_search_followup_then_scheduler_scan(engine, monkeypatch):
    import actions.actions as actions_mod
    from actions import db as action_db
    from actions import http_client

    import scheduler.tasks as scheduler_tasks

    action_db.set_engine(engine)
    monkeypatch.setattr(scheduler_tasks, "get_engine", lambda: engine)
    RecordingClient.calls = []
    monkeypatch.setattr(scheduler_tasks, "WhatsAppClient", RecordingClient)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=IMAGE_SERVICE_PHOTOS)

    http_client.set_transport(httpx.MockTransport(handler))
    try:
        dispatcher = FakeDispatcher()
        tracker = FakeTracker(PHONE, "show me trucks", "photo_request")
        actions_mod.ActionVehicleSearch().run(dispatcher, tracker, {})
    finally:
        http_client.set_transport(None)
        action_db.set_engine(None)

    assert "Volvo FH16 2021" in dispatcher.joined

    with session_scope(engine) as session:
        followup = session.execute(select(FollowUp)).scalar_one()
        assert followup.template == "photo_request_24h"
        assert followup.status == "pending"
        assert followup.attempts == 0
        assert followup.phone_whatsapp == PHONE
        # Scheduled ~24h ahead, exactly as action_vehicle_search schedules it.
        # SQLite returns naive UTC datetimes, so compare naive-to-naive.
        naive_now = datetime.now(timezone.utc).replace(tzinfo=None)
        assert followup.scheduled_at.replace(tzinfo=None) > naive_now
        kpis = session.execute(select(KpiEvent)).scalars().all()
        assert [k.event_type for k in kpis] == ["photo_sent"]

    # Not yet due: the scan must leave the row alone.
    result = scheduler_tasks.scan_follow_ups()
    assert result == {"scanned": 0, "sent": 0, "failed": 0}
    assert RecordingClient.calls == []

    # Simulate 24 hours passing, then scan again.
    with session_scope(engine) as session:
        followup = session.execute(select(FollowUp)).scalar_one()
        followup.scheduled_at = datetime.now(timezone.utc) - timedelta(minutes=1)

    result = scheduler_tasks.scan_follow_ups()
    assert result == {"scanned": 1, "sent": 1, "failed": 0}
    assert RecordingClient.calls == [
        (PHONE, scheduler_tasks.TEMPLATES["photo_request_24h"])
    ]

    with session_scope(engine) as session:
        followup = session.execute(select(FollowUp)).scalar_one()
        assert followup.status == "sent"
        assert followup.sent_at is not None
        kpi = session.execute(
            select(KpiEvent).where(KpiEvent.event_type == "followup_sent")
        ).scalar_one()
        assert kpi.phone_whatsapp == PHONE
        assert kpi.event_metadata["template"] == "photo_request_24h"
        assert kpi.event_metadata["follow_up_id"] == str(followup.id)


def test_seller_request_via_mcp_rest_mirror_writes_row_and_kpi(engine, mcp_client):
    resp = mcp_client.post(
        "/tools/submit_seller_request",
        json={
            "phone_whatsapp": PHONE,
            "name": "Sumit",
            "vehicle_details": "Volvo FH16 2019",
            "location": "Nairobi",
            "notes": "low mileage",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["result"]["status"] == "new"
    request_id = body["result"]["request_id"]
    uuid.UUID(request_id)

    with session_scope(engine) as session:
        row = session.get(SellerRequest, uuid.UUID(request_id))
        assert row is not None
        assert row.phone_whatsapp == PHONE
        assert row.seller_name == "Sumit"
        assert row.vehicle_make == "Volvo FH16 2019"
        assert row.location == "Nairobi"
        assert row.status == "new"

        kpi = session.execute(
            select(KpiEvent).where(KpiEvent.event_type == "seller_request")
        ).scalar_one()
        assert kpi.phone_whatsapp == PHONE
        assert kpi.event_metadata["request_id"] == request_id
        assert kpi.event_metadata["name"] == "Sumit"
