# Truck Dede - Deployment Guide

Related: [01-functional-requirements.md](01-functional-requirements.md),
[03-architecture.md](03-architecture.md), [05-usage-guide.md](05-usage-guide.md),
[06-monitoring-kpis.md](06-monitoring-kpis.md). Schema/seed: [../db/init.sql](../db/init.sql).

---

## 1. Local Runbook (Docker Compose)

Prerequisites: Docker Desktop (WSL2 backend), PowerShell, ~8GB free RAM.

```powershell
# 1. clone / open the repo
cd "D:\TRUCK DEDO"

# 2. configure environment
Copy-Item .env.example .env
# edit .env: set SECRET_KEY, DATABASE_URL, WHATSAPP_* vars (see table in section 3)

# 3. build + start everything (db auto-seeds on first start with a fresh volume)
docker compose up --build

# core services only (no gpu profile):
docker compose up -d postgres rasa whatsapp-gateway image-service mcp-server llm-service rag-service celery-worker celery-beat metabase prometheus grafana

# with vLLM (requires NVIDIA GPU + docker compose profiles):
docker compose --profile gpu up -d vllm
```

Notes:
- `db/init.sql` is mounted into the postgres container at
  `/docker-entrypoint-initdb.d/init.sql` and runs **only on a fresh volume**. To re-apply
  manually: `docker compose exec -T postgres psql -U truckdede -d truckdede -f /docker-entrypoint-initdb.d/init.sql`
  (the file is idempotent).
- Celery broker is PostgreSQL (SQLAlchemy); no Redis container is started.
- `LLM_BACKEND=auto` by default: NVIDIA NIM (remote, free tier) when `LLM_API_KEY` is set,
  else the stub. Set `LLM_BACKEND=vllm` + `VLLM_BASE_URL`/`VLLM_MODEL` for the gpu-profile
  vLLM container. `EMBEDDING_BACKEND=auto` uses remote `/v1/embeddings` when
  `EMBEDDINGS_API_KEY` is set, else keyword mode (no index/torch needed).
- Verify: `curl http://localhost:8003/health`, `http://localhost:5005/`, `http://localhost:8001/health`,
  `http://localhost:8002/health`, `http://localhost:8000/health`, `http://localhost:8004/health`.
  `http://localhost:8005/health` (studio).

---

## 2. Render.com (Primary Host - Free Tier)

### 2.1 Blueprint deployment

1. Push the repo to GitHub (section 4).
2. Render dashboard -> **New** -> **Blueprint** -> select the repo. Render reads `render.yaml`.
3. `render.yaml` declares: web services (whatsapp-gateway, rasa, image-service, mcp-server,
   llm-service, rag-service), the free Postgres instance, and cron-style schedulers where
   applicable. Celery worker/beat are **not** free on Render - see 2.3.
4. Set the environment variables from the table in section 3 (mark secret ones as
   "Secret" in the Render dashboard or via `sync: false` + manual entry in render.yaml).
5. Deploy. Each service gets a public URL like `https://truckdede-whatsapp-gateway.onrender.com`.

### 2.2 Free-tier caveats (must-read)

| Caveat | Impact | Mitigation |
|---|---|---|
| Free web services **spin down after ~15 min idle**; next request cold-starts (up to ~60s) | First message after idle is slow | Acceptable at 0.004 rps average; keep-alive pings optional; document to users |
| Free Postgres **expires after 30 days** (1GB cap) | Data loss risk on expired instances | Export regularly: `pg_dump "$env:DATABASE_URL" -Fc -f backup.dump`; recreate + restore on expiry. Upgrade to paid Postgres for production |
| **No GPU** | vLLM cannot run | Use the default `LLM_BACKEND=auto` with `LLM_API_KEY` for NVIDIA NIM (free tier), else the stub; set `VLLM_BASE_URL` for another external OpenAI-compatible endpoint if desired |
| **Celery worker/beat not free** on Render | Follow-up scheduler has no free home | Run worker+beat on a small VPS or locally against the Render Postgres (`DATABASE_URL`), or upgrade; Render **cron jobs are paid** |
| Build times / 512MB RAM on free instances | Heavy images may OOM | Keep images slim; Rasa image is the largest - monitor |
| **Rasa needs ~1-2 GB RAM** (exceeds the 512 MB free instance) | rasa service OOM-crashes on the free plan | Run rasa on a small VPS or a Fly machine, reduce DIET epochs / pipeline complexity in `rasa/config.yml`, or use the gateway+stub path (whatsapp-gateway + llm-service with `LLM_BACKEND=stub`) without Rasa NLU |
| **rag-service fits 512 MB with remote embeddings or keyword mode; the local encoder needs ~1 GB** | The light image (no torch) runs remote/keyword on the free instance; `INSTALL_LOCAL_EMBEDDINGS=1` (sentence-transformers) needs a paid instance | Default to remote embeddings (`EMBEDDING_BACKEND=auto` + `EMBEDDINGS_API_KEY`) or keyword mode on the free tier; use the local encoder only on a paid instance, and build the index with the **same** encoder the serving process uses |

