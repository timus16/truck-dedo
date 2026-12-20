# Truck Dede

WhatsApp truck/vehicle marketplace chatbot platform. **Truck Dede** lets buyers browse and
ask about trucks, sellers submit listing requests, drivers join a transport group, and
operators track KPIs - all through WhatsApp. A FastAPI gateway receives Meta Cloud API
webhooks and forwards messages to a Rasa conversational stack whose custom actions call
microservices for photo selection (image-service), marketplace tools (mcp-server),
retrieval-augmented Q&A (rag-service + FAISS, with remote embeddings by default) and text
generation (llm-service: NVIDIA NIM remote by default when LLM_API_KEY is set, else a
deterministic stub; local vLLM is opt-in). PostgreSQL is
the datastore *and* the Celery broker; Metabase + Grafana/Prometheus provide BI and
metrics. The whole stack runs locally with one `docker compose up`.

---

## Architecture

```
                        WhatsApp User
                              |
                              v
                   Meta WhatsApp Cloud API
                              |  webhook (GET verify / POST events)
                              v
                 +--------------------+
                 |  whatsapp-gateway  | :8003
                 |  (FastAPI, signature|
                 |  check, dry-run OK) |
                 +--------------------+
                              |  POST /webhooks/rest/webhook
                              v
                 +--------------------+        +---------------------------+
                 |       rasa         | :5005  |  rasa actions (:5055, same|
                 |  NLU + dialogs +   +------->+  image, as rasa/Dockerfile)|
                 +--------------------+        +---------------------------+
                              |                       |
        +----------+----------+-----------+            |
        v          v              v        v           v
  +-----------+ +-----------+ +---------+ +-----------+ +-------------+
  |  image    | |    mcp    | |   rag   | |    llm    | |  postgres   |
  |  service  | |  server   | | service | |  service  | |   :5432     |
  |  :8001    | |   :8002   | |  :8004  | |   :8000   | | data + broker|
  +-----------+ +-----------+ +---------+ +-----------+ +-------------+
        \             |             \           /             ^
         \            v              \         /              |
          +---------------------------+-------+               |
          |  scheduler-worker / beat (Celery: |---------------+
          |  follow-ups every 15 min, KPI     |
          |  rollups)                         |
          +------------------+----------------+
                             v
              +--------------+---------------+
              | prometheus :9090 -> grafana  |
              |            metabase :3000    |
              +------------------------------+
```

Data flows: gateway persists conversations/message events and sends the message to Rasa;
Rasa actions call image-service (`/select_image`), mcp-server (`/tools/*`), rag-service
(`/ask`) and llm-service (`/generate`); Celery workers send scheduled WhatsApp follow-ups
straight through the shared `WhatsAppClient`; every service exposes `/health` + `/metrics`.

---

## Services

| Service | Port | Purpose | Dockerfile |
|---|---|---|---|
| whatsapp-gateway | 8003 | Meta webhook verify/receive, signature check, forwards to Rasa, sends replies (dry-run without `WHATSAPP_TOKEN`) | `rasa/Dockerfile.whatsapp-gateway` |
| rasa | 5005 | Rasa OSS 3.x NLU + dialogue policies; custom action server runs in the same image | `rasa/Dockerfile` |
| image-service | 8001 | `POST /select_image` - pick vehicle photos/captions/prices; `GET /vehicles` | `image-service/Dockerfile` |
| mcp-server | 8002 | MCP tools + plain-REST mirror `POST /tools/{name}` (vehicle info/photos, seller requests, transport group, location) | `mcp-server/Dockerfile` |
| llm-service | 8000 | `POST /generate` - `LLM_BACKEND=auto` (NVIDIA NIM remote when `LLM_API_KEY` set, else stub) / `remote` / `vllm` / `stub` | `llm-service/Dockerfile` |
| rag-service | 8004 | Retrieval: `/search`, `/ask`, token-guarded `/ingest`; remote embeddings, keyword, or local (`EMBEDDING_BACKEND`) | `rag/Dockerfile` |
| scheduler-worker / scheduler-beat | - | Celery: `scan_follow_ups` (15 min beat), `daily_kpi_rollup` | `scheduler/Dockerfile` |
| postgres | 5432 | Marketplace data + Celery broker; seeded by `db/init.sql` on first boot | `postgres:16-alpine` |
| metabase | 3000 | KPI dashboards over Postgres (see `metabase/README.md`) | `metabase/metabase` |
| prometheus | 9090 | Scrapes `/metrics` of the five FastAPI services (`monitoring/prometheus.yml`) | `prom/prometheus` |
| grafana | 3001 | Pre-provisioned `truckdede-kpis` dashboard | `grafana/grafana` |
| vllm (gpu profile) | 8080->8000 | Optional GPU-hosted OpenAI-compatible LLM server | `llm-service/Dockerfile.vllm` |
| studio | 8005 | Operator dashboard: listings uploads, AI sales pitches, WhatsApp/social publishing, SSE live feed, AI reply drafting | `studio/Dockerfile` |

