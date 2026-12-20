# rag-service

Retrieval-augmented generation over the Truck Dede vehicle catalog.

## Architecture

```
Postgres (vehicles + photos)
        |
        |  python -m rag.ingest  (or POST /ingest)
        v
  documents per vehicle  ->  encoder: remote /v1/embeddings (default when
  "Make Model Year | $price | ... | Photos: ..."     EMBEDDINGS_API_KEY set), local
                        sentence-transformers (opt-in), or keyword (no encoder)
        |
        +-- vector mode --> FAISS IndexFlatIP (cosine, inner product of L2-normalized vectors)
        |                   persisted at $FAISS_INDEX_PATH/index.faiss + metadata.json
        |
        +-- keyword mode -> lexical token-overlap over the catalog text (no index, no encoder)
        |
        v
  POST /search  -> top-k results (vector or keyword)
  POST /ask     -> retrieve -> prompt -> llm-service /generate (NIM remote by default) -> answer
                   (extractive fallback when llm-service is down; keyword works with no index)
```

The FAISS index lives in the `faiss-data` Docker volume at `/app/data/faiss`
(`FAISS_INDEX_PATH=data/faiss` relative to `/app`).

## Endpoints

| Method | Path      | Body                                   | Returns |
|--------|-----------|----------------------------------------|---------|
| GET    | /health   | -                                      | `{"status","service","index_ready","embedding_mode"}` (always 200) |
| GET    | /metrics  | -                                      | Prometheus metrics |
| POST   | /search   | `{"query": str, "top_k": int=5}`       | `{"results": [{"text","score","vehicle_id","extra"}]}` |
| POST   | /ask      | `{"question": str, "top_k": int=4}`    | `{"answer": str, "sources": [...]}` |
| POST   | /ingest   | header `X-Ingest-Token` (if set)       | `{"documents": n, "index_path": str|null, "mode": "faiss"|"keyword"}` (keyword counts without building an index) |

`/search` and `/ask` return **503** `{"detail": "index not built - run ingest"}`
only in **vector mode** when no index exists. In **keyword mode** they work without
an index (lexical retrieval). `/health` always returns 200 with `index_ready` and
`embedding_mode` (`remote`/`local`/`keyword`).

## Environment variables

- `DATABASE_URL` - Postgres DSN (default `postgresql+psycopg://truckdedo:truckdedo@postgres:5432/truckdedo`)
- `EMBEDDING_BACKEND` - `auto` (default: remote `/v1/embeddings` when `EMBEDDINGS_API_KEY` set, else keyword) / `remote` / `local` / `keyword`
- `EMBEDDINGS_URL` - embeddings endpoint (default `https://api.openai.com/v1`, any OpenAI-compatible `/v1`)
- `EMBEDDINGS_API_KEY` - embeddings key (blank = keyword mode)
- `EMBEDDING_MODEL` - remote default `text-embedding-3-small`; for `EMBEDDING_BACKEND=local` set a sentence-transformers id (e.g. `sentence-transformers/all-MiniLM-L6-v2`)
- `FAISS_INDEX_PATH` - default `data/faiss` (relative to `/app` in Docker)
- `RAG_BACKEND` - `faiss` (default) or `haystack`
- `LLM_SERVICE_URL` - default `http://llm-service:8000`
- `INGEST_TOKEN` - when set, `POST /ingest` requires header `X-Ingest-Token`
- `LOG_LEVEL` - default `INFO`

## Embedding modes (lightweight setup)

Default (no keys): `EMBEDDING_BACKEND=auto` with no `EMBEDDINGS_API_KEY` = **keyword**
mode - lexical retrieval, no FAISS index, no torch; `/search`, `/ask` and `/ingest`
(count-only) all work and `/health` reports `embedding_mode: keyword`.

With remote embeddings: set `EMBEDDINGS_API_KEY` (any OpenAI-compatible `/v1/embeddings`
provider, e.g. OpenAI `text-embedding-3-small` via `EMBEDDINGS_URL=https://api.openai.com/v1`),
keep `EMBEDDING_BACKEND=auto` (or `remote`), and run `make ingest` once to build the FAISS
index with remote embeddings. The light image (no torch) is enough.

With local sentence-transformers (opt-in, ~1 GB RAM, needs a paid instance on free tiers):
build the image with `--build-arg INSTALL_LOCAL_EMBEDDINGS=1` (or `pip install -r rag/requirements-local.txt`)
and set `EMBEDDING_BACKEND=local` + `EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2`.
Build the index with the same encoder the serving process uses (re-ingest after switching).
Note: `EMBEDDING_MODEL` doubles as the remote model id by default (`text-embedding-3-small`);
when using `EMBEDDING_BACKEND=local`, set it to a sentence-transformers model id instead.

The default rag image is light (faiss-cpu, haystack-ai, fastapi, httpx, sqlalchemy, psycopg,
prometheus-client - no torch/sentence-transformers) and fits the 512 MB free tier with remote
embeddings or keyword mode. The local-encoder variant needs ~1 GB.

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

In keyword mode no index is built - `/ingest` counts documents and returns
`index_path: null, mode: "keyword"`; switch to remote/local embeddings (and re-ingest)
for semantic retrieval. The index is a snapshot; rebuild it after catalog changes:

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
no such dependency at request time beyond faiss-cpu itself. The haystack backend
requires a vector encoder (remote or local); keyword mode is not supported by
haystack (`/ask` uses the normal keyword pipeline there).

## Run / test

```bash
# local (heavy deps optional - HashEncoder fallback is used)
uvicorn rag.app:app --host 0.0.0.0 --port 8004

# docker
docker compose up --build -d rag-service

# tests (keyword path needs no faiss/torch; faiss / sentence-transformers /
# haystack tests skip when absent)
python -m compileall rag
pytest rag/tests -q
```