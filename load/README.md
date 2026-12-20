# Truck Dede - Load Testing & Capacity Model

Two tools live here:

| Tool | Purpose |
|---|---|
| `locustfile.py` | Multi-endpoint load script for the **live stack** (gateway, image-service, rag-service, llm-service) |
| `bench_llm.py` | Standalone asyncio+httpx benchmark for **llm-service `/generate` only** (RPS + p50/p95/p99) |

Neither is part of CI - they target a running stack (`docker compose up` or the
Render/Fly deployments). The in-process contract and flow tests live in `tests/`.

---

## 1. Capacity model

**Demand:** 10,000 WhatsApp replies / month.

- Average rate: `10,000 / (30 * 24 * 3600 s)` ≈ **0.0038 rps**.
- Daily volume: ~**120/day** in active hours (the monthly average badly
  understates daytime load - traffic concentrates in evening/working windows,
  so size for the daily figure, not the average).
- **Design headroom: 10 rps burst** (~2,600x the monthly average). At 10 rps
  the gateway alone would handle ~864k messages/day - far beyond demand. The
  burst target exists for viral moments, Meta webhook retries, and the
  scheduler's follow-up fan-out, not for steady state.

Implication: at this scale **cold starts and single-instance latency matter
far more than throughput**. Any 512 MB instance that stays warm can serve the
entire demand; the real risks are OOM (rasa, sentence-transformers) and
free-tier sleep/cold-start behavior.

## 2. Per-service headroom on Render free tier (512 MB RAM)

| Service | Typical RSS | 512 MB free tier? | Notes |
|---|---|---|---|
| whatsapp-gateway | ~80-150 MB | OK | FastAPI + httpx + SQLAlchemy; dry-run mode adds nothing |
| image-service | ~80-150 MB | OK | Pure SQL + Pydantic, no ML |
| mcp-server | ~100-180 MB | OK | FastAPI + `mcp` package; REST mirror is trivial |
| llm-service (stub) | ~60-100 MB | OK | `LLM_BACKEND=stub` is deterministic Python, no model |
| llm-service (vllm) | GPU-bound | NO | Needs an NVIDIA GPU; use stub or an external OpenAI-compatible endpoint instead |
| rag-service (HashEncoder) | ~150-250 MB | OK *if* torch is absent | `get_encoder()` falls back to the 384-dim `HashEncoder` automatically |
| rag-service (sentence-transformers) | ~1-1.5 GB+ | NO | CPU torch + MiniLM-L6-v2 in memory; OOM-killed on 512 MB |
| rasa (server + actions) | ~1-2 GB | NO | Rasa shell + DIET model + action server; the hard floor of the stack |

**rag-service on free tier - pick one:**

1. **Remote embeddings (default with a key) or keyword (no key) - recommended:**
   the light image installs no torch/sentence-transformers; `EMBEDDING_BACKEND=auto`
   uses remote `/v1/embeddings` when `EMBEDDINGS_API_KEY` is set, else keyword
   (lexical) retrieval. Both fit 512 MB and keep the full RAG path working
   (`/search`, `/ask`, `/ingest` count-only in keyword mode).
2. **Local sentence-transformers (opt-in, ~1 GB):** build with
   `--build-arg INSTALL_LOCAL_EMBEDDINGS=1` and run on a paid instance; build the
   index with the same encoder the serving process uses. Not viable at 512 MB.

> **Encoder consistency:** a FAISS index built with one encoder is incompatible
> with queries from a different encoder - retrieval returns garbage if the
> dimensions match (e.g. HashEncoder 384 vs MiniLM 384) or raises a dimension
> mismatch if they differ (e.g. remote `text-embedding-3-small` 1536 vs a 384-dim
> local encoder). Always rebuild the index with the same encoder the serving
> process uses: `docker compose exec rag-service python -m rag.ingest` (or
> `make ingest`), or `POST /ingest` with the right `EMBEDDING_BACKEND`/key.

