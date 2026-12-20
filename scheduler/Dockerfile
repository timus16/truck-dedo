# Truck Dede scheduler image. Build context is the REPO ROOT:
#   docker build -f scheduler/Dockerfile -t truckdedo-scheduler .
FROM python:3.11-slim

ENV PIP_NO_CACHE_DIR=1 PYTHONUNBUFFERED=1

WORKDIR /app

COPY shared/ shared/
COPY scheduler/ scheduler/

RUN pip install ./shared \
 && pip install celery sqlalchemy "psycopg[binary]" httpx pydantic-settings

WORKDIR /app

# Default command runs the worker; docker-compose overrides `command` for the
# beat service: celery -A scheduler.celery_app beat --loglevel=INFO --schedule /tmp/celerybeat-schedule
CMD ["celery", "-A", "scheduler.celery_app", "worker", "--loglevel", "INFO"]