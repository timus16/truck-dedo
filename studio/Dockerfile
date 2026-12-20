FROM python:3.11-slim

ENV PIP_NO_CACHE_DIR=1 PYTHONUNBUFFERED=1

WORKDIR /app

COPY shared/ shared/
COPY studio/ studio/

RUN pip install ./shared && pip install -r studio/requirements.txt

WORKDIR /app/studio

EXPOSE 8005

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8005"]

# User uploads are stored under /app/data/uploads (STORAGE_BACKEND=local).
# Persist with a volume (e.g. studio-uploads:/app/data/uploads) across recreations.
