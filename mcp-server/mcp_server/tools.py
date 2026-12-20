"""Pure tool functions for the Truck Dede MCP server.

Every tool takes a SQLAlchemy Engine plus keyword args and returns a plain
dict. No FastMCP / FastAPI imports here, so the logic is directly unit
testable on sqlite.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Engine, or_, select
from sqlalchemy.orm import Session
from truckde_shared.models import (
    SellerRequest,
    TransportGroupMember,
    UserLocation,
    Vehicle,
    VehiclePhoto,
)
from truckde_shared.tracking import track


def _coerce_uuid(value):
    """Parse a UUID string; return None when malformed."""
    try:
        return uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        return None


def _get_vehicle(session, vehicle_id):
    """session.get(Vehicle, uuid) tolerating string ids; None if not found."""
    uid = _coerce_uuid(vehicle_id)
    if uid is None:
        return None
    return session.get(Vehicle, uid)


def _session(engine: Engine) -> Session:
    """Return a Session bound to engine; caller owns lifecycle."""
    from truckde_shared.db import session_factory

    return session_factory(engine)()


def _vehicle_to_dict(v: Vehicle) -> dict[str, Any]:
    """Serialize a Vehicle row to the public tool response shape."""
    return {
        "id": str(v.id),
        "make": v.make,
        "model": v.model,
        "year": v.year,
        "price_usd": float(v.price_usd) if v.price_usd is not None else None,
        "condition": v.condition,
        "transmission": v.transmission,
        "fuel": v.fuel,
        "location": v.location,
        "description": v.description,
        "status": v.status,
    }


def get_vehicle_info(
    engine: Engine,
    vehicle_id: str | None = None,
    query: str | None = None,
) -> dict[str, Any]:
    """Return the single best-matching vehicle as {"vehicle": {...}}.

    If ``vehicle_id`` is given it must match exactly (UUID). Otherwise
    ``query`` is matched case-insensitively (ilike) against make, model and
    description, preferring status='available'. Returns
    {"error": "vehicle not found"} when nothing matches.
    """
    session = _session(engine)
    try:
        if vehicle_id:
            v = _get_vehicle(session, vehicle_id)
            if v is None:
                return {"error": "vehicle not found"}
            return {"vehicle": _vehicle_to_dict(v)}

        if not query:
            return {"error": "vehicle not found"}

        q = f"%{query.lower()}%"
        stmt = (
            select(Vehicle)
            .where(
                or_(
                    Vehicle.make.ilike(q),
                    Vehicle.model.ilike(q),
                    Vehicle.description.ilike(q),
                )
            )
            .order_by(Vehicle.status != "available", Vehicle.created_at.desc())
            .limit(1)
        )
        v = session.execute(stmt).scalar_one_or_none()
        if v is None:
            return {"error": "vehicle not found"}
        return {"vehicle": _vehicle_to_dict(v)}
    finally:
        session.close()


def get_vehicle_photos(
    engine: Engine,
    vehicle_id: str,
    limit: int = 5,
) -> dict[str, Any]:
    """Return photos for a vehicle ordered is_primary desc, sort_order asc."""
    session = _session(engine)
    try:
        v = _get_vehicle(session, vehicle_id)
        if v is None:
            return {"error": "vehicle not found"}
        stmt = (
            select(VehiclePhoto)
            .where(VehiclePhoto.vehicle_id == v.id)
            .order_by(VehiclePhoto.is_primary.desc(), VehiclePhoto.sort_order.asc())
            .limit(limit)
        )
        photos = session.execute(stmt).scalars().all()
        return {
            "vehicle_id": str(v.id),
            "images": [
                {
                    "url": p.url,
                    "caption": p.caption,
                    "price_usd": float(p.price_usd) if p.price_usd is not None else None,
                }
                for p in photos
            ],
        }
    finally:
        session.close()


def submit_seller_request(
    engine: Engine,
    phone_whatsapp: str,
    name: str,
    vehicle_details: str,
    location: str | None = None,
    notes: str | None = None,
    photos: list[Any] | None = None,
) -> dict[str, Any]:
    """Insert a new SellerRequest and track the seller_request KPI event."""
    req = SellerRequest(
        phone_whatsapp=phone_whatsapp,
        seller_name=name,
        vehicle_make=vehicle_details,
        location=location,
        notes=notes,
        photos=photos,
        status="new",
    )
    session = _session(engine)
    try:
        session.add(req)
        session.commit()
        request_id = str(req.id)
    finally:
        session.close()

    track(
        engine,
        "seller_request",
        phone_whatsapp=phone_whatsapp,
        metadata={"request_id": request_id, "name": name},
    )
    return {"request_id": request_id, "status": "new"}


def join_transport_group(
    engine: Engine,
    phone_whatsapp: str,
    name: str,
    location: str | None = None,
) -> dict[str, Any]:
    """Upsert a TransportGroupMember by phone and track the group_join event.

    Idempotent: re-joining with the same phone reactivates the existing
    row and returns the same member_id.
    """
    session = _session(engine)
    try:
        existing = session.execute(
            select(TransportGroupMember)
            .where(TransportGroupMember.phone_whatsapp == phone_whatsapp)
            .limit(1)
        ).scalar_one_or_none()
        if existing is not None:
            existing.active = True
            existing.name = name
            if location is not None:
                existing.location = location
            member = existing
        else:
            member = TransportGroupMember(
                phone_whatsapp=phone_whatsapp,
                name=name,
                location=location,
                active=True,
            )
            session.add(member)
        session.commit()
        member_id = str(member.id)
    finally:
        session.close()

    track(
        engine,
        "group_join",
        phone_whatsapp=phone_whatsapp,
        metadata={"member_id": member_id, "name": name},
    )
    return {
        "member_id": member_id,
        "status": "joined",
        "phone_whatsapp": phone_whatsapp,
    }


def get_location(
    engine: Engine,
    phone_whatsapp: str | None = None,
    vehicle_id: str | None = None,
) -> dict[str, Any]:
    """Return the most recent locations for a phone, or a vehicle's location."""
    session = _session(engine)
    try:
        if phone_whatsapp:
            stmt = (
                select(UserLocation)
                .where(UserLocation.phone_whatsapp == phone_whatsapp)
                .order_by(UserLocation.created_at.desc())
                .limit(5)
            )
            rows = session.execute(stmt).scalars().all()
            return {
                "phone_whatsapp": phone_whatsapp,
                "locations": [
                    {
                        "lat": r.lat,
                        "lng": r.lng,
                        "address": r.address,
                        "source": r.source,
                        "created_at": r.created_at.isoformat() if r.created_at else None,
                    }
                    for r in rows
                ],
            }

        if vehicle_id:
            v = _get_vehicle(session, vehicle_id)
            if v is None:
                return {"error": "vehicle not found"}
            stmt = (
                select(UserLocation)
                .where(UserLocation.vehicle_id == v.id)
                .order_by(UserLocation.created_at.desc())
                .limit(5)
            )
            rows = session.execute(stmt).scalars().all()
            return {
                "vehicle_id": str(v.id),
                "vehicle_location": v.location,
                "locations": [
                    {
                        "lat": r.lat,
                        "lng": r.lng,
                        "address": r.address,
                        "source": r.source,
                        "created_at": r.created_at.isoformat() if r.created_at else None,
                    }
                    for r in rows
                ],
            }

        return {"error": "provide phone_whatsapp or vehicle_id"}
    finally:
        session.close()