---

## Quickstart

Prerequisites: **Docker Desktop** (WSL2 backend), ~8 GB free RAM. Optional: Python 3.11+
for host-side tests/scripts.

```bash
cp .env.example .env        # then edit secrets (see env table below)
docker compose up --build   # db auto-seeds from db/init.sql on first boot
```

Wait for health, then build the RAG index (one-off, needed before `/ask` works):

```bash
make ingest                 # docker compose exec rag-service python -m rag.ingest
```

### Ports

| What | URL |
|---|---|
| whatsapp-gateway | http://localhost:8003 |
| rasa | http://localhost:5005 |
| image-service | http://localhost:8001 |
| mcp-server | http://localhost:8002 |
| llm-service | http://localhost:8000 |
| rag-service | http://localhost:8004 |
| studio | http://localhost:8005 |
| postgres | localhost:5432 |
| metabase | http://localhost:3000 |
| prometheus | http://localhost:9090 |
| grafana | http://localhost:3001 (admin/admin - dev only) |

### Curl examples

```bash
# image-service: pick photos for a query
curl -X POST http://localhost:8001/select_image \
  -H "Content-Type: application/json" \
  -d '{"query": "volvo", "count": 2}'

# mcp-server REST mirror: vehicle info (by query or id)
curl -X POST http://localhost:8002/tools/get_vehicle_info \
  -H "Content-Type: application/json" \
  -d '{"query": "scania"}'

# llm-service: generate (stub backend prefixes answers with "[stub] ")
curl -X POST http://localhost:8000/generate \
  -H "Content-Type: application/json" \
  -d '{"prompt": "Write a one-line truck listing ad.", "max_tokens": 60}'

# rag-service: retrieval-augmented answer (requires `make ingest` first)
curl -X POST http://localhost:8004/ask \
  -H "Content-Type: application/json" \
  -d '{"question": "How much does the Volvo FH16 cost?", "top_k": 3}'

# gateway webhook verification (Meta's handshake; expects the challenge echoed back)
curl "http://localhost:8003/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=$WHATSAPP_VERIFY_TOKEN&hub.challenge=test123"
```

## Studio dashboard

The **studio** service (port 8005) is the operator dashboard for the sales floor. From `http://localhost:8005/dashboard` an operator can:

1. **Upload listings** - vehicle images + price/details via `POST /listings` (photos stored via the local or R2 storage backend).
2. **Generate pitches** - per-channel AI sales pitches (WhatsApp, Facebook, Instagram, generic) via `POST /pitches/generate`, calling the existing llm-service (NVIDIA NIM default, stub fallback).
3. **Publish** - real WhatsApp sends via the Cloud API; Facebook/Instagram auto-publish only when `META_ACCESS_TOKEN` + `META_PAGE_ID`/`META_IG_USER_ID` are configured, otherwise copy-only drafts.
4. **Live feed** - an SSE ops feed (`GET /stream`) shows pitches, distributions and publishes as they happen.
5. **WhatsApp conversations** - list conversations, draft an AI reply (`POST /conversations/{phone}/draft`) and send it (`POST /conversations/{phone}/send`).

## CRM (WhatsApp customer relationship management)

The CRM is part of the studio dashboard at `http://localhost:8005/crm` and covers contacts, deals, pipeline, tasks, notes, and broadcasts:

