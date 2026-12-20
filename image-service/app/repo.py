"""SQLAlchemy query functions for vehicles and photos.

All functions take a SQLAlchemy Session and never touch global state.
Case-insensitive keyword matching uses func.lower().like so the same SQL
works on both SQLite (tests) and PostgreSQL (production).
"""

import uuid
from collections.abc import Sequence

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session
from truckde_shared.models import Vehicle, VehiclePhoto


def get_vehicle_by_id(session: Session, vehicle_id: uuid.UUID) -> Vehicle | None:
    """Return the vehicle with the given id, or None."""
    return session.get(Vehicle, vehicle_id)


def search_vehicles(
    session: Session, keywords: Sequence[str]
) -> list[Vehicle]:
    """Return vehicles whose make, model, or description matches ANY keyword.

    Each keyword is matched case-insensitively as a substring
    (``lower(col) LIKE '%kw%'``). Results prefer status='available',
    then most recently created first.
    """
    conds = []
    for kw in keywords:
        like = f"%{kw.lower()}%"
        conds.append(func.lower(Vehicle.make).like(like))
        conds.append(func.lower(Vehicle.model).like(like))
        conds.append(func.lower(Vehicle.description).like(like))
    stmt = (
        select(Vehicle)
        .where(or_(*conds))
        .order_by(
            case((Vehicle.status == "available", 0), else_=1),
            Vehicle.created_at.desc(),
        )
    )
    return list(session.scalars(stmt).all())


def get_random_available_vehicle(session: Session) -> Vehicle | None:
    """Return a random vehicle with status='available', or None."""
    stmt = (
        select(Vehicle)
        .where(Vehicle.status == "available")
        .order_by(func.random())
        .limit(1)
    )
    return session.scalars(stmt).first()


def get_vehicle_photos(session: Session, vehicle_id: uuid.UUID) -> list[VehiclePhoto]:
    """Return a vehicle's photos ordered primary-first, then sort_order."""
    stmt = (
        select(VehiclePhoto)
        .where(VehiclePhoto.vehicle_id == vehicle_id)
        .order_by(VehiclePhoto.is_primary.desc().nullslast(), VehiclePhoto.sort_order.asc())
    )
    return list(session.scalars(stmt).all())


def list_vehicles(
    session: Session,
    status: str | None = None,
    limit: int = 50,
) -> list[tuple[Vehicle, str | None]]:
    """Return (vehicle, primary_photo_url) pairs ordered by created_at desc.

    Optionally filter by status and cap the number of rows with limit.
    """
    stmt = select(Vehicle)
    if status is not None:
        stmt = stmt.where(Vehicle.status == status)
    stmt = stmt.order_by(Vehicle.created_at.desc()).limit(limit)
    vehicles = list(session.scalars(stmt).all())

    result: list[tuple[Vehicle, str | None]] = []
    for vehicle in vehicles:
        primary = next((p for p in vehicle.photos if p.is_primary), None)
        result.append((vehicle, primary.url if primary is not None else None))
    return result
