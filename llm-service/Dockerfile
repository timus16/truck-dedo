# =============================================================================
# llm-service: LLM abstraction layer (port 8000).
# Default backend is the deterministic stub so the whole stack runs on
# free-tier hosts (Render/Fly) with no GPU and no API keys. Set
# LLM_BACKEND=vllm + VLLM_BASE_URL on a GPU host for real generation.
# Build context is the REPO ROOT (see docker-compose.yml).
# =============================================================================
FROM python:3.11-slim

ENV PIP_NO_CACHE_DIR=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Shared library first (better layer caching), then the service itself.
COPY shared/ shared/
COPY llm-service/ llm-service/

RUN pip install ./shared && pip install -r llm-service/requirements.txt

WORKDIR /app/llm-service

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]