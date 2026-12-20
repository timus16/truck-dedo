FROM python:3.11-slim

ENV PIP_NO_CACHE_DIR=1 PYTHONUNBUFFERED=1

WORKDIR /app

COPY shared/ shared/
COPY rasa/ rasa/

RUN pip install ./shared && pip install "rasa>=3.6,<3.7" "rasa-sdk>=3.6,<3.7"

RUN rasa train

EXPOSE 5005 5055

ENTRYPOINT ["bash", "rasa/entrypoint.sh"]