- **Kanban / pipeline** - `GET /crm/pipeline` returns deal stages grouped with deals, sorted by `sort_order` (New Lead -> ... -> Lost).
- **Contacts** - `POST/GET/PUT/DELETE /crm/contacts`, search (`q`), tag filter, lead status, owner. `GET /crm/contacts/{id}/activity` merges messages, tasks, and notes into one feed.
- **Deals** - `POST/GET/PUT /crm/deals` with stage/status/owner filters; `PUT` on a stage change updates `updated_at`.
- **Tasks** - `POST/GET/PUT /crm/tasks` with status/owner/overdue filters; completing a task sets `completed_at`.
- **Notes** - `POST/GET /crm/notes/{contact_id}`, newest first.
- **Broadcast** - `POST /crm/broadcast` sends to all contacts or to contacts matching a `tag`; `GET /crm/broadcast/{id}/recipients` lists per-recipient status. WhatsApp sends are real when `WHATSAPP_TOKEN` is set, dry-run (logged only) without it.

CRM phases summary:
1. Contacts - create, list, search, tag, update, delete.
2. Deals + pipeline - opportunities linked to contacts, stage kanban.
3. Tasks - follow-ups with due dates, completion, overdue filtering.
4. Notes + activity - per-contact notes and a unified activity feed.
5. Broadcast + automation - tag-based broadcasts, due-task reminders (`crm_due_tasks`, every 15 min), stale-deal follow-up tasks (`crm_stale_deals`, daily at 09:00).

CRM env vars (set in `.env` / Render secrets):
- `CRM_DEFAULT_OWNER` (default `sales`) - owner for new CRM records.
- `CRM_STALE_DEAL_DAYS` (default `7`) - days of inactivity before a deal is stale.
- `META_ACCESS_TOKEN` / `META_PAGE_ID` / `META_IG_USER_ID` - optional Meta credentials for studio Facebook/Instagram auto-publish (draft-only without).

Broadcast behavior: with `WHATSAPP_TOKEN` set, sends go through the WhatsApp Cloud API; without it, `WhatsAppClient` runs in dry-run (messages logged, no network, no cost).

Scheduler tasks: `crm_due_tasks` (every 15 min, reminders for open due tasks; `attempts>=3` flips to `overdue`) and `crm_stale_deals` (daily 09:00, creates a follow-up task for open deals untouched beyond `CRM_STALE_DEAL_DAYS`).

CRM runs in the studio container on port 8005 - no extra port.

Rasa conversations can be exercised directly without WhatsApp:

```bash
curl -X POST http://localhost:5005/webhooks/rest/webhook \
  -H "Content-Type: application/json" \
  -d '{"sender": "test-user", "message": "Hi"}'
```

---

## Lightweight mode / hosted LLM (default)

No LLM or encoder runs locally by default. Chat/generation uses **NVIDIA NIM**
(hosted, OpenAI-compatible `/v1`, free tier with monthly credits,
`nvidia/nemotron-4-3b-instruct`); RAG uses **remote embeddings**
(any OpenAI-compatible `/v1/embeddings`, e.g. OpenAI `text-embedding-3-small`).
Local vLLM (GPU container) and local sentence-transformers remain opt-in.

