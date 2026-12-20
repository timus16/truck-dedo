"""Cross-service API contract tests, all in-process (no network).

Each service is exercised through its real FastAPI app on a shared sqlite
engine; assertions pin the exact response shapes other services consume:
image-service /select_image, the mcp-server REST tool mirror, llm-service
/generate + /health, and rag-service /search + /ask + the /ingest token gate.
"""

import uuid


class TestImageServiceContract:
    def test_select_image_exact_response_shape(self, image_client, vehicle_ids):
        resp = image_client.post("/select_image", json={"query": "volvo", "count": 3})
        assert resp.status_code == 200
        body = resp.json()
        assert set(body.keys()) == {"vehicle_id", "make", "model", "images"}
        assert body["vehicle_id"] == vehicle_ids["volvo"]
        assert body["make"] == "Volvo"
        assert body["model"] == "FH16"
        assert len(body["images"]) == 2
        for img in body["images"]:
            assert set(img.keys()) == {"url", "caption", "price_usd"}
        by_url = {img["url"]: img for img in body["images"]}
        assert by_url["https://img.test/volvo-b"]["price_usd"] == 139500.00
        assert by_url["https://img.test/volvo-a"]["price_usd"] == 145000.00

    def test_select_image_by_vehicle_id(self, image_client, vehicle_ids):
        resp = image_client.post(
            "/select_image", json={"vehicle_id": vehicle_ids["volvo"]}
        )
        assert resp.status_code == 200
        assert resp.json()["vehicle_id"] == vehicle_ids["volvo"]

    def test_select_image_404_malformed_vehicle_id(self, image_client):
        resp = image_client.post("/select_image", json={"vehicle_id": "not-a-uuid"})
        assert resp.status_code == 404
        assert resp.json() == {"detail": "vehicle not found"}

    def test_select_image_404_unknown_vehicle_id(self, image_client):
        resp = image_client.post(
            "/select_image", json={"vehicle_id": str(uuid.uuid4())}
        )
        assert resp.status_code == 404
        assert resp.json() == {"detail": "vehicle not found"}


class TestMcpRestMirrorContract:
    def test_get_vehicle_info_shape(self, mcp_client, vehicle_ids):
        resp = mcp_client.post("/tools/get_vehicle_info", json={"query": "volvo"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        vehicle = body["result"]["vehicle"]
        assert vehicle["id"] == vehicle_ids["volvo"]
        assert vehicle["make"] == "Volvo"
        assert vehicle["model"] == "FH16"
        assert isinstance(vehicle["price_usd"], float)

    def test_get_vehicle_photos_shape(self, mcp_client, vehicle_ids):
        resp = mcp_client.post(
            "/tools/get_vehicle_photos", json={"vehicle_id": vehicle_ids["volvo"]}
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        result = body["result"]
        assert result["vehicle_id"] == vehicle_ids["volvo"]
        assert len(result["images"]) == 2
        for img in result["images"]:
            assert set(img.keys()) == {"url", "caption", "price_usd"}

    def test_submit_seller_request_shape(self, mcp_client):
        resp = mcp_client.post(
            "/tools/submit_seller_request",
            json={
                "phone_whatsapp": "+15550105555",
                "name": "Contract Seller",
                "vehicle_details": "Scania R500 2019",
                "location": "Hamburg",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        result = body["result"]
        assert set(result.keys()) == {"request_id", "status"}
        assert result["status"] == "new"
        uuid.UUID(result["request_id"])

    def test_join_transport_group_shape(self, mcp_client):
        resp = mcp_client.post(
            "/tools/join_transport_group",
            json={
                "phone_whatsapp": "+15550106666",
                "name": "Contract Driver",
                "location": "Lagos",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        result = body["result"]
        assert set(result.keys()) == {"member_id", "status", "phone_whatsapp"}
        assert result["status"] == "joined"
        assert result["phone_whatsapp"] == "+15550106666"

    def test_get_location_shape(self, mcp_client):
        resp = mcp_client.post(
            "/tools/get_location", json={"phone_whatsapp": "+15550000000"}
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        result = body["result"]
        assert result["phone_whatsapp"] == "+15550000000"
        assert result["locations"] == []

    def test_unknown_tool_404_shape(self, mcp_client):
        resp = mcp_client.post("/tools/no_such_tool", json={})
        assert resp.status_code == 404
        assert resp.json() == {"ok": False, "error": "unknown tool"}


class TestLlmServiceContract:
    def test_generate_stub_shape(self, llm_client):
        resp = llm_client.post(
            "/generate", json={"prompt": "tell me about trucks", "max_tokens": 64}
        )
        assert resp.status_code == 200
        body = resp.json()
        assert set(body.keys()) == {"text", "backend"}
        assert body["backend"] == "stub"
        assert body["text"].startswith("[stub] ")

    def test_health_reports_backend(self, llm_client):
        resp = llm_client.get("/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert body["service"] == "llm-service"
        assert body["backend"] == "stub"


class TestRagServiceContract:
    def test_search_shape(self, rag_client):
        resp = rag_client.post("/search", json={"query": "Volvo FH16", "top_k": 2})
        assert resp.status_code == 200
        body = resp.json()
        assert set(body.keys()) == {"results"}
        assert len(body["results"]) == 2
        for result in body["results"]:
            assert set(result.keys()) == {"text", "score", "vehicle_id", "extra"}
            assert isinstance(result["score"], float)

    def test_ask_shape(self, rag_client, monkeypatch):
        import rag.app as rag_app

        monkeypatch.setattr(
            rag_app.rag_pipeline,
            "_call_llm",
            lambda url, prompt, max_tokens=300: "Volvo FH16 costs $145,000.",
        )
        resp = rag_client.post(
            "/ask", json={"question": "How much is the Volvo?", "top_k": 2}
        )
        assert resp.status_code == 200
        body = resp.json()
        assert set(body.keys()) == {"answer", "sources"}
        assert body["answer"] == "Volvo FH16 costs $145,000."
        assert len(body["sources"]) == 2
        for source in body["sources"]:
            assert set(source.keys()) == {"vehicle_id", "text", "score"}

    def test_ingest_requires_token(self, rag_client, monkeypatch):
        from truckde_shared.config import Settings

        import rag.app as rag_app

        monkeypatch.setattr(
            rag_app, "get_settings", lambda: Settings(ingest_token="secret123")
        )
        resp = rag_client.post("/ingest")
        assert resp.status_code == 401
        resp = rag_client.post("/ingest", headers={"X-Ingest-Token": "wrong"})
        assert resp.status_code == 401
