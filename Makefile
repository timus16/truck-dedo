# Truck Dede - developer tasks.
# Requires: docker compose, python 3.11, pytest and ruff on PATH.
# CI equivalents live in .github/workflows/ci.yml.

PHONY: help up down build logs test lint seed ingest smoke ps

## Show available targets
help:
	
@echo "Truck Dede - available targets:"
	
@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-10s %s\n", $$1, $$2}'

## Build and start the full stack (detached)
up:
	
docker compose up --build -d

## Stop the stack (containers + network; named volumes are kept)
down:
	
docker compose down

## Rebuild all images without starting
build:
	
docker compose build

## Tail logs for all services
logs:
	
docker compose logs -f --tail=100

## Run the test suite (torch/faiss/haystack/rasa tests auto-skip when deps absent)
test:
	
pytest shared/tests image-service/tests mcp-server/tests llm-service/tests rag/tests scheduler/tests rasa/tests tests studio/tests -q

## Lint with ruff
lint:
	
ruff check shared image-service mcp-server llm-service rag scheduler rasa/actions rasa/whatsapp_gateway tests load scripts

## Re-apply db/init.sql into the running postgres container
seed:
	
docker compose exec -T postgres psql -U truckdedo -d truckdedo -f /docker-entrypoint-initdb.d/init.sql

## Ingest RAG documents into the FAISS index (via rag-service)
ingest:
	
docker compose exec rag-service python -m rag.ingest

## Run the end-to-end smoke test
smoke:
	
python scripts/smoke_test.py

## Show container status
ps:
	
docker compose ps