**rasa** is the scaling bottleneck: at 1-2 GB it needs a paid Render instance
(standard 512 MB is not enough; 1-2 GB instance recommended). Until then the
gateway degrades gracefully - a failed Rasa forward is logged and the webhook
still returns 200 to Meta (no retry storm), and custom actions answer with
`SERVICE_ERROR_TEXT`/canned fallbacks when image-service/rag/mcp are unreachable.

## 3. LLM batching guidance

- **vLLM continuous batching** (default `max_num_seqs=256`): at the 10 rps
  burst with ~1-2 s generations, in-flight requests ≈ 10-20 - two orders of
  magnitude below the batch ceiling. Continuous batching absorbs the burst
  without config changes; you only tune `max_num_seqs`/`max_num_batched_tokens`
  if you exceed ~100 concurrent generations.
- **Batch prompts where possible:** the current flow is one generation per
  user question (rag `/ask`), which is already the natural unit. The scheduler
  sends follow-ups sequentially (volume is tiny); batching them into one
  vLLM call would only matter above ~1k follow-ups/hour.
- **Free tier / no key:** `LLM_BACKEND=auto` with no `LLM_API_KEY` uses the stub
  (deterministic, instant <1 ms); rag `/ask` falls back to its extractive answer if
  llm-service is unreachable - the marketplace keeps working without any LLM. With a
  NIM key, `auto` uses NIM (remote) instead.
- **Real generations (remote NIM default or any OpenAI-compatible endpoint):** the
  default `LLM_BACKEND=auto` calls NVIDIA NIM at `LLM_BASE_URL` with `LLM_MODEL` and
  `Bearer LLM_API_KEY` (same client as `VllmBackend`). On 429/5xx/connect errors it
  retries once with ~1s backoff, then falls back to the stub and reports
  `backend: "stub(fallback)"` - watch for that string in `/health`/responses as your
  availability signal. Point `LLM_BASE_URL`/`LLM_MODEL` at another provider (vLLM
  Cloud, Together, TGI, OpenAI) if desired; local vLLM is `LLM_BACKEND=vllm`.
- **Remote-provider latency & rate limits:** hosted free tiers add ~200-800 ms+
  per generation and throttle (429). Under load, expect p95 to jump when the
  provider throttles; llm-service retries once then falls back to stub, so load
  tests stay green (no 5xx) but `backend` may show `stub(fallback)`. Keep
  concurrency modest for free tiers (start at 4-8), and prefer batching per user
  question as the flow already does. `bench_llm.py` targets llm-service `/generate`
  (it does not call the provider directly), so it measures the full stack including
  any fallback.

### bench_llm.py usage

```bash
# 200 requests, 8 concurrent workers against a local stack
python load/bench_llm.py

# time-bounded: hammer for 60s at concurrency 16
python load/bench_llm.py --duration 60 --concurrency 16

# custom prompt / endpoint (e.g. a Render deployment)
python load/bench_llm.py --url https://llm-service.onrender.com/generate \
    --prompt "how much is a used Actros?" --requests 100
```

Output: total/ok/failed, elapsed, **RPS**, and **p50/p95/p99/max** latency.

Expected numbers (laptop, local compose):

| Backend | concurrency 8, 200 req | p95 |
|---|---|---|
| stub | ~800-2000 RPS (bounded by httpx/uvicorn, not the "LLM") | < 50 ms |
| vLLM (3B, 4-bit, decent GPU) | 5-30 RPS depending on GPU | first token < 2 s; full 128-token completion ~2-10 s |

## 4. Locust usage

```bash
pip install locust

# headless run against the local stack (adjust --host per service, see below)
locust -f load/locustfile.py --headless -u 10 -r 2 -t 60s --host http://localhost

# web UI instead of headless
locust -f load/locustfile.py --host http://localhost
```

User classes and weights (mirroring the traffic mix):

