"""CLI ingestion: build the FAISS index from the vehicles table.

Usage:
    python -m rag.ingest [--limit N] [--index-path P]
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from truckde_shared.config import get_settings
from truckde_shared.db import make_engine, session_scope
from truckde_shared.models import Vehicle

from rag.embeddings import get_encoder
from rag.index import FaissIndex

logger = logging.getLogger(__name__)


def vehicle_document(vehicle: Vehicle, captions: list[str] | None = None) -> str:
    """One searchable document per vehicle."""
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


def fetch_vehicles(session: Session, limit: int | None = None) -> list[Vehicle]:
    stmt = select(Vehicle).order_by(Vehicle.id)
    if limit is not None:
        stmt = stmt.limit(limit)
    return list(session.scalars(stmt))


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


def ingest(database_url: str, index_path: str, limit: int | None = None) -> int:
    """Encode the catalog and save the FAISS index. Returns document count."""
    settings = get_settings()
    engine = make_engine(database_url)
    with session_scope(engine) as session:
        docs = build_documents(session, limit=limit)
    if not docs:
        logger.warning("No vehicles found in database; index not written")
        return 0
    encoder = get_encoder(settings)
    vectors = encoder.encode([doc["text"] for doc in docs])
    index = FaissIndex()
    index.build(vectors, docs)
    index.save(index_path)
    logger.info("Ingested %d documents into %s", len(docs), index_path)
    return len(docs)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m rag.ingest")
    parser.add_argument("--limit", type=int, default=None, help="Max vehicles to ingest")
    parser.add_argument("--index-path", type=str, default=None, help="FAISS index directory")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=get_settings().log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    settings = get_settings()
    index_path = args.index_path or settings.faiss_index_path
    try:
        count = ingest(settings.database_url, index_path, limit=args.limit)
    except Exception:
        logger.exception("Ingestion failed")
        return 1
    print(f"Ingested {count} documents into {os.path.abspath(index_path)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())