### 2.3 Celery on a budget

Option A (recommended for free tier): run the worker/beat on any always-on small machine:

```bash
export DATABASE_URL="postgresql://..."
celery -A scheduler.celery_app worker -B --loglevel=info   # -B embeds beat
```

Option B: Render background worker (paid) or Render cron jobs (paid) hitting an admin
endpoint that enqueues `scan_follow_ups`.

### 2.4 Deploy hooks

Render provides a deploy hook URL per service. Store it in GitHub Actions as
`RENDER_DEPLOY_HOOK_URL` (section 4) so pushes to `main` trigger redeploys:

```
https://api.render.com/deploy/srv-XXXX?key=YYYY
```

---

### 2.5 Fly.io Alternative

Fly.io is a documented fallback if Render free tiers become restrictive. Note: Fly moved to
**pay-as-you-go billing** (no permanent free tier for new orgs; small always-on machines cost
a few dollars/month, with a free allowance history that varies by org age).

Per-app deployment (one `fly.toml` per service):

```powershell
fly auth login
fly launch --now            # per service directory, generates fly.toml
fly secrets set DATABASE_URL="postgresql://..." WHATSAPP_TOKEN="..." # etc.
fly deploy
```

- Each service (gateway, rasa, image, mcp, llm, rag) gets its own app + `fly.toml`
  (internal_port matching the service port, e.g. 8003 for the gateway).
- Postgres: use Fly's own managed Postgres or keep Render's; set `DATABASE_URL` accordingly.
- Celery worker/beat: one small always-on machine (`fly machines run`) works well on Fly.
- CI: set `FLY_API_TOKEN` in GitHub Actions and deploy with `flyctl deploy` in the workflow.

Trade-off summary: Render = truly free but spin-down + Postgres expiry + no free workers;
Fly = predictable small bill, no spin-down for machines, simpler worker story.

---
## 3. Environment Variables

