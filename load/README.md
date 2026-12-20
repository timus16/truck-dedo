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

1. **HashEncoder (recommended):** don't install torch/sentence-transformers in
   the deployed image (or let the import fail) - `rag.embeddings.get_encoder()`
   falls back to `HashEncoder` (384-dim hashed n-grams, deterministic, zero
   deps). Retrieval quality is keyword-ish but the whole RAG path keeps working.
2. **Accept cold starts / swapping** with sentence-transformers on a bigger
   instance - not viable at 512 MB.

> **Encoder consistency:** a FAISS index built with sentence-transformers
> vectors is *semantically incompatible* with HashEncoder queries (both are
> 384-dim, so nothing errors - retrieval just returns garbage). If you switch
> encoders, rebuild the index: `docker compose exec rag-service python -m
> rag.ingest` (or `make ingest`).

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
- **Free tier:** keep `LLM_BACKEND=stub`. The stub is deterministic, instant
  (<1 ms), and rag `/ask` falls back to its extractive answer if llm-service
  is unreachable - the marketplace keeps working without any LLM.
- **Real generations:** point `VLLM_BASE_URL` at a hosted OpenAI-compatible
  endpoint (vLLM Cloud, Together, TGI, OpenAI). `VllmBackend` falls back to
  the stub on any error and reports `backend: "stub(fallback)"` - watch for
  that string in `/health`/responses as your availability signal.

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
| llm-service stub `/generate` | **< 50 ms** | Deterministic Python; if you see more, something else is wrong (event loop block, cold start) |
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
