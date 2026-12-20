# rag-service: RAG over the truck catalog (FAISS + sentence-transformers).
# CPU-only torch wheel keeps the image smaller; the faiss-data volume at
# /app/data/faiss persists the index across restarts.
FROM python:3.11-slim

ENV PIP_NO_CACHE_DIR=1 PYTHONUNBUFFERED=1

WORKDIR /app

COPY shared/ shared/
COPY rag/ rag/

RUN pip install ./shared \
 && pip install torch --index-url https://download.pytorch.org/whl/cpu \
 && pip install -r rag/requirements.txt

EXPOSE 8004

CMD ["uvicorn", "rag.app:app", "--host", "0.0.0.0", "--port", "8004"]