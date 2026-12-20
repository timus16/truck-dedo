# llm-service

LLM abstraction layer for Truck Dede (port **8000**). Every other service
(`rag-service`, the Rasa action server, `mcp-server`) calls exactly one
endpoint: `POST /generate`. The service hides *where* the model runs behind a
simple backend switch so the whole stack stays functional on free-tier hosts
with no GPU and no API keys.

## Backends

| Backend | When | Behaviour |
|---|---|---|
| `stub` (default) | No GPU, no keys — Render/Fly free tiers, local dev | Deterministic, pure-Python templated replies. Inspects the prompt for keywords (truck, vehicle, price, loan, sell, buy, group, location) and returns a helpful canned answer. Every reply starts with `[stub] ` so callers can detect stub mode. No randomness: identical input always yields identical output. |
| `vllm` | GPU host (compose `gpu` profile) or any OpenAI-compatible endpoint | Async `httpx` POST to `{VLLM_BASE_URL}/chat/completions` (60s timeout), model from `VLLM_MODEL`. |
| `stub(fallback)` | Reported by `/generate` when the vLLM backend errored | Any vLLM failure (connection, timeout, non-2xx, malformed response) is logged as a warning and the stub answers instead, so chat never breaks. The response `backend` field tells you which happened. |

`LLM_BACKEND` accepts `stub` or `vllm`; anything unknown logs a warning and
resolves to `stub`.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `LLM_BACKEND` | `stub` | `stub` or `vllm`. |
| `VLLM_BASE_URL` | `http://vllm:8000/v1` | Base URL of any OpenAI-compatible server (must include the `/v1` prefix if the server expects it). |
| `VLLM_MODEL` | `nvidia/Nemotron-4-3B-Instruct` | Model id sent in the chat-completions request. |
| `LOG_LEVEL` | `INFO` | Standard logging level. |

### Pointing at other OpenAI-compatible endpoints

The `vllm` backend is provider-agnostic — it only speaks the OpenAI
`/chat/completions` protocol:

* **Self-hosted vLLM** (compose `gpu` profile): `VLLM_BASE_URL=http://vllm:8000/v1`
* **Hugging Face TGI**: `VLLM_BASE_URL=http://tgi:8080` (TGI also serves `/chat/completions`; set `VLLM_MODEL` to the served model tag)
* **External providers** (OpenAI, Together, Groq, OpenRouter, ...): set
  `VLLM_BASE_URL=https://api.openai.com/v1`, `VLLM_MODEL=gpt-4o-mini`, and add
  an API key header if your provider requires one (extend `VllmBackend` or put
  an authenticated proxy in front).

## Throughput / batching notes

* **vLLM continuous batching**: vLLM batches requests dynamically
  (`max_num_seqs` defaults to 256), so concurrent `/generate` calls are
  multiplexed on the GPU with near-linear throughput until saturation.
* **Why stub is the free-tier default**: Render/Fly free tiers have no GPU;
  a 3B model needs ~6-8 GB VRAM (4-bit). The stub keeps every downstream
  feature (RAG answers, Rasa action replies, group broadcasts) functional at
  zero cost until a GPU host exists.
* **Latency budget**: at ~10k LLM replies/month the average load is
  ~0.004 req/s — trivial for any backend. Even short bursts (e.g. a group
  blast) stay well within headroom; a single vLLM instance handles dozens of
  concurrent 3B requests per second.

## API

### `POST /generate`

Request:

```json
{"prompt": "price of a used tipper", "system": null, "max_tokens": 256, "temperature": 0.7}
```

Response (`backend` is `"stub"`, `"vllm"`, or `"stub(fallback)"`):

```json
{"text": "[stub] Truck Dede is running in deterministic stub mode ...", "backend": "stub"}
```

### `GET /health`

```json
{"status": "ok", "service": "llm-service", "backend": "stub"}
```

### `GET /metrics`

Prometheus exposition format (wired via `truckde_shared.observability`).

## curl examples

```bash
# Stub generation
curl -s http://localhost:8000/generate \
  -H 'Content-Type: application/json' \
  -d '{"prompt": "I want to sell my truck", "max_tokens": 128}'

# Health
curl -s http://localhost:8000/health

# Metrics
curl -s http://localhost:8000/metrics
```

## Run

```bash
# From the repo root (compose uses the repo root as build context)
docker compose up --build -d                 # stub backend, no GPU needed
docker compose --profile gpu up --build -d   # + vLLM on GPU (needs nvidia-container-toolkit)

# Locally without Docker
pip install -e ./shared
pip install -r llm-service/requirements.txt
cd llm-service
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

## Test

```bash
python -m compileall llm-service
pytest llm-service/tests -q
```