| Variable | Required | Secret | Purpose |
|---|---|---|---|
| `DATABASE_URL` | yes | yes | SQLAlchemy/Postgres DSN (all services + Celery broker) |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | compose only | no | Feed the local postgres container; ignored on Render (managed Postgres) |
| `SECRET_KEY` | yes | yes | Session/signing secret |
| `LOG_LEVEL` | no | no | `DEBUG`/`INFO`/`WARNING` (default `INFO`) |
| `WHATSAPP_TOKEN` | yes | yes | Meta permanent access token |
| `WHATSAPP_PHONE_NUMBER_ID` | yes | no | Cloud API phone number id |
| `WHATSAPP_VERIFY_TOKEN` | yes | no | Webhook GET verification token (`hub.verify_token`) |
| `WHATSAPP_APP_SECRET` | yes | yes | HMAC secret for `X-Hub-Signature-256` |
| `WHATSAPP_GRAPH_VERSION` | no | no | e.g. `v21.0` |
| `RASA_URL` | yes | no | Rasa REST base (gateway -> Rasa) |
| `IMAGE_SERVICE_URL` | yes | no | image-service base |
| `MCP_SERVER_URL` | yes | no | mcp-server base (REST mirror) |
| `LLM_SERVICE_URL` | yes | no | llm-service base |
| `RAG_SERVICE_URL` | yes | no | rag-service base |
| `WHATSAPP_GATEWAY_URL` | yes | no | gateway base (used by Celery sender / internal calls) |
| `LLM_BACKEND` | no | no | `auto` (default: NVIDIA NIM remote when `LLM_API_KEY` set, else stub) / `remote` / `vllm` / `stub` |
| `LLM_BASE_URL` | if remote/auto with key | no | NVIDIA NIM default `https://integrate.api.nvidia.com/v1` (or any OpenAI-compatible `/v1`) |
| `LLM_API_KEY` | if remote/auto with key | yes | NVIDIA NIM/provider API key (blank = stub) |
| `LLM_MODEL` | no | no | default `nvidia/nemotron-4-3b-instruct` (verify in the NIM catalog) |
| `VLLM_BASE_URL` | if vllm | no | vLLM OpenAI-compatible endpoint |
| `VLLM_MODEL` | if vllm | no | e.g. `nvidia/Nemotron-4-3B-Instruct` |
| `EMBEDDING_BACKEND` | no | no | `auto` (default: remote `/v1/embeddings` when `EMBEDDINGS_API_KEY` set, else keyword) / `remote` / `local` / `keyword` |
| `EMBEDDINGS_URL` | if remote/auto with key | no | embeddings endpoint default `https://api.openai.com/v1` (or any OpenAI-compatible `/v1`) |
| `EMBEDDINGS_API_KEY` | if remote/auto with key | yes | embeddings API key (blank = keyword mode) |
| `EMBEDDING_MODEL` | no | no | remote default `text-embedding-3-small`; for `EMBEDDING_BACKEND=local` set a sentence-transformers model id (e.g. `sentence-transformers/all-MiniLM-L6-v2`) |
| `FAISS_INDEX_PATH` | no | no | path/volume for the FAISS index |
| `RAG_BACKEND` | no | no | retrieval implementation selector |
| `INGEST_TOKEN` | yes (if RAG ingest exposed) | yes | guards re-ingest endpoint |
| `POSTHOG_API_KEY` | no | yes | PostHog Cloud key (unset = no-op) |
| `POSTHOG_HOST` | no | no | default `https://us.i.posthog.com` |
| `STORAGE_BACKEND` | no | no | Studio storage backend: `local` (default) or `r2` |
| `UPLOAD_DIR` | no | no | Studio upload directory, default `/app/data/uploads` |
| `R2_ENDPOINT_URL` / `R2_ACCESS_KEY_ID` / `R2_SECRET_ACCESS_KEY` / `R2_BUCKET_NAME` / `R2_PUBLIC_BASE_URL` | no | no | R2/S3-compatible object storage for studio uploads (optional; local backend used when unset) |
| `META_ACCESS_TOKEN` | no | yes | Meta access token for studio Facebook/Instagram auto-publish |
| `META_API_VERSION` | no | no | default `v21.0` |
| `META_PAGE_ID` / `META_IG_USER_ID` | no | no | Meta page / Instagram user id for studio social auto-publish |
| `STUDIO_BASE_URL` | no | no | Studio public URL, default `http://localhost:8005` |
| `CRM_DEFAULT_OWNER` | no | no | Default owner for new CRM records, default `sales` |
| `CRM_STALE_DEAL_DAYS` | no | no | Days of inactivity before a deal is considered stale, default `7` |
| `RENDER_DEPLOY_HOOK_URL` | CI only | yes | GitHub Actions deploy hook |
| `FLY_API_TOKEN` | CI only (Fly alt) | yes | GitHub Actions Fly deploy token |

---

## 3.5 Studio on Render

The `studio` web service is declared in `render.yaml`. On the Render free tier the
instance disk is ephemeral, so studio uploads are lost on redeploy when
`STORAGE_BACKEND=local` (the default). For persistent uploads either use
`STORAGE_BACKEND=r2` with `R2_*` credentials, or accept that uploads live only
until the next redeploy. Verify at `https://<studio-host>/health` and
`https://<studio-host>/dashboard`.

## 3.6 CRM on Render

The CRM runs inside the `studio` container (port 8005 in compose; its public URL on Render). No extra port is required. The scheduler tasks `crm_due_tasks` (every 15 min) and `crm_stale_deals` (daily 09:00) run on the scheduler worker/beat, which is **not** free on Render - run worker+beat on another host or locally against the Render Postgres (section 2.3).

CRM env vars (`CRM_DEFAULT_OWNER`, `CRM_STALE_DEAL_DAYS`) are listed in the table in section 3. `META_ACCESS_TOKEN` + `META_PAGE_ID`/`META_IG_USER_ID` are optional for studio Facebook/Instagram auto-publish (draft-only without). `WHATSAPP_TOKEN` is optional: empty = dry-run (messages logged, not sent); set the four `WHATSAPP_*` vars for real WhatsApp sending (broadcasts and due-task reminders).
## 4. GitHub Setup + CI/CD

