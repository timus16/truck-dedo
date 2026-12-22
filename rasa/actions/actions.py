"""Custom Rasa actions for the Truck Dede WhatsApp marketplace bot."""

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from rasa_sdk import Action, Tracker
from rasa_sdk.executor import CollectingDispatcher
from truckde_shared.config import get_settings
from truckde_shared.db import session_scope
from truckde_shared.models import Conversation, FollowUp, MessageEvent
from truckde_shared.tracking import track

from actions import db as action_db
from actions import http_client

logger = logging.getLogger(__name__)


def _emit_texts(dispatcher: CollectingDispatcher, texts: list[str]) -> None:
    """Emit text responses via standard Rasa SDK utter_message(text=...)."""
    utter_message = getattr(dispatcher, "utter_message", None)
    if callable(utter_message):
        for text in texts:
            utter_message(text=text)
        return
    utter_texts = getattr(dispatcher, "utter_texts", None)
    if callable(utter_texts):
        utter_texts(texts)


WELCOME_TEXT = (
    "Welcome to Truck Dede! Your truck and vehicle marketplace on WhatsApp. "
    "How can I help you today?"
)
MAIN_MENU_TEXT = (
    "Please choose an option:\n"
    "1. Buy a truck\n"
    "2. Sell my truck\n"
    "3. Join transport group\n"
    "4. Share location\n"
    "Or just ask me anything!"
)
SELLER_CONFIRM_TEXT = (
    "Thanks! Your seller request has been submitted. "
    "Our team will contact you soon on this number."
)
GROUP_CONFIRM_TEXT = (
    "You are now part of the Truck Dede transport group! "
    "Members will share load offers with you."
)
FOLLOWUP_ACK_TEXT = (
    "Sure! I will follow up with you in 24 hours with matching trucks and loads."
)
FALLBACK_TEXT = (
    "Sorry, I did not get that. You can say: buy a truck, sell my truck, "
    "join transport group, or share your location."
)
SERVICE_ERROR_TEXT = (
    "Sorry, our services are busy right now. Please try again in a few minutes."
)
NO_PHOTOS_TEXT = (
    "I could not find matching trucks right now. "
    "Try again later or tell me what make you are looking for."
)
PHOTO_FALLBACK_TEXT = (
    "Sorry, I could not fetch photos right now. Please try again in a few minutes."
)
ASK_LOCATION_TEXT = (
    "Please share your location using the WhatsApp attachment button "
    "(Location), or type your city name."
)
PRICE_INFO_TEXT = (
    "Truck prices on Truck Dede range from $15,000 for older models up to "
    "$150,000 for new imported units. Ask me to show available trucks and "
    "I will send photos with prices."
)
LOAN_INFO_TEXT = (
    "We offer vehicle financing through partner banks: up to 5 years tenure, "
    "from 12% APR. Our agent will call you with a tailored quote."
)
AVAILABLE_INFO_TEXT = (
    "Yes! We have trucks available right now. Say 'show me trucks' and I "
    "will send you photos and prices."
)


def _sender_id(tracker: Any) -> str:
    sender = getattr(tracker, "sender_id", None)
    return str(sender) if sender else ""


def _latest_message(tracker: Any) -> dict[str, Any]:
    msg = getattr(tracker, "latest_message", None)
    if isinstance(msg, dict):
        return msg
    if msg is None:
        return {}
    return {"text": getattr(msg, "text", None), "entities": getattr(msg, "entities", [])}


def _latest_text(tracker: Any) -> str:
    msg = _latest_message(tracker)
    text = msg.get("text")
    return str(text) if text else ""


def _latest_intent_name(tracker: Any) -> str | None:
    msg = _latest_message(tracker)
    intent = msg.get("intent")
    if isinstance(intent, dict):
        return intent.get("name")
    if isinstance(intent, str):
        return intent
    return None


def _latest_entities(tracker: Any) -> list[dict[str, Any]]:
    msg = _latest_message(tracker)
    entities = msg.get("entities")
    return list(entities) if isinstance(entities, list) else []


def _get_slot(tracker: Any, name: str) -> str | None:
    getter = getattr(tracker, "get_slot", None)
    if callable(getter):
        value = getter(name)
        return str(value) if value is not None else None
    slots = getattr(tracker, "slots", {}) or {}
    value = slots.get(name)
    return str(value) if value is not None else None


def _get_conversation_id(engine, phone: str) -> UUID | None:
    with session_scope(engine) as session:
        conv = (
            session.query(Conversation)
            .filter(Conversation.phone_whatsapp == phone)
            .one_or_none()
        )
        return conv.id if conv else None


def _upsert_conversation(
    session,
    phone: str,
    intent: str | None = None,
    stage: str | None = None,
) -> Conversation:
    conv = (
        session.query(Conversation)
        .filter(Conversation.phone_whatsapp == phone)
        .one_or_none()
    )
    if conv is None:
        conv = Conversation(phone_whatsapp=phone, state={"stage": stage} if stage else {})
        session.add(conv)
    else:
        if stage is not None:
            state = dict(conv.state or {})
            state["stage"] = stage
            conv.state = state
        if intent:
            conv.last_intent = intent
    session.flush()
    return conv


