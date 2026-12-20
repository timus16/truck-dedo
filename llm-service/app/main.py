"""FastAPI application for llm-service (LLM abstraction layer)."""

from __future__ import annotations

import logging

from fastapi import FastAPI
from prometheus_client import REGISTRY
from truckde_shared.config import Settings, get_settings
from truckde_shared.observability import add_observability

from .backends import get_backend, resolve_llm_backend_name
from .schemas import GenerateRequest, GenerateResponse, HealthResponse

logger = logging.getLogger(__name__)

SERVICE_NAME = "llm-service"


def _reset_observability_metrics() -> None:
    """Unregister the shared ``http_request*`` collectors from the default
    Prometheus registry so ``create_app()`` can be called more than once
    (module import plus per-test app creation) without DuplicateTimeseries."""
    unique: dict[int, object] = {}
    for name, collector in REGISTRY._names_to_collectors.items():
        if name.startswith("http_request"):
            unique[id(collector)] = collector
    for collector in unique.values():
        try:
            REGISTRY.unregister(collector)
        except ValueError:
            pass


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the llm-service FastAPI app.

    The active backend is created from ``settings`` at startup and stored on
    ``app.state.backend``; tests may replace it before issuing requests.

    :param settings: Optional pre-built settings (defaults to
        ``truckde_shared.config.get_settings()``).
    """
    settings = settings if settings is not None else get_settings()
    logging.basicConfig(level=settings.log_level.upper())

    app = FastAPI(title=SERVICE_NAME, version="1.0.0")

    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        # Registered BEFORE add_observability() so this route (which adds the
        # active backend name) takes precedence over the shared one.
        return HealthResponse(
            status="ok",
            service=SERVICE_NAME,
            backend=app.state.backend.name,
        )

    _reset_observability_metrics()
    add_observability(app, SERVICE_NAME)

    @app.post("/generate", response_model=GenerateResponse)
    async def generate(request: GenerateRequest) -> GenerateResponse:
        """Generate a reply using the configured backend."""
        result = await app.state.backend.generate(
            prompt=request.prompt,
            system=request.system,
            max_tokens=request.max_tokens,
            temperature=request.temperature,
        )
        return GenerateResponse(text=result.text, backend=result.backend)

    app.state.backend = get_backend(settings)
    effective = resolve_llm_backend_name(settings)
    logger.info(
        "llm-service ready backend=%s (llm_backend=%s) llm_model=%s",
        effective,
        settings.llm_backend,
        settings.llm_model,
    )
    if effective == "stub" and settings.llm_backend != "stub":
        logger.info(
            "Startup hint: LLM_API_KEY not set - using stub replies; "
            "set LLM_API_KEY for NVIDIA NIM (https://integrate.api.nvidia.com/v1)"
        )
    return app


app = create_app()