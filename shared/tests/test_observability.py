"""Tests for observability.add_observability()."""

import pytest

fastapi = pytest.importorskip("fastapi")

from fastapi.testclient import TestClient
from truckde_shared.observability import add_observability


def test_health_and_metrics():
    app = fastapi.FastAPI()
    add_observability(app, "test-service")
    client = TestClient(app)

    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["service"] == "test-service"

    client.get("/health")

    r2 = client.get("/metrics")
    assert r2.status_code == 200
    assert b"http_requests_total" in r2.content
