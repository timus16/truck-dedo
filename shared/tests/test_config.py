"""Tests for truckde_shared.config."""

from truckde_shared.config import Settings, get_settings


def test_defaults():
    s = Settings(_env_file=None)
    assert s.database_url == "postgresql+psycopg://truckdedo:truckdedo@postgres:5432/truckdedo"
    assert s.log_level == "INFO"
    assert s.whatsapp_graph_version == "v21.0"
    assert s.rasa_url == "http://rasa:5005"
    assert s.image_service_url == "http://image-service:8001"
    assert s.mcp_server_url == "http://mcp-server:8002"
    assert s.llm_service_url == "http://llm-service:8000"
    assert s.rag_service_url == "http://rag-service:8004"
    assert s.whatsapp_gateway_url == "http://whatsapp-gateway:8003"
    assert s.llm_backend == "stub"
    assert s.vllm_model == "nvidia/Nemotron-4-3B-Instruct"
    assert s.embedding_model == "sentence-transformers/all-MiniLM-L6-v2"
    assert s.faiss_index_path == "data/faiss"
    assert s.rag_backend == "faiss"
    assert s.posthog_host == "https://us.i.posthog.com"


def test_env_override(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://x:y@localhost:5432/testdb")
    get_settings.cache_clear()
    try:
        s = get_settings()
        assert s.database_url == "postgresql+psycopg://x:y@localhost:5432/testdb"
    finally:
        get_settings.cache_clear()