```powershell
# create + push (run once; repo owner performs this)
git init
git add .
git commit -m "Initial Truck Dede commit"
git branch -M main
git remote add origin https://github.com/<org>/truckdede.git
git push -u origin main
```

GitHub Actions secrets (repo -> Settings -> Secrets and variables -> Actions):

| Secret | Used by |
|---|---|
| `RENDER_DEPLOY_HOOK_URL` | deploy job on `main` (Render webhook trigger) |
| `FLY_API_TOKEN` | optional Fly.io deploy job |

The workflow (`.github/workflows/`, owned by the CI agent) runs: lint -> test -> docker build
-> deploy on `main`. Deploy step is a simple `curl` of the deploy hook:

```yaml
- name: Trigger Render deploy
  if: github.ref == 'refs/heads/main'
  run: curl -sX POST "$RENDER_DEPLOY_HOOK_URL"
```

---

## 5. WhatsApp Cloud API Setup

1. Go to [Meta for Developers](https://developers.facebook.com/) -> create an app -> add the
   **WhatsApp** product.
2. In the WhatsApp section you get a test number; for production configure a real number and
   complete business verification.
3. Copy:
   - **Phone number id** -> `WHATSAPP_PHONE_NUMBER_ID`
   - **Permanent access token** (System User token recommended) -> `WHATSAPP_TOKEN`
   - **App secret** (App dashboard -> App settings -> Advanced -> Security) -> `WHATSAPP_APP_SECRET`
4. Choose a random string for `WHATSAPP_VERIFY_TOKEN` (you choose it; Meta just echoes it back).
5. Configure the webhook:
   - Callback URL: `https://<gateway-host>/webhooks/whatsapp`
   - Verify token: value of `WHATSAPP_VERIFY_TOKEN`
   - Subscribe to fields: **messages** (and `message_deliveries`/`message_reads` if used).
6. Set `WHATSAPP_GRAPH_VERSION` (e.g. `v21.0`).
7. For follow-ups outside the 24h window, create and submit **message templates** in
   Meta Business Manager (Marketing/API category) and reference their exact names in the
   `follow_ups.template` values.

---

## 6. PostHog

1. Create a PostHog Cloud project (or use self-hosted; set `POSTHOG_HOST`).
2. Project settings -> copy the project API key -> `POSTHOG_API_KEY`.
3. Without the key, analytics is a no-op; the bot keeps working.

---

## 7. Metabase

1. First login: open `http://localhost:3000` (or the Render Metabase URL), set admin email/password.
2. Add data -> PostgreSQL -> host `postgres` (compose) or the Render Postgres internal host;
   database `truckdede`; user/password from `DATABASE_URL`.
3. Import the KPI dashboard (questions saved from [06-monitoring-kpis.md](06-monitoring-kpis.md)
   SQL) or build the four panels: daily replies, conversion funnel, photo volume, seller pipeline.

---

## 8. Post-Deploy Verification Checklist

- [ ] `GET /health` returns 200 on: whatsapp-gateway, image-service, mcp-server, llm-service,
      rag-service; Rasa `GET /` responds; Celery worker shows `celery@... ready`.
- [ ] Prometheus targets page (`:9090/targets`) shows all services `UP`; Grafana dashboard
      `truckdede-kpis` loads.
- [ ] Synthetic webhook test: `GET https://<gateway-host>/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=<WHATSAPP_VERIFY_TOKEN>&hub.challenge=123`
      returns `123`.
- [ ] Signed POST test (or Meta's "Test webhook" in App dashboard) produces a bot reply path
      in logs (stub LLM is fine).
- [ ] `docker compose exec postgres psql ... -c "select count(*) from vehicles;"` returns 6 (seed).
- [ ] Run `python scripts/verify_env.py` and `python scripts/smoke_test.py` (see
      [05-usage-guide.md](05-usage-guide.md)).
- [ ] Run `bash scripts/verify_e2e.sh` (health + webhook-verify + optional /select_image probe;
      set `BASE_URLS` for non-local hosts) and, for Render deploys, `bash scripts/deploy_render.sh`
      (fires the deploy hooks from `.env`; run via git-bash on Windows).
- [ ] Metabase dashboard shows seed data; PostHog receives events (if key set).