FROM python:3.11-slim

ENV PIP_NO_CACHE_DIR=1 PYTHONUNBUFFERED=1

WORKDIR /app

COPY shared/ shared/
COPY image-service/ image-service/

RUN pip install ./shared && pip install -r image-service/requirements.txt

WORKDIR /app/image-service

EXPOSE 8001

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8001"]