def _insert_message_event(
    session,
    conversation_id: UUID | None,
    direction: str,
    text: str | None = None,
    payload: dict[str, Any] | None = None,
    intent: str | None = None,
) -> None:
    session.add(
        MessageEvent(
            conversation_id=conversation_id,
            direction=direction,
            channel="whatsapp",
            intent=intent,
            text=text,
            payload=payload,
        )
    )


def _record_incoming(
    tracker: Any,
    text: str | None = None,
    intent: str | None = None,
    stage: str | None = None,
) -> None:
    phone = _sender_id(tracker)
    if not phone:
        return
    engine = action_db.get_engine()
    try:
        with session_scope(engine) as session:
            conv = _upsert_conversation(session, phone, intent=intent, stage=stage)
            _insert_message_event(session, conv.id, "in", text=text, intent=intent)
    except Exception:
        logger.exception("Failed to record incoming message for phone=%s", phone)


def _schedule_followup(
    phone: str,
    template: str,
    delay: timedelta = timedelta(hours=24),
) -> None:
    if not phone:
        return
    engine = action_db.get_engine()
    try:
        with session_scope(engine) as session:
            conv = (
                session.query(Conversation)
                .filter(Conversation.phone_whatsapp == phone)
                .one_or_none()
            )
            scheduled_at = datetime.now(timezone.utc) + delay
            existing = (
                session.query(FollowUp)
                .filter(
                    FollowUp.phone_whatsapp == phone,
                    FollowUp.template == template,
                    FollowUp.status == "pending",
                )
                .first()
            )
            if existing is not None:
                existing.scheduled_at = scheduled_at
                if conv is not None:
                    existing.conversation_id = conv.id
            else:
                session.add(
                    FollowUp(
                        conversation_id=conv.id if conv else None,
                        phone_whatsapp=phone,
                        template=template,
                        scheduled_at=scheduled_at,
                        status="pending",
                    )
                )
    except Exception:
        logger.exception("Failed to schedule followup for phone=%s", phone)


def _format_price(value: Any) -> str | None:
    if value is None:
        return None
    try:
        amount = Decimal(str(value).replace("$", "").replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None
    if amount <= 0:
        return None
    return f"${amount:,.0f}"


def _extract_photos(response: Any) -> list[dict[str, Any]]:
    if isinstance(response, list):
        return [item for item in response if isinstance(item, dict)]
    if isinstance(response, dict):
        for key in ("photos", "results", "images", "items", "data"):
            value = response.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    return []


def _canned_answer(text: str) -> str:
    lowered = text.lower()
    if any(word in lowered for word in ("price", "cost", "how much", "expensive")):
        return PRICE_INFO_TEXT
    if any(word in lowered for word in ("loan", "financ", "installment", "credit")):
        return LOAN_INFO_TEXT
    if any(word in lowered for word in ("available", "stock", "in stock")):
        return AVAILABLE_INFO_TEXT
    return FALLBACK_TEXT


class ActionWelcome(Action):
    def name(self) -> str:
        return "action_welcome"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: dict[str, Any],
    ) -> list[dict[str, Any]]:
        text = _latest_text(tracker) or None
        _record_incoming(tracker, text=text, intent=_latest_intent_name(tracker), stage="welcome")
        _emit_texts(dispatcher, [WELCOME_TEXT])
        return []


class ActionMainMenu(Action):
    def name(self) -> str:
        return "action_main_menu"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: dict[str, Any],
    ) -> list[dict[str, Any]]:
        _emit_texts(dispatcher, [MAIN_MENU_TEXT])
        return []


class ActionVehicleSearch(Action):
    def name(self) -> str:
        return "action_vehicle_search"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: dict[str, Any],
    ) -> list[dict[str, Any]]:
        phone = _sender_id(tracker)
        text = _latest_text(tracker)
        query = text or "truck"
        try:
            response = http_client.post_json(
                f"{get_settings().image_service_url}/select_image",
                {"query": query, "count": 3},
                timeout=10.0,
            )
        except Exception:
            logger.exception("image-service select_image failed")
            _emit_texts(dispatcher, [PHOTO_FALLBACK_TEXT])
            return []

        photos = _extract_photos(response)[:3]
        if not photos:
            _emit_texts(dispatcher, [NO_PHOTOS_TEXT])
            return []

        lines = ["Here are matching trucks:"]
        for index, photo in enumerate(photos, start=1):
            caption = str(photo.get("caption") or "Truck")
            line = f"{index}. {caption}"
            price = _format_price(photo.get("price_usd", photo.get("price")))
            if price:
                line += f" - {price}"
            url = photo.get("url")
            if url:
                line += f"\n   {url}"
            lines.append(line)
        _emit_texts(dispatcher, lines)

        engine = action_db.get_engine()
        try:
            track(
                engine,
                "photo_sent",
                phone_whatsapp=phone or None,
                conversation_id=_get_conversation_id(engine, phone),
                metadata={"query": query, "count": len(photos)},
            )
        except Exception:
            logger.exception("Failed to track photo_sent")
        _schedule_followup(phone, "photo_request_24h", timedelta(hours=24))
        return []


