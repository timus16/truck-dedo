"""rag-service FastAPI application (uvicorn target: rag.app:app)."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field
from truckde_shared.config import get_settings
from truckde_shared.db import make_engine, session_scope
from truckde_shared.observability import add_observability

from rag import pipeline as rag_pipeline
from rag.embeddings import get_encoder
from rag.index import FaissIndex
from rag.ingest import ingest as run_ingest

logger = logging.getLogger(__name__)

app = FastAPI(title="rag-service", version="1.0.0")

# Own /health BEFORE add_observability so our route wins (first match in FastAPI).
@app.get("/health")
async def health() -> dict[str, Any]:
    index = getattr(app.state, "index", None)
    return {
        "status": "ok",
        "service": "rag-service",
        "index_ready": index is not None and index.size > 0,
    }


add_observability(app, "rag-service")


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
    index_path: str


def _get_index() -> FaissIndex:
    """Return the active index; tests may override app.state.index/encoder."""
    index = getattr(app.state, "index", None)
    if index is None:
        settings = get_settings()
        try:
            index = FaissIndex.load(settings.faiss_index_path)
        except (FileNotFoundError, RuntimeError):
            raise HTTPException(status_code=503, detail="index not built — run ingest")
        app.state.index = index
    if index.size == 0:
        raise HTTPException(status_code=503, detail="index not built — run ingest")
    return index


def _get_engine_factory():
    engine = getattr(app.state, "engine", None)
    if engine is None:
        engine = make_engine(get_settings().database_url)
        app.state.engine = engine
    return lambda: session_scope(engine)


@app.post("/search", response_model=SearchResponse)
async def search(body: SearchRequest) -> SearchResponse:
    index = _get_index()
    encoder = getattr(app.state, "encoder", None) or get_encoder(get_settings())
    app.state.encoder = encoder
    results = rag_pipeline._retrieve(
        _get_engine_factory(), encoder, index, body.query, body.top_k
    )
    return SearchResponse(results=results)


@app.post("/ask", response_model=AskResponse)
async def ask(body: AskRequest) -> AskResponse:
    index = _get_index()
    encoder = getattr(app.state, "encoder", None) or get_encoder(get_settings())
    app.state.encoder = encoder
    settings = get_settings()
    if settings.rag_backend == "haystack":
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
    settings = get_settings()
    if settings.ingest_token and x_ingest_token != settings.ingest_token:
        raise HTTPException(status_code=401, detail="invalid or missing X-Ingest-Token")
    index_path = getattr(app.state, "index_path", None) or settings.faiss_index_path
    try:
        count = run_ingest(settings.database_url, index_path)
    except Exception as exc:
        logger.exception("ingest failed")
        raise HTTPException(status_code=500, detail=f"ingest failed: {exc}")
    app.state.index = FaissIndex.load(index_path)
    return IngestResponse(documents=count, index_path=index_path)