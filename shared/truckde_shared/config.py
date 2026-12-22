"""Application settings loaded from environment variables / .env file."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", case_sensitive=False
    )

    # Core
    database_url: str = "postgresql+psycopg://truckdedo:truckdedo@postgres:5432/truckdedo"
    redis_url: str = ""
    secret_key: str = ""
    log_level: str = "INFO"
    app_env: str = "development"  # development | production | test
    brand_name: str = "Truck Dede"
    default_currency: str = "INR"
    default_language: str = "en"

    # Auth / RBAC (dashboard & CRM)
    auth_required: bool = True
    admin_email: str = "admin@truckdede.local"
    admin_password: str = ""
    session_cookie_name: str = "td_session"
    session_cookie_secure: bool = False
    session_ttl_hours: int = 24
    internal_api_token: str = ""

    # WhatsApp Cloud API
    whatsapp_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_verify_token: str = ""
    whatsapp_app_secret: str = ""
    whatsapp_graph_version: str = "v23.0"
    whatsapp_video_max_mb: int = 16

    # Meta social publishing & media sync (Facebook Page + Instagram Business)
    meta_access_token: str = ""
    meta_api_version: str = "v23.0"
    meta_page_id: str = ""
    meta_ig_user_id: str = ""
    meta_app_secret: str = ""
    meta_verify_token: str = ""

    # Storage (Cloudflare R2 / S3-compatible recommended for cloud)
    storage_backend: str = "local"  # local | r2
    upload_dir: str = "/app/data/uploads"
    max_upload_mb: int = 25
    r2_endpoint_url: str = ""
    r2_access_key_id: str = ""
    r2_secret_access_key: str = ""
    r2_bucket_name: str = ""
    r2_public_base_url: str = ""
    studio_base_url: str = "http://localhost:8005"

    # CRM / After-sales
    crm_default_owner: str = "sales"
    crm_stale_deal_days: int = 7
    support_sla_hours: int = 24
    rep_notify_phone: str = ""

    # Free Open-Source CRM / Gateway Bridges (Chatwoot & Evolution API)
    chatwoot_base_url: str = ""
    chatwoot_api_token: str = ""
    chatwoot_account_id: str = "1"
    chatwoot_webhook_secret: str = ""
    evolution_base_url: str = ""
    evolution_api_key: str = ""
    evolution_instance: str = "truckdedo"

    # Internal services (legacy microservice mode)
    rasa_url: str = "http://rasa:5005"
    image_service_url: str = "http://image-service:8001"
    mcp_server_url: str = "http://mcp-server:8002"
    llm_service_url: str = "http://llm-service:8000"
    rag_service_url: str = "http://rag-service:8004"
    whatsapp_gateway_url: str = "http://whatsapp-gateway:8003"

    # LLM backends (NVIDIA NIM remote endpoint default)
    llm_backend: str = "auto"  # auto | remote | vllm | stub
    llm_base_url: str = "https://integrate.api.nvidia.com/v1"
    llm_api_key: str = ""
    llm_model: str = "nvidia/nemotron-3.5-lightning-30b-a3b"
    # Local vLLM (GPU container) - opt-in only, used when LLM_BACKEND=vllm.
    vllm_base_url: str = "http://vllm:8000/v1"
    vllm_model: str = "nvidia/Nemotron-4-3B-Instruct"

    # Embeddings (NVIDIA NIM compatible /v1/embeddings or keyword fallback)
    embedding_model: str = "nvidia/nemotron-3.5-embed-8b"
    embeddings_url: str = "https://integrate.api.nvidia.com/v1"
    embeddings_api_key: str = ""
    embedding_backend: str = "auto"  # auto | remote | local | keyword
    faiss_index_path: str = "data/faiss"
    rag_backend: str = "faiss"
    ingest_token: str = ""

    # Analytics
    posthog_api_key: str = ""
    posthog_host: str = "https://us.i.posthog.com"

    @property
    def effective_embeddings_key(self) -> str:
        return self.embeddings_api_key or self.llm_api_key


@lru_cache
def get_settings() -> Settings:
    return Settings()