class ActionSubmitSellerRequest(Action):
    def name(self) -> str:
        return "action_submit_seller_request"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: dict[str, Any],
    ) -> list[dict[str, Any]]:
        phone = _sender_id(tracker)
        payload = {
            "phone_whatsapp": phone,
            "name": _get_slot(tracker, "seller_name"),
            "vehicle_details": _get_slot(tracker, "vehicle_details"),
            "location": _get_slot(tracker, "vehicle_location"),
            "notes": _get_slot(tracker, "notes"),
        }
        try:
            http_client.post_json(
                f"{get_settings().mcp_server_url}/tools/submit_seller_request",
                payload,
                timeout=15.0,
            )
            _emit_texts(dispatcher, [SELLER_CONFIRM_TEXT])
        except Exception:
            logger.exception("submit_seller_request failed")
            _emit_texts(dispatcher, [SERVICE_ERROR_TEXT])
        return []


class ActionJoinTransportGroup(Action):
    def name(self) -> str:
        return "action_join_transport_group"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: dict[str, Any],
    ) -> list[dict[str, Any]]:
        phone = _sender_id(tracker)
        payload = {
            "phone_whatsapp": phone,
            "name": _get_slot(tracker, "member_name"),
            "location": _get_slot(tracker, "member_location"),
        }
        try:
            http_client.post_json(
                f"{get_settings().mcp_server_url}/tools/join_transport_group",
                payload,
                timeout=15.0,
            )
            _emit_texts(dispatcher, [GROUP_CONFIRM_TEXT])
        except Exception:
            logger.exception("join_transport_group failed")
            _emit_texts(dispatcher, [SERVICE_ERROR_TEXT])
        return []


class ActionGetLocation(Action):
    def name(self) -> str:
        return "action_get_location"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: dict[str, Any],
    ) -> list[dict[str, Any]]:
        phone = _sender_id(tracker)
        try:
            response = http_client.post_json(
                f"{get_settings().mcp_server_url}/tools/get_location",
                {"phone_whatsapp": phone},
                timeout=15.0,
            )
        except Exception:
            logger.exception("get_location failed")
            _emit_texts(dispatcher, [ASK_LOCATION_TEXT])
            return []

        data = response if isinstance(response, dict) else {}
        if isinstance(data.get("result"), dict):
            data = data["result"]
        locations = data.get("locations")
        if isinstance(locations, list) and locations and isinstance(locations[0], dict):
            data = locations[0]
        address = data.get("address")
        lat = data.get("lat", data.get("latitude"))
        lng = data.get("lng", data.get("longitude"))
        if address or (lat is not None and lng is not None):
            parts = []
            if address:
                parts.append(str(address))
            if lat is not None and lng is not None:
                parts.append(f"({lat}, {lng})")
            _emit_texts(dispatcher, ["Your location: " + " ".join(parts)])
        else:
            _emit_texts(dispatcher, [ASK_LOCATION_TEXT])
        return []


class ActionAnswerQuestion(Action):
    def name(self) -> str:
        return "action_answer_question"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: dict[str, Any],
    ) -> list[dict[str, Any]]:
        phone = _sender_id(tracker)
        text = _latest_text(tracker)
        intent = _latest_intent_name(tracker)

        if intent == "followup":
            _schedule_followup(phone, "user_request_followup", timedelta(hours=24))
            _emit_texts(dispatcher, [FOLLOWUP_ACK_TEXT])
            return []

        question = text or "truck information"
        try:
            response = http_client.post_json(
                f"{get_settings().rag_service_url}/ask",
                {"question": question, "top_k": 4},
                timeout=20.0,
            )
        except Exception:
            logger.exception("rag-service ask failed")
            _emit_texts(dispatcher, [_canned_answer(text or question)])
            return []

        data = response if isinstance(response, dict) else {}
        answer = data.get("answer") or data.get("text") or data.get("result")
        if answer:
            _emit_texts(dispatcher, [str(answer)])
        else:
            _emit_texts(dispatcher, [_canned_answer(text or question)])
        return []


class ActionScheduleFollowup(Action):
    def name(self) -> str:
        return "action_schedule_followup"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: dict[str, Any],
    ) -> list[dict[str, Any]]:
        phone = _sender_id(tracker)
        _schedule_followup(phone, "user_request_followup", timedelta(hours=24))
        _emit_texts(dispatcher, [FOLLOWUP_ACK_TEXT])
        return []


class ActionDefaultFallback(Action):
    def name(self) -> str:
        return "action_default_fallback"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: dict[str, Any],
    ) -> list[dict[str, Any]]:
        _emit_texts(dispatcher, [FALLBACK_TEXT])
        return []