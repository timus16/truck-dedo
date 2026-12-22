FROM python:3.11-slim

ENV PIP_NO_CACHE_DIR=1 PYTHONUNBUFFERED=1

# Install ffmpeg so oversized social videos/Reels can be compressed under WhatsApp's 16 MB limit
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*

# Run as a non-root user for container hardening
RUN useradd --create-home --shell /bin/bash appuser

WORKDIR /app

COPY shared/ /app/shared/
COPY studio/requirements.txt /app/studio/requirements.txt
RUN pip install /app/shared -r /app/studio/requirements.txt

COPY studio/app/ /app/app/

RUN mkdir -p /app/data/uploads && chown -R appuser:appuser /app
USER appuser

EXPOSE 8005
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8005}"]
