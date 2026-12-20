# rag-service: RAG over the truck catalog (FAISS + embeddings).
#
# DEFAULT LIGHT IMAGE (fits Render/Fly 512 MB free tier):
#   faiss-cpu + haystack-ai + fastapi + httpx + sqlalchemy + psycopg + prometheus.
#   Embeddings come from a remote OpenAI-compatible /v1/embeddings endpoint
#   (default text-embedding-3-small) or keyword mode (no embeddings at all).
#   No torch / sentence-transformers installed by default.
#
# LOCAL sentence-transformers (opt-in, needs ~1 GB RAM):
#   docker build --build-arg INSTALL_LOCAL_EMBEDDINGS=1 -t truck-dede-rag:local .
#   (adds CPU torch + sentence-transformers on top of the light requirements)
#
# The faiss-data volume at /app/data/faiss persists the index across restarts.
FROM python:3.11-slim

ENV PIP_NO_CACHE_DIR=1 PYTHONUNBUFFERED=1

WORKDIR /app

COPY shared/ shared/
COPY rag/ rag/

ARG INSTALL_LOCAL_EMBEDDINGS=0

RUN pip install ./shared \
 && pip install -r rag/requirements.txt

# Opt-in local encoder path: CPU torch + sentence-transformers (heavy, ~1 GB).
RUN if [ "$INSTALL_LOCAL_EMBEDDINGS" = "1" ]; then \
      pip install torch --index-url https://download.pytorch.org/whl/cpu \
      && pip install sentence-transformers; \
    fi

EXPOSE 8004

CMD ["uvicorn", "rag.app:app", "--host", "0.0.0.0", "--port", "8004"]