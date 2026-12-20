import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx
import pytest
from sqlalchemy import Engine

from truckde_shared.db import make_engine, session_scope
from truckde_shared.models import Base, Conversation, FollowUp, KpiEvent, MessageEvent

from actions import db as action_db
from actions import http_client
import actions.actions as actions_mod


@pytest.fixture()
def engine(tmp_path):
    eng = make_engine(f"sqlite:///{(tmp_path / 'actions.db').as_posix()}")
    Base.metadata.create_all(eng)
    action_db.set_engine(eng)
    yield eng
    action_db.set_engine(None)
    eng.dispose()


class FakeDispatcher:
    def __init__(self) -> None:
        self.texts: List[str] = []

    def utter_texts(self, texts: List[str]) -> None:
        self.texts.extend(texts)

    @property
    def joined(self) -> str:
        return "\n".join(self.texts)


class FakeTracker:
    def __init__(
        self,
        sender: str = "15551234567",
        text: str = "",
        intent: str = "buy_vehicle",
        entities: Optional[List[Dict[str, Any]]] = None,
        slots: Optional[Dict[str, str]] = None,
    ) -> None:
        self.sender_id = sender
        self.latest_message: Dict[str, Any] = {
            "text": text,
            "intent": {"name": intent},
            "entities": entities or [],
        }
        self._slots = slots or {}

    def get_slot(self, name: str) -> Optional[str]:
        return self._slots.get(name)


PHOTOS_RESPONSE = [
    {
        "caption": "Volvo FH16 2020",
        "price_usd": 145000,
        "url": "https://img.example.com/volvo.jpg",
    },
    {
        "caption": "Scania R500 2018",
        "price_usd": "99,500",
        "url": "https://img.example.com/scania.jpg",
    },
]


@pytest.fixture()
def mock_transport():
    calls: List[Dict[str, Any]] = []

    def _install(handler):
        def _wrapped(request: httpx.Request) -> httpx.Response:
            calls.append(
                {
                    "url": str(request.url),
                    "payload": json.loads(request.content) if request.content else None,
                }
            )
            return handler(request)

        http_client.set_transport(httpx.MockTransport(_wrapped))
        return calls

    yield _install
    http_client.set_transport(None)


def test_action_welcome_records_conversation_and_event(engine):
    action = actions_mod.ActionWelcome()
    dispatcher = FakeDispatcher()
    tracker = FakeTracker(text="hello", intent="greet")

    events = action.run(dispatcher, tracker, {})

    assert events == []
    assert "Truck Dede" in dispatcher.joined
    with session_scope(engine) as session:
        conv = session.query(Conversation).one()
        assert conv.phone_whatsapp == "15551234567"
        assert conv.state.get("stage") == "welcome"
        incoming = session.query(MessageEvent).filter(MessageEvent.direction == "in").all()
        assert len(incoming) == 1
        assert incoming[0].text == "hello"


def test_action_vehicle_search_formats_photos_tracks_and_schedules(
    engine, mock_transport
):
    calls = mock_transport(lambda request: httpx.Response(200, json=PHOTOS_RESPONSE))

    action = actions_mod.ActionVehicleSearch()
    dispatcher = FakeDispatcher()
    tracker = FakeTracker(text="show me volvo trucks", intent="photo_request")

    events = action.run(dispatcher, tracker, {})

    assert events == []
    assert len(calls) == 1
    assert calls[0]["url"].endswith("/select_image")
    assert calls[0]["payload"] == {"query": "show me volvo trucks", "count": 3}

    assert "$145,000" in dispatcher.joined
    assert "Volvo FH16 2020" in dispatcher.joined
    assert "https://img.example.com/volvo.jpg" in dispatcher.joined

    with session_scope(engine) as session:
        kpi = (
            session.query(KpiEvent)
            .filter(KpiEvent.event_type == "photo_sent")
            .one()
        )
        assert kpi.phone_whatsapp == "15551234567"
        followup = session.query(FollowUp).one()
        assert followup.template == "photo_request_24h"
        assert followup.status == "pending"
        assert followup.phone_whatsapp == "15551234567"
        assert followup.scheduled_at is not None


