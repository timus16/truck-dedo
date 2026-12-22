"""rag-service FastAPI application (uvicorn target: rag.app:app).

Retrieval is mode-aware (see rag.embeddings.embedding_mode):
  * keyword mode (no EMBEDDINGS_API_KEY / EMBEDDING_BACKEND=keyword) -> lexical
    search over the catalog, works without a FAISS index or torch.
  * vector mode (remote/local embeddings) -> FAISS index is required; 503 when
    no index is built.
/ingest counts documents and returns index_path=null in keyword mode, and builds
the FAISS index in vector mode. /health always returns 200 with index_ready and
embedding_mode.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field
from truckde_shared.config import get_settings
from truckde_shared.db import make_engine, session_scope
from truckde_shared.observability import add_observability

from rag import pipeline as rag_pipeline
from rag.embeddings import embedding_mode, get_encoder
from rag.index import FaissIndex
from rag.ingest import count_documents
from rag.ingest import ingest as run_ingest

logger = logging.getLogger(__name__)

app = FastAPI(title="rag-service", version="1.0.0")


class SearchRequest(BaseModel):
    query: str = Field(..., min_length=1)
    top_k: int = Field(default=5, ge=1, le=50)


class AskRequest(BaseModel):
    question: str = Field(..., min_length=1)
    top_k: int = Field(default=4, ge=1, le=50)


class SearchResponse(BaseModel):
    results: list[dict[str, Any]]


class AskResponse(BaseModel):
    answer: str
    sources: list[dict[str, Any]]


class IngestResponse(BaseModel):
    documents: int
    index_path: str | None = None
    mode: str | None = None


@app.get("/health")
async def health() -> dict[str, Any]:
    index = getattr(app.state, "index", None)
    settings = get_settings()
    return {
        "status": "ok",
        "service": "rag-service",
        "index_ready": index is not None and index.size > 0,
        "embedding_mode": embedding_mode(settings),
    }


add_observability(app, "rag-service")


def _get_index_optional() -> FaissIndex | None:
    """Return the active index (state or loaded) or None; never raises."""
    index = getattr(app.state, "index", None)
    if index is not None:
        return index
    settings = get_settings()
    try:
        index = FaissIndex.load(settings.faiss_index_path)
    except Exception:  # noqa: BLE001 - optional index load; any failure means not built
        return None
    if index.size == 0:
        return None
    app.state.index = index
    return index


def _get_engine_factory() -> Callable[[], Any]:
    engine = getattr(app.state, "engine", None)
    if engine is None:
        engine = make_engine(get_settings().database_url)
        app.state.engine = engine
    return lambda: session_scope(engine)


def _get_encoder():
    encoder = getattr(app.state, "encoder", None)
    if encoder is None:
        encoder = get_encoder(get_settings())
        app.state.encoder = encoder
    return encoder


@app.post("/search", response_model=SearchResponse)
async def search(body: SearchRequest) -> SearchResponse:
    settings = get_settings()
    index = _get_index_optional()
    mode = embedding_mode(settings)
    if index is None and mode != "keyword":
        raise HTTPException(status_code=503, detail="index not built — run ingest")
    encoder = _get_encoder()
    results = rag_pipeline.search(
        _get_engine_factory(),
        body.query,
        top_k=body.top_k,
        encoder=encoder,
        index=index,
    )
    return SearchResponse(results=results)


@app.post("/ask", response_model=AskResponse)
async def ask(body: AskRequest) -> AskResponse:
    settings = get_settings()
    index = _get_index_optional()
    mode = embedding_mode(settings)
    if index is None and mode != "keyword":
        raise HTTPException(status_code=503, detail="index not built — run ingest")
    encoder = _get_encoder()
    if settings.rag_backend == "haystack" and index is not None:
        try:
            from rag.haystack_pipeline import run_haystack_query

            result = run_haystack_query(
                index=index,
                question=body.question,
                llm_service_url=settings.llm_service_url,
                encoder=encoder,
                top_k=body.top_k,
            )
            return AskResponse(answer=result["answer"], sources=result["sources"])
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc))
    result = rag_pipeline.ask(
        _get_engine_factory(),
        body.question,
        top_k=body.top_k,
        llm_service_url=settings.llm_service_url,
        encoder=encoder,
        index=index,
    )
    return AskResponse(answer=result["answer"], sources=result["sources"])


@app.post("/ingest", response_model=IngestResponse)
async def ingest_endpoint(
    x_ingest_token: str | None = Header(default=None),
) -> IngestResponse:
    import hmac

    settings = get_settings()
    if settings.ingest_token:
        if not x_ingest_token or not hmac.compare_digest(x_ingest_token, settings.ingest_token):
            raise HTTPException(status_code=401, detail="invalid or missing X-Ingest-Token")
    elif settings.app_env.lower() not in ("test", "dev", "development"):
        raise HTTPException(status_code=503, detail="INGEST_TOKEN must be configured in production")
    mode = embedding_mode(settings)
    index_path = getattr(app.state, "index_path", None) or settings.faiss_index_path
    if mode == "keyword":
        try:
            count = count_documents(settings.database_url)
        except Exception as exc:
            logger.exception("ingest failed")
            raise HTTPException(status_code=500, detail="ingest failed") from exc
        return IngestResponse(documents=count, index_path=None, mode="keyword")
    try:
        count = run_ingest(settings.database_url, index_path)
    except Exception as exc:
        logger.exception("ingest failed")
        raise HTTPException(status_code=500, detail="ingest failed") from exc
    app.state.index = FaissIndex.load(index_path)
    return IngestResponse(documents=count, index_path=index_path, mode="faiss")