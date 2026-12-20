"""Application settings loaded from environment variables / .env file."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", case_sensitive=False
    )

    # Core
    database_url: str = "postgresql+psycopg://truckdedo:truckdedo@postgres:5432/truckdedo"
    secret_key: str = ""
    log_level: str = "INFO"

    # WhatsApp Cloud API
    whatsapp_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_verify_token: str = ""
    whatsapp_app_secret: str = ""
    whatsapp_graph_version: str = "v21.0"

    # Internal services
    rasa_url: str = "http://rasa:5005"
    image_service_url: str = "http://image-service:8001"
    mcp_server_url: str = "http://mcp-server:8002"
    llm_service_url: str = "http://llm-service:8000"
    rag_service_url: str = "http://rag-service:8004"
    whatsapp_gateway_url: str = "http://whatsapp-gateway:8003"

    # LLM backends
    # "auto" prefers a remote OpenAI-compatible endpoint (default NVIDIA NIM)
    # when LLM_API_KEY is set, otherwise falls back to the deterministic stub.
    llm_backend: str = "auto"
    llm_base_url: str = "https://integrate.api.nvidia.com/v1"
    llm_api_key: str = ""
    llm_model: str = "nvidia/nemotron-4-3b-instruct"
    # Local vLLM (GPU container) - opt-in only, used when LLM_BACKEND=vllm.
    vllm_base_url: str = "http://vllm:8000/v1"
    vllm_model: str = "nvidia/Nemotron-4-3B-Instruct"
    # Remote embeddings (OpenAI-compatible /v1/embeddings, default OpenAI
    # text-embedding-3-small). The local sentence-transformers model is still
    # available via EMBEDDING_BACKEND=local.
    embedding_model: str = "text-embedding-3-small"
    embeddings_url: str = "https://api.openai.com/v1"
    embeddings_api_key: str = ""
    embedding_backend: str = "auto"  # auto|remote|local|keyword
    faiss_index_path: str = "data/faiss"
    rag_backend: str = "faiss"
    ingest_token: str = ""

    # Analytics
    posthog_api_key: str = ""
    posthog_host: str = "https://us.i.posthog.com"


@lru_cache
def get_settings() -> Settings:
    return Settings()
