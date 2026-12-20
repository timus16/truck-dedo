"""Health and metrics endpoints provided by add_observability."""


def test_health(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body == {"status": "ok", "service": "image-service"}


def test_metrics(client):
    resp = client.get("/metrics")
    assert resp.status_code == 200
    assert "text/plain" in resp.headers.get("content-type", "")
    assert b"http_requests_total" in resp.content or b"http_request_latency_seconds" in resp.content