def test_action_vehicle_search_error_returns_fallback(engine, mock_transport):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "boom"})

    mock_transport(handler)

    action = actions_mod.ActionVehicleSearch()
    dispatcher = FakeDispatcher()
    tracker = FakeTracker(text="trucks", intent="photo_request")

    events = action.run(dispatcher, tracker, {})

    assert events == []
    assert "try again" in dispatcher.joined.lower()
    with session_scope(engine) as session:
        assert session.query(FollowUp).count() == 0


def test_action_submit_seller_request_posts_payload(engine, mock_transport):
    calls = mock_transport(lambda request: httpx.Response(200, json={"ok": True}))

    action = actions_mod.ActionSubmitSellerRequest()
    dispatcher = FakeDispatcher()
    tracker = FakeTracker(
        text="sell my truck",
        intent="sell_vehicle",
        slots={
            "seller_name": "Sumit",
            "vehicle_details": "Volvo FH16 2019",
            "vehicle_location": "Nairobi",
            "notes": "low mileage",
        },
    )

    events = action.run(dispatcher, tracker, {})

    assert events == []
    assert calls[0]["url"].endswith("/tools/submit_seller_request")
    assert calls[0]["payload"] == {
        "phone_whatsapp": "15551234567",
        "name": "Sumit",
        "vehicle_details": "Volvo FH16 2019",
        "location": "Nairobi",
        "notes": "low mileage",
    }
    assert "submitted" in dispatcher.joined.lower()


def test_action_answer_question_canned_fallback_on_rag_error(engine, mock_transport):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": "down"})

    calls = mock_transport(handler)

    action = actions_mod.ActionAnswerQuestion()
    dispatcher = FakeDispatcher()
    tracker = FakeTracker(text="how much is the price", intent="price")

    events = action.run(dispatcher, tracker, {})

    assert events == []
    assert calls[0]["url"].endswith("/ask")
    assert "$15,000" in dispatcher.joined


def test_action_schedule_followup_creates_row(engine):
    action = actions_mod.ActionScheduleFollowup()
    dispatcher = FakeDispatcher()
    tracker = FakeTracker(text="remind me later", intent="followup")

    events = action.run(dispatcher, tracker, {})

    assert events == []
    with session_scope(engine) as session:
        followup = session.query(FollowUp).one()
        assert followup.status == "pending"
        assert followup.phone_whatsapp == "15551234567"
        naive_now = datetime.now(timezone.utc).replace(tzinfo=None)
        assert followup.scheduled_at.replace(tzinfo=None) > naive_now


def test_action_default_fallback(engine):
    action = actions_mod.ActionDefaultFallback()
    dispatcher = FakeDispatcher()
    tracker = FakeTracker(text="blah blah", intent="nlu_fallback")

    events = action.run(dispatcher, tracker, {})

    assert events == []
    assert "did not get that" in dispatcher.joined.lower()


def test_all_action_names():
    actions = [
        actions_mod.ActionWelcome(),
        actions_mod.ActionMainMenu(),
        actions_mod.ActionVehicleSearch(),
        actions_mod.ActionSubmitSellerRequest(),
        actions_mod.ActionJoinTransportGroup(),
        actions_mod.ActionGetLocation(),
        actions_mod.ActionAnswerQuestion(),
        actions_mod.ActionScheduleFollowup(),
        actions_mod.ActionDefaultFallback(),
    ]
    names = {action.name() for action in actions}
    assert names == {
        "action_welcome",
        "action_main_menu",
        "action_vehicle_search",
        "action_submit_seller_request",
        "action_join_transport_group",
        "action_get_location",
        "action_answer_question",
        "action_schedule_followup",
        "action_default_fallback",
    }