| Class | Weight | Endpoint | Source of traffic |
|---|---|---|---|
| `WhatsappReplyUser` | 40 | `POST /webhooks/whatsapp` | Meta webhook -> gateway -> Rasa |
| `PhotoRequestUser` | 30 | `POST /select_image` | rasa `action_vehicle_search` |
| `RagAskUser` | 20 | `POST /ask` | rasa `action_answer_question` |
| `LlmGenerateUser` | 10 | `POST /generate` | rag pipeline + direct callers |

All classes wait **100-1000 ms** between tasks (`wait_time = between(0.1, 1.0)`),
so ~10 users produce roughly 10-100 rps combined; raise `-u` to probe the
10 rps burst design headroom. Each class logs on stop (`on_stop`).

**Ports note:** local compose exposes each service on its own port (gateway
8003, image 8001, mcp 8002, llm 8000, rag 8004), while the locustfile uses a
single `--host`. Two practical modes:

1. **Per-service run** (simplest locally): point `--host` at one service, e.g.
   `--host http://localhost:8001`. Requests from the other classes fail
   (404/connection error) - locust's stats table is per-endpoint, so read the
   row for the endpoint you care about and ignore the rest. For llm-service,
   prefer `bench_llm.py` (cleaner percentiles).
2. **Single entrypoint** (production-like): put the services behind one
   reverse proxy with path routing (`/webhooks/*` -> gateway, `/select_image`
   -> image, `/ask`+`/search` -> rag, `/generate` -> llm) and run against that
   host. This is also how the Render deployment should be probed.

Sanity-check the stack before load runs: `python scripts/smoke_test.py`
(pings every `/health`), `make seed` (catalog data), `make ingest` (RAG index).

## 5. Interpretation guide (p95 targets)

| Endpoint / component | p95 target | Notes |
|---|---|---|
| gateway `/webhooks/whatsapp` | **< 2 s** with mocked Rasa | Rasa round-trip dominates in prod; the gateway's own overhead (persist + KPI + forward) is < 100 ms. Must always return 200 to Meta - internal failures are logged, not surfaced (Meta retries on non-2xx) |
| image-service `/select_image` | **< 200 ms** | Plain SQL, no ML; slow = DB connection pool or missing index |
| mcp-server `/tools/*` | **< 200 ms** | Same story: SQL-bound |
| rag `/search` (HashEncoder) | **< 300 ms** | Embedding + FAISS flat search; with sentence-transformers add model inference (~50-200 ms CPU) |
| rag `/ask` (stub LLM in loop) | **< 2 s** | Retrieval + stub generation; extractive fallback when llm-service is down |
| llm-service stub `/generate` (auto fallback) | **< 50 ms** | Deterministic Python; used when no key or after one retry/fallback. If you see more, something else is wrong (event loop block, cold start) |
| llm-service remote NIM `/generate` | **200-800 ms+** (free tier) + rate-limit stalls | Hosted inference; p95 spikes on 429/backoff, then stub fallback. Cold start after Render idle adds 30-60 s |
| vLLM-backed `/generate` | first token **< 2 s** | Full completion scales with `max_tokens`; 128 tokens on a 3B 4-bit model ≈ 2-10 s on consumer GPUs |
| Error rate | **< 1%** at design load | Gateway 5xx should be ~0 (it swallows internal errors by design); check service logs for `Failed ...` entries instead |

Reading the numbers:

- **Latency vs RPS:** at 0.0038 rps average you will never saturate anything;
  load tests exist to validate the 10 rps burst path and to catch regressions
  (N+1 queries, missing indexes, event-loop blocking) - not to find capacity.
- **Cold starts:** on Render free tier, the first request after idle can add
  30-60 s. Bench with a warm-up request first, then interpret steady-state
  numbers; treat cold-start latency as a UX problem (free tier sleeps), not a
  throughput problem.
- **p99 spikes** under locust usually mean DB pool exhaustion or the single
  sqlite/postgres connection being contended - check `http_request_latency_seconds`
  per endpoint in each service's `/metrics` (Prometheus scrapes these; see
  `monitoring/`).
