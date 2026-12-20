"""Shared document building for ingestion and keyword retrieval.

Single source of truth for the per-vehicle text used by both the FAISS index
(rag.ingest) and lexical keyword search (rag.pipeline.keyword_search).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from truckde_shared.models import Vehicle


def fetch_vehicles(session: Session, limit: int | None = None) -> list[Vehicle]:
    stmt = select(Vehicle).order_by(Vehicle.id)
    if limit is not None:
        stmt = stmt.limit(limit)
    return list(session.scalars(stmt))


def vehicle_document(vehicle: Vehicle, captions: list[str] | None = None) -> str:
    """One searchable document per vehicle (make/model/year/price/condition/...)."""
    captions = captions or []
    price = f"${vehicle.price_usd:,.0f}" if vehicle.price_usd is not None else "$0"
    parts = [
        f"{vehicle.make} {vehicle.model} {vehicle.year}",
        price,
        vehicle.condition,
        vehicle.transmission or "unknown transmission",
        vehicle.fuel or "unknown fuel",
        vehicle.location or "unknown location",
    ]
    head = " | ".join(parts) + "."
    if vehicle.description:
        head += f" {vehicle.description}"
    if captions:
        head += " Photos: " + "; ".join(captions) + "."
    return head


def build_documents(session: Session, limit: int | None = None) -> list[dict[str, Any]]:
    """Return [{"vehicle_id", "text", "extra"}] for the catalog."""
    docs: list[dict[str, Any]] = []
    for vehicle in fetch_vehicles(session, limit=limit):
        captions = [
            photo.caption
            for photo in sorted(vehicle.photos, key=lambda p: (p.sort_order or 0))
            if photo.caption
        ]
        text = vehicle_document(vehicle, captions)
        price = vehicle.price_usd
        if isinstance(price, Decimal):
            price = float(price)
        extra = {
            "make": vehicle.make,
            "model": vehicle.model,
            "year": vehicle.year,
            "price_usd": price,
            "status": vehicle.status,
            "location": vehicle.location,
        }
        docs.append({"vehicle_id": str(vehicle.id), "text": text, "extra": extra})
    return docs