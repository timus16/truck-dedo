"""CRUD helpers for the studio service.

All functions take a SQLAlchemy ``Session``. Write helpers commit the session
so callers do not need to manage transactions.
"""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload
from truckde_shared.models import (
    Conversation,
    MessageEvent,
    Seller,
    UserLocation,
    Vehicle,
    VehiclePhoto,
)

from app.models import Distribution, Pitch


def create_listing(
    session: Session,
    make: str,
    model: str,
    year: int,
    price_usd: float,
    mileage_km: int | None = None,
    condition: str = "used",
    transmission: str | None = None,
    fuel: str | None = None,
    location: str | None = None,
    description: str | None = None,
    seller_name: str | None = None,
    seller_phone: str | None = None,
    status: str = "available",
) -> Vehicle:
    seller = None
    if seller_phone:
        seller = session.execute(
            select(Seller).where(Seller.phone_whatsapp == seller_phone)
        ).scalar_one_or_none()
        if seller is None and seller_name:
            seller = Seller(name=seller_name, phone_whatsapp=seller_phone, status="pending")
            session.add(seller)
            session.flush()
    vehicle = Vehicle(
        make=make,
        model=model,
        year=year,
        price_usd=price_usd,
        mileage_km=mileage_km,
        condition=condition,
        transmission=transmission,
        fuel=fuel,
        location=location,
        description=description,
        status=status,
        seller_id=seller.id if seller else None,
    )
    session.add(vehicle)
    session.commit()
    session.refresh(vehicle)
    return vehicle


def add_photos(
    session: Session, vehicle: Vehicle, items: list[tuple[str, str | None]]
) -> list[VehiclePhoto]:
    photos: list[VehiclePhoto] = []
    for url, caption in items:
        photo = VehiclePhoto(vehicle_id=vehicle.id, url=url, caption=caption)
        session.add(photo)
        photos.append(photo)
    session.commit()
    for photo in photos:
        session.refresh(photo)
    return photos


def get_listings(session: Session, status: str | None = None, limit: int = 50) -> list[Vehicle]:
    stmt = select(Vehicle).options(selectinload(Vehicle.photos))
    if status:
        stmt = stmt.where(Vehicle.status == status)
    stmt = stmt.order_by(Vehicle.created_at.desc()).limit(max(1, min(500, limit)))
    return list(session.scalars(stmt).all())


def get_listing(session: Session, listing_id: uuid.UUID) -> Vehicle | None:
    return session.get(Vehicle, listing_id)


def create_pitch(
    session: Session,
    vehicle_id: uuid.UUID | None,
    channel: str,
    title: str,
    body: str,
    images: list[str] | None = None,
    status: str = "draft",
    error: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> Pitch:
    pitch = Pitch(
        vehicle_id=vehicle_id,
        channel=channel,
        title=title,
        body=body,
        images=images or [],
        status=status,
        error=error,
        event_metadata=metadata,
    )
    session.add(pitch)
    session.commit()
    session.refresh(pitch)
    return pitch


def get_pitches(
    session: Session,
    channel: str | None = None,
    status: str | None = None,
    vehicle_id: uuid.UUID | None = None,
) -> list[Pitch]:
    stmt = select(Pitch).options(
        selectinload(Pitch.vehicle),
        selectinload(Pitch.distributions),
    )
    if channel:
        stmt = stmt.where(Pitch.channel == channel)
    if status:
        stmt = stmt.where(Pitch.status == status)
    if vehicle_id is not None:
        stmt = stmt.where(Pitch.vehicle_id == vehicle_id)
    stmt = stmt.order_by(Pitch.created_at.desc())
    return list(session.scalars(stmt).all())


def get_pitch(session: Session, pitch_id: uuid.UUID) -> Pitch | None:
    return session.get(Pitch, pitch_id)


def create_distribution(
    session: Session,
    pitch_id: uuid.UUID,
    channel: str,
    target: str,
    status: str = "pending",
    provider_message_id: str | None = None,
    error: str | None = None,
    sent_at=None,
) -> Distribution:
    dist = Distribution(
        pitch_id=pitch_id,
        channel=channel,
        target=target,
        status=status,
        provider_message_id=provider_message_id,
        error=error,
        sent_at=sent_at,
    )
    session.add(dist)
    session.commit()
    session.refresh(dist)
    return dist


def get_distributions(session: Session) -> list[Distribution]:
    stmt = select(Distribution).order_by(
        Distribution.sent_at.desc().nullslast(), Distribution.created_at.desc()
    )
    return list(session.scalars(stmt).all())


def upsert_conversation(
    session: Session, phone_whatsapp: str, source_channel: str = "whatsapp"
) -> Conversation:
    conv = session.execute(
        select(Conversation).where(Conversation.phone_whatsapp == phone_whatsapp)
    ).scalar_one_or_none()
    if conv is None:
        conv = Conversation(
            phone_whatsapp=phone_whatsapp, state={}, source_channel=source_channel
        )
        session.add(conv)
        session.commit()
        session.refresh(conv)
    return conv


def create_outbound_event(
    session: Session,
    conversation: Conversation,
    text: str,
    channel: str = "whatsapp",
    payload: dict[str, Any] | None = None,
) -> MessageEvent:
    event = MessageEvent(
        conversation_id=conversation.id,
        direction="out",
        channel=channel,
        text=text,
        payload=payload,
    )
    session.add(event)
    session.commit()
    session.refresh(event)
    return event


def get_messages(
    session: Session, conversation_id: uuid.UUID, limit: int = 50
) -> list[MessageEvent]:
    stmt = (
        select(MessageEvent)
        .where(MessageEvent.conversation_id == conversation_id)
        .order_by(MessageEvent.created_at.desc())
        .limit(limit)
    )
    return list(session.scalars(stmt).all())


def list_conversations(session: Session) -> list[tuple[Conversation, MessageEvent | None]]:
    conversations = list(
        session.execute(select(Conversation).order_by(Conversation.updated_at.desc())).scalars().all()
    )
    if not conversations:
        return []
    conv_ids = [c.id for c in conversations]
    events = session.scalars(
        select(MessageEvent)
        .where(MessageEvent.conversation_id.in_(conv_ids))
        .order_by(MessageEvent.created_at.desc())
    ).all()
    latest_by_conv: dict[uuid.UUID, MessageEvent] = {}
    for ev in events:
        if ev.conversation_id and ev.conversation_id not in latest_by_conv:
            latest_by_conv[ev.conversation_id] = ev
    return [(conv, latest_by_conv.get(conv.id)) for conv in conversations]


def get_vehicle_contact_phone(session: Session, vehicle_id: uuid.UUID | None) -> str | None:
    if vehicle_id is None:
        return None
    loc = (
        session.execute(
            select(UserLocation)
            .where(UserLocation.vehicle_id == vehicle_id)
            .order_by(UserLocation.created_at.desc())
            .limit(1)
        )
        .scalar_one_or_none()
    )
    if loc and loc.phone_whatsapp:
        return loc.phone_whatsapp
    vehicle = session.get(Vehicle, vehicle_id)
    if vehicle and vehicle.seller and vehicle.seller.phone_whatsapp:
        return vehicle.seller.phone_whatsapp
    return None
