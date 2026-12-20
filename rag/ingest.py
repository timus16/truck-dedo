"""CLI ingestion: build the FAISS index from the vehicles table.

Usage:
    python -m rag.ingest [--limit N] [--index-path P]

In keyword mode (no EMBEDDINGS_API_KEY / EMBEDDING_BACKEND=keyword) no encoder
is available, so no FAISS index is built; the CLI prints a notice and exits 0.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys

from truckde_shared.config import get_settings
from truckde_shared.db import make_engine, session_scope

from rag.documents import build_documents, fetch_vehicles, vehicle_document
from rag.embeddings import get_encoder
from rag.index import FaissIndex

logger = logging.getLogger(__name__)

# Re-exported for backward compatibility (tests import these from rag.ingest).
__all__ = [
    "build_documents",
    "count_documents",
    "fetch_vehicles",
    "ingest",
    "main",
    "vehicle_document",
]


def count_documents(database_url: str, limit: int | None = None) -> int:
    """Count catalog documents without encoding (keyword-mode /ingest)."""
    engine = make_engine(database_url)
    with session_scope(engine) as session:
        docs = build_documents(session, limit=limit)
    return len(docs)


def ingest(database_url: str, index_path: str, limit: int | None = None) -> int:
    """Encode the catalog and save the FAISS index. Returns document count.

    In keyword mode (encoder is None) nothing is written; returns 0 after
    printing a notice so the CLI exits cleanly.
    """
    settings = get_settings()
    encoder = get_encoder(settings)
    if encoder is None:
        print("keyword mode: no index built; use EMBEDDING_BACKEND=remote for vector search")
        return 0
    engine = make_engine(database_url)
    with session_scope(engine) as session:
        docs = build_documents(session, limit=limit)
    if not docs:
        logger.warning("No vehicles found in database; index not written")
        return 0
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
    if count == 0:
        print(f"No documents indexed into {os.path.abspath(index_path)}")
        return 0
    print(f"Ingested {count} documents into {os.path.abspath(index_path)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())