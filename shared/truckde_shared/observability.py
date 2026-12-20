"""Prometheus observability wiring for FastAPI services."""

import logging
import time

logger = logging.getLogger(__name__)


def _get_or_register(name: str, registry, factory):
    """Return the collector already registered under ``name``, else register ``factory()``.

    Every Truck Dede service uses the same metric names on purpose (the
    ``service`` label distinguishes them), so registering a second service in
    one process - integration tests, the combined CI pytest run - would raise
    ``DuplicateTimeseries``. Reusing the existing collector keeps a single
    registry entry labeled per service instead.
    """
    collectors = getattr(registry, "_names_to_collectors", None)
    if collectors is not None:
        existing = collectors.get(name)
        if existing is not None:
            return existing
    return factory()


def add_observability(app, service_name: str) -> None:
    """Attach Prometheus metrics middleware, /health, and /metrics to a FastAPI app."""
    from prometheus_client import (
        CONTENT_TYPE_LATEST,
        REGISTRY,
        Counter,
        Histogram,
        generate_latest,
    )
    from starlette.requests import Request
    from starlette.responses import Response

    request_count = _get_or_register(
        "http_requests_total",
        REGISTRY,
        lambda: Counter(
            "http_requests_total",
            "Total HTTP requests",
            ["service", "method", "endpoint", "status"],
        ),
    )
    request_latency = _get_or_register(
        "http_request_latency_seconds",
        REGISTRY,
        lambda: Histogram(
            "http_request_latency_seconds",
            "HTTP request latency in seconds",
            ["service", "endpoint"],
        ),
    )

    @app.middleware("http")
    async def _observe(request: Request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        elapsed = time.perf_counter() - start

        route = request.scope.get("route")
        template = getattr(route, "path", None) if route is not None else None
        endpoint = template or request.url.path

        request_count.labels(
            service=service_name,
            method=request.method,
            endpoint=endpoint,
            status=str(response.status_code),
        ).inc()
        request_latency.labels(service=service_name, endpoint=endpoint).observe(elapsed)
        return response

    @app.get("/health")
    async def health():
        return {"status": "ok", "service": service_name}

    @app.get("/metrics")
    async def metrics():
        return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
