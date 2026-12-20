"""Health and metrics endpoints."""


def test_health(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["service"] == "studio"
    assert body["storage"] == "local"
    assert body["whatsapp"] is False
    assert body["social_meta"] is False
    assert "llm_backend" in body


def test_metrics(client):
    resp = client.get("/metrics")
    assert resp.status_code == 200
    assert "text/plain" in resp.headers.get("content-type", "")
    body = resp.text
    assert "http_requests_total" in body or "http_request_latency_seconds" in body
