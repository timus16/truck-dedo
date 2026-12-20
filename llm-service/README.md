# llm-service

LLM abstraction layer for Truck Dede (port **8000**). Every other service
(`rag-service`, the Rasa action server, `mcp-server`) calls exactly one
endpoint: `POST /generate`. The service hides *where* the model runs behind a
simple backend switch so the whole stack stays functional on free-tier hosts
with no GPU and no API keys.

## Backends

| Backend | When | Behaviour |
|---|---|---|
| `remote` / `auto` (default when key set) | Hosted OpenAI-compatible endpoint (default NVIDIA NIM, free tier) or any `/v1/chat/completions` server | Async `httpx` POST to `{LLM_BASE_URL}/chat/completions` (60s timeout) with `Authorization: Bearer <LLM_API_KEY>`, model `LLM_MODEL`. Retries once on 429/5xx/connect errors with ~1s backoff, then falls back to stub (`stub(fallback)`). With `LLM_BACKEND=auto` and no key, resolves to stub. |
| `stub` (default fallback) | No key / auto without key / explicit stub — free tiers, local dev | Deterministic, pure-Python templated replies. Inspects the prompt for keywords (truck, vehicle, price, loan, sell, buy, group, location) and returns a helpful canned answer. Every reply starts with `[stub] ` so callers can detect stub mode. No randomness: identical input always yields identical output. |
| `vllm` | GPU host (compose `gpu` profile) or any OpenAI-compatible endpoint | Async `httpx` POST to `{VLLM_BASE_URL}/chat/completions` (60s timeout), model from `VLLM_MODEL`. |
| `stub(fallback)` | Reported by `/generate` when the vLLM backend errored | Any vLLM failure (connection, timeout, non-2xx, malformed response) is logged as a warning and the stub answers instead, so chat never breaks. The response `backend` field tells you which happened. |

`LLM_BACKEND` accepts `auto` (default; remote NIM when `LLM_API_KEY` is set, else stub), `remote` (requires the key), `vllm` (local GPU), or `stub`. Any unknown value logs a warning and resolves to `stub`. `resolve_llm_backend_name(settings)` reports the effective name (`remote`/`vllm`/`stub`) for `/health`.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `LLM_BACKEND` | `auto` | `auto` (remote NIM when `LLM_API_KEY` set, else stub) / `remote` / `vllm` / `stub`. |
| `LLM_BASE_URL` | `https://integrate.api.nvidia.com/v1` | Base URL of the OpenAI-compatible chat-completions endpoint (NIM default; any `/v1`). |
| `LLM_API_KEY` | (empty) | Bearer token for the LLM endpoint. Blank => stub (auto/remote). Secret. |
| `LLM_MODEL` | `nvidia/nemotron-4-3b-instruct` | Model id sent in the chat-completions request (verify in the NIM catalog). |
| `VLLM_BASE_URL` | `http://vllm:8000/v1` | Base URL of any OpenAI-compatible server (used when `LLM_BACKEND=vllm`; include the `/v1` prefix). |
| `VLLM_MODEL` | `nvidia/Nemotron-4-3B-Instruct` | Model id when `LLM_BACKEND=vllm`. |
| `LOG_LEVEL` | `INFO` | Standard logging level. |

### Pointing at other OpenAI-compatible endpoints

Both the `vllm` backend and the `remote`/`auto` (NIM) backend share one
OpenAI-compatible client that only speaks the `/chat/completions` protocol:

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
* **Why auto/stub is the free-tier default**: Render/Fly free tiers have no GPU,
  and a 3B model needs ~6-8 GB VRAM (4-bit) for local vLLM. The lightweight default
  instead uses NVIDIA NIM (hosted, free tier) when `LLM_API_KEY` is set; the stub
  keeps every downstream feature functional at zero cost with no key. NIM adds
  ~200-800 ms+ per generation and has rate limits on the free tier - the backend
  retries once on 429/5xx then falls back to stub (`stub(fallback)`); watch for that
  string in `/health`/responses as your availability signal. Local vLLM remains
  opt-in on a GPU host.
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

Response (`backend` is `"remote"`, `"vllm"`, `"stub"`, or `"stub(fallback)"` when the remote/vLLM call failed after one retry):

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