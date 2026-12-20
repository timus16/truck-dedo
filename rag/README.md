# rag-service

Retrieval-augmented generation over the Truck Dede vehicle catalog.

## Architecture

```
Postgres (vehicles + photos)
        |
        |  python -m rag.ingest  (or POST /ingest)
        v
  documents per vehicle  ->  embeddings (sentence-transformers,
  "Make Model Year | $price | ... | Photos: ..."     HashEncoder fallback)
        |
        v
  FAISS IndexFlatIP (cosine via inner product of L2-normalized vectors)
  persisted at $FAISS_INDEX_PATH/index.faiss + metadata.json
        |
        v
  POST /search  -> top-k results
  POST /ask     -> retrieve -> prompt -> llm-service /generate -> answer
                   (extractive fallback when llm-service is down)
```

The FAISS index lives in the `faiss-data` Docker volume at `/app/data/faiss`
(`FAISS_INDEX_PATH=data/faiss` relative to `/app`).

## Endpoints

| Method | Path      | Body                                   | Returns |
|--------|-----------|----------------------------------------|---------|
| GET    | /health   | -                                      | `{"status","service","index_ready"}` |
| GET    | /metrics  | -                                      | Prometheus metrics |
| POST   | /search   | `{"query": str, "top_k": int=5}`       | `{"results": [{"text","score","vehicle_id","extra"}]}` |
| POST   | /ask      | `{"question": str, "top_k": int=4}`    | `{"answer": str, "sources": [...]}` |
| POST   | /ingest   | header `X-Ingest-Token` (if set)       | `{"documents": n, "index_path": str}` |

`/search` and `/ask` return **503** `{"detail": "index not built - run ingest"}`
until an index exists.

## Environment variables

- `DATABASE_URL` - Postgres DSN (default `postgresql+psycopg://truckdedo:truckdedo@postgres:5432/truckdedo`)
- `EMBEDDING_MODEL` - default `sentence-transformers/all-MiniLM-L6-v2`
- `FAISS_INDEX_PATH` - default `data/faiss` (relative to `/app` in Docker)
- `RAG_BACKEND` - `faiss` (default) or `haystack`
- `LLM_SERVICE_URL` - default `http://llm-service:8000`
- `INGEST_TOKEN` - when set, `POST /ingest` requires header `X-Ingest-Token`
- `LOG_LEVEL` - default `INFO`

## Curl examples

```bash
# search
curl -s http://localhost:8004/search -H "Content-Type: application/json" \
  -d '{"query": "Volvo FH16 under 150k", "top_k": 3}'

# ask (grounded answer via llm-service)
curl -s http://localhost:8004/ask -H "Content-Type: application/json" \
  -d '{"question": "How much is the Mercedes Actros and where is it?", "top_k": 4}'

# re-ingest (token required only when INGEST_TOKEN is set)
curl -s -X POST http://localhost:8004/ingest -H "X-Ingest-Token: $INGEST_TOKEN"
```

## Re-ingesting

The index is a snapshot; rebuild it after catalog changes:

```bash
make ingest                 # runs `python -m rag.ingest` inside the container
# or
curl -X POST http://localhost:8004/ingest -H "X-Ingest-Token: $INGEST_TOKEN"
```

CLI options: `python -m rag.ingest [--limit N] [--index-path P]`.
Non-zero exit code on DB failure.

## Haystack backend

Set `RAG_BACKEND=haystack` to route `/ask` through a Haystack 2.x pipeline
(`FaissRetriever` + `LLMCaller` components in `rag/haystack_pipeline.py`).
Haystack is imported lazily; if it is not installed the endpoint answers
`RuntimeError: pip install haystack-ai` (500). The default `faiss` backend has
no such dependency at request time beyond faiss-cpu itself.

## Run / test

```bash
# local (heavy deps optional - HashEncoder fallback is used)
uvicorn rag.app:app --host 0.0.0.0 --port 8004

# docker
docker compose up --build -d rag-service

# tests (faiss / sentence-transformers / haystack tests skip when absent)
python -m compileall rag
pytest rag/tests -q
```