1. Get a NIM API key from https://integration.nvidia.com/ (free tier).
2. Set in `.env` (or Render/Fly secrets):
   - `LLM_API_KEY=<nim-key>`
   - `LLM_MODEL=nvidia/nemotron-4-3b-instruct` (verify the exact id in the NIM catalog; set it if different)
   - `LLM_BACKEND=auto` (default) - uses NIM when `LLM_API_KEY` is set, else stub.
   - `EMBEDDINGS_API_KEY=<key>` + `EMBEDDING_MODEL=text-embedding-3-small`
     (or your provider's embeddings model) for semantic retrieval; omit both for keyword mode.
3. Restart/rebuild the services (`docker compose up -d --build`, or redeploy on Render).
   The rag-service image is light (no torch); local encoders need
   `--build-arg INSTALL_LOCAL_EMBEDDINGS=1` and ~1 GB RAM.

Without any keys the stack still works: stub replies (`[stub] ` prefix) + keyword retrieval.
`/health` on each service reports the effective backend/mode.

Troubleshooting:
- NIM 404 "model not found" -> check the model id in the NIM catalog and set `LLM_MODEL`.
- Embeddings 401/403 -> check `EMBEDDINGS_API_KEY` / `EMBEDDINGS_URL` for that provider.
- RAG returns keyword-ish results -> you are in keyword mode (no `EMBEDDINGS_API_KEY`); set it for semantic retrieval.
- Load: hosted free tiers add ~200-800 ms+ per generation and rate limits; llm-service retries once then falls back to stub (`backend: "stub(fallback)"`).

## Testing

```bash
make test
# equivalent:
pytest shared/tests image-service/tests mcp-server/tests llm-service/tests \
  rag/tests scheduler/tests rasa/tests tests studio/tests -q
```

152 tests pass (+2 skipped by design: heavy-ML tests self-skip when torch/faiss/haystack/
rasa are absent, keeping CI light). Integration tests in `tests/` wire services together
in-process with SQLite.

## Lint

```bash
make lint   # ruff check over all packages; config in ruff.toml (narrow per-file ignores only)
```

## Load testing

See [load/README.md](load/README.md): `load/locustfile.py` targets the live stack,
`load/bench_llm.py` benchmarks llm-service `/generate` (RPS + p50/p95/p99). Neither runs
in CI.

---

## Deployment

- **Render (primary, free tier):** dashboard -> New -> Blueprint -> pick the repo;
  `render.yaml` declares all web services + managed Postgres. Set the `sync: false`
  secrets in the dashboard, then rewrite the placeholder `*_URL` env values to the real
  deployed URLs. `scripts/deploy_render.sh` fires the deploy hooks from `.env`.
- **Fly.io (alternative):** see [docs/04-deployment.md](docs/04-deployment.md) section 2.5
  and `fly.toml`; `FLY_API_TOKEN` drives the CI deploy job.
- **Free-tier caveats (one-liner):** services spin down after ~15 min idle, free Postgres
  expires after 30 days, no GPUs, Rasa needs ~1-2 GB RAM (exceeds 512 MB free instances) -
  full table in [docs/04-deployment.md](docs/04-deployment.md).
- Post-deploy verification: `bash scripts/verify_e2e.sh` (health + webhook handshake +
  optional `/select_image` probe) and `python scripts/smoke_test.py`.

---

## Documentation

| Doc | Contents |
|---|---|
| [docs/01-functional-requirements.md](docs/01-functional-requirements.md) | Conversational + functional requirements |
| [docs/02-data-model.md](docs/02-data-model.md) | Schema, ERD, seed data (`db/init.sql`) |
| [docs/03-architecture.md](docs/03-architecture.md) | Components, sequence flows, scaling notes |
| [docs/04-deployment.md](docs/04-deployment.md) | Compose/Render/Fly runbooks, env table, CI/CD |
| [docs/05-usage-guide.md](docs/05-usage-guide.md) | Conversation scripts, admin guide, scripts |
| [docs/06-monitoring-kpis.md](docs/06-monitoring-kpis.md) | KPI SQL, Grafana/Metabase dashboard setup |
| [docs/CLIENT_SETUP_GUIDE.md](docs/CLIENT_SETUP_GUIDE.md) | Client account setup, credentials, env vars, local + Render deployment |

---

## Environment variables (quick table)

Full list with purposes: [docs/04-deployment.md](docs/04-deployment.md) section 3.
Template: [.env.example](.env.example).

| Variable | Required? | Notes |
|---|---|---|
| `DATABASE_URL` | **yes** | Postgres DSN; compose default works out of the box |
| `SECRET_KEY` | **yes** (prod) | App signing secret |
| `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_APP_SECRET` | **yes** for real sending | Empty `WHATSAPP_TOKEN` = gateway dry-run (logs instead of sends) |
| `LOG_LEVEL` | no | default `INFO` |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | compose only | Feed the local postgres container |
| `RASA_URL`, `IMAGE_SERVICE_URL`, `MCP_SERVER_URL`, `LLM_SERVICE_URL`, `RAG_SERVICE_URL`, `WHATSAPP_GATEWAY_URL` | no | Compose defaults are container-name URLs; rewrite for PaaS |
| `LLM_BACKEND` | no | `auto` (default: NIM remote when `LLM_API_KEY` set, else stub) / `remote` / `vllm` / `stub` |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | if remote/auto with key | NIM default `https://integrate.api.nvidia.com/v1`, model `nvidia/nemotron-4-3b-instruct` (verify in catalog); key is a secret |
| `VLLM_BASE_URL`, `VLLM_MODEL` | if `vllm` | Point at an OpenAI-compatible endpoint (local vLLM / external) |
| `EMBEDDING_BACKEND`, `EMBEDDINGS_URL`, `EMBEDDINGS_API_KEY`, `EMBEDDING_MODEL` | if remote/auto with key | `auto` = remote `/v1/embeddings` when key set, else keyword; `EMBEDDING_MODEL` defaults to remote `text-embedding-3-small` (use a sentence-transformers id for `local`) |
| `FAISS_INDEX_PATH`, `RAG_BACKEND` | no | RAG tuning; index must match the serving encoder |
| `INGEST_TOKEN` | recommended | Guards rag-service `/ingest` (`X-Ingest-Token` header) |
| `POSTHOG_API_KEY`, `POSTHOG_HOST` | no | Empty key = analytics no-op |
| `RENDER_DEPLOY_HOOK_URL`, `FLY_API_TOKEN` | CI only | Deploy hooks / Fly token |
| `GRAFANA_ADMIN_USER`, `GRAFANA_ADMIN_PASSWORD` | no | Local Grafana login (dev default admin/admin) |
| `CRM_DEFAULT_OWNER` | no | default `sales` |
| `CRM_STALE_DEAL_DAYS` | no | default `7` |
| `META_ACCESS_TOKEN` | no | Meta token for studio Facebook/Instagram auto-publish; draft-only without |
| `META_PAGE_ID` / `META_IG_USER_ID` | no | Meta page / Instagram user id for studio social auto-publish |

---

## Troubleshooting

- **Cold starts / slow first reply (Render free):** services spin down after ~15 min idle;
  the first request can take 30-60 s. Expected on the free tier - keep expectations
  realistic or move Rasa to an always-on small machine.
- **`[stub]` prefix on llm-service answers:** `LLM_BACKEND=auto` falls back to the stub when
  `LLM_API_KEY` is unset (or the provider is rate-limited/erroring after one retry), returning
  deterministic templated text so the stack runs with no keys/GPU. Set `LLM_API_KEY` for NVIDIA
  NIM, or `LLM_BACKEND=vllm` + `VLLM_BASE_URL`/`VLLM_MODEL` for local generation. Watch for
  `backend: "stub(fallback)"` as the availability signal.
- **rag-service 503 "index not built":** vector mode with no FAISS index - run
  `make ingest` (or `curl -X POST -H "X-Ingest-Token: $INGEST_TOKEN"
  http://localhost:8004/ingest`). In keyword mode `/search` and `/ask` work without an index.
  On Render free the index is on ephemeral disk and is lost on redeploy - re-ingest after each deploy.
- **rag-service looks keyword-ish / low-quality retrieval:** you are in keyword mode (no
  `EMBEDDINGS_API_KEY`). Set `EMBEDDINGS_API_KEY` (+ `EMBEDDING_MODEL`) for semantic retrieval,
  or `EMBEDDING_BACKEND=local` with the opt-in local build (~1 GB).
- **NIM model 404 / embeddings 401:** verify `LLM_MODEL` in the NIM catalog and
  `EMBEDDINGS_API_KEY`/`EMBEDDINGS_URL` for your embeddings provider.
- **Celery broker:** there is no Redis - the broker is PostgreSQL (SQLAlchemy transport).
  If `scan_follow_ups` never fires, check `scheduler-worker`/`scheduler-beat` logs and that
  both point at the same `DATABASE_URL`.
- **WhatsApp sends do nothing:** without `WHATSAPP_TOKEN` the gateway runs in dry-run mode
  (messages are logged). Set the four `WHATSAPP_*` vars for real delivery.
- **Port conflicts:** everything binds to localhost ports listed above; stop conflicting
  processes or edit the `ports:` mappings in `docker-compose.yml`.
