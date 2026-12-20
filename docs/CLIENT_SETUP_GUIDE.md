# Truck Dede - Client Account Setup & Configuration Guide

**Product:** Truck Dede WhatsApp CRM (truck/vehicle marketplace chatbot platform)
**Status:** CRM fully built and committed (a899e3e). Documentation only — no code changes.
**Primary host:** Render.com (free tier) • **Alternative:** Fly.io (pay-as-you-go)
**Local stack:** Docker Compose (Postgres + 8 web services + Metabase/Prometheus/Grafana)

---

## 1. Overview

Truck Dede is a WhatsApp CRM and truck marketplace platform. Buyers browse trucks, sellers submit listing requests, drivers join a transport group, and operators track deals, tasks, and KPIs — all through WhatsApp.

**What it does**
- Contacts, deals, pipeline kanban, tasks, notes, broadcasts (WhatsApp CRM)
- WhatsApp broadcast and message handling via Meta WhatsApp Cloud API
- Rasa conversational AI for buy / sell / group / location / follow-up intents
- Microservices: image-service (photo selection), mcp-server (marketplace tools), rag-service (FAISS retrieval Q&A), llm-service (NVIDIA NIM remote LLM, stub fallback)
- Scheduler automation: Celery worker/beat sends due-task reminders every 15 min and stale-deal follow-ups daily at 09:00
- Analytics: PostHog events + Metabase BI dashboards + Prometheus/Grafana metrics

**Where things run**
| Environment | What runs there | How you access it |
|---|---|---|
| Local dev (Docker Compose) | Full stack: Postgres, all services, Metabase, Prometheus, Grafana | `localhost` ports (8005 dashboard, /crm CRM) |
| Render production | Managed Postgres + 6 web services (whatsapp-gateway, rasa, image-service, mcp-server, llm-service, rag-service, studio) | Public `.onrender.com` URLs |
| Fly.io (alternative) | One app per service, pay-as-you-go VMs | `flyctl` CLI, `.fly.dev` URLs |
| External SaaS | Meta WhatsApp Cloud API, NVIDIA NIM, PostHog, Cloudflare R2 (optional) | Provider dashboards / API keys |

> **Warning — free tier limits (Render free plan):** web services spin down after ~15 min idle (cold start up to ~60 s on first request), free Postgres expires after 30 days (recreate + restore from `pg_dump`), no GPUs, Celery worker/beat cannot run as free web services (run on a VPS/Fly/locally or upgrade), Rasa needs ~1–2 GB RAM which exceeds the 512 MB free instance (run Rasa on a small VPS/Fly or use the gateway + stub path without Rasa NLU).

---

## 2. Accounts You Need to Create

Create these accounts in order. Keep credentials in a password manager — never commit them to Git.

| # | Account | Purpose | Cost tier | Setup URL | Credentials you get |
|---|---|---|---|---|---|
| 1 | GitHub | Repo host, CI/CD (lint/test/build/deploy via GitHub Actions) | Free | github.com | Repo, `RENDER_DEPLOY_HOOK_URL` secret, `FLY_API_TOKEN` secret |
| 2 | Render.com | Primary hosting: managed Postgres + web services | Free tier | render.com | Dashboard, service URLs (`*.onrender.com`), deploy hook URLs, DB connection string |
| 3 | Fly.io | Alternative hosting if Render limits are hit | Pay-as-you-go | fly.io | `flyctl` CLI, `FLY_API_TOKEN`, app URLs (`*.fly.dev`) |
| 4 | Meta for Developers | WhatsApp Cloud API — send/receive WhatsApp messages | Free | developers.facebook.com | App ID, App secret, Phone number ID, permanent access token, verify token (you choose) |
| 5 | NVIDIA NIM | LLM backend (Nemotron-4-3B-Instruct), remote OpenAI-compatible `/v1` | Free tier + credits | integration.nvidia.com | API key, model ID `nvidia/nemotron-4-3b-instruct`, base URL `https://integrate.api.nvidia.com/v1` |
| 6 | PostHog | Product/event analytics (KPI funnels) | Free tier | posthog.com | Project API key, host (`https://us.i.posthog.com`) |
| 7 | Cloudflare R2 | Image/object storage for studio uploads (optional; local default) | Free 10 GB | dash.cloudflare.com | Bucket name, access key ID, secret access key, endpoint, public base URL |
| 8 | Metabase | BI dashboards over Postgres — self-hosted via Docker, no account needed | Free (self-hosted) | metabase.com (download) | Admin email/password you set at first login |

---

## 3. Step-by-Step Account Setup

### 3.1 GitHub — create repo and push code

1. Go to https://github.com and sign in (or create an account).
2. Create a new repository named `truckdede` (public or private). Do **not** initialize with a README — the repo already has code.
3. In PowerShell, from `D:\TRUCK DEDO`:

```powershell
git init
git add .
git commit -m "Initial Truck Dede commit"
git branch -M main
git remote add origin https://github.com/<your-org>/truckdede.git
git push -u origin main
```

> **Important:** `.env` is in `.gitignore` and must never be committed. Only `.env.example` goes to GitHub.

4. Add the deploy hook secret: GitHub repo → Settings → Secrets and variables → Actions → New repository secret:
   - Name: `RENDER_DEPLOY_HOOK_URL` (value obtained in step 3.2 after the Render blueprint creates services)
   - Name: `FLY_API_TOKEN` (optional, only if using Fly.io)

### 3.2 Render.com — create account, connect GitHub, deploy blueprint

1. Go to https://render.com and sign up/sign in.
2. Connect your GitHub account (Settings → GitHub → Connect).
3. Dashboard → **New** → **Blueprint** → select the `truckdede` repo. Render reads `render.yaml` at the repo root.
4. `render.yaml` declares:
   - Managed Postgres: `truck-dede-db` (free plan, expires after 30 days)
   - Web services: `truck-dede-whatsapp-gateway`, `truck-dede-rasa`, `truck-dede-image-service`, `truck-dede-mcp-server`, `truck-dede-llm-service`, `truck-dede-rag-service`
   - (studio is also declared in render.yaml)
5. Click **Apply**. Render builds and deploys each service.
6. Once created, each service gets a public URL like `https://truck-dede-whatsapp-gateway.onrender.com`.
7. Fill **sync: false** secrets in the Render dashboard (never commit these):
   - For each service: `SECRET_KEY` (generate: `python -c "import secrets; print(secrets.token_urlsafe(48))"`)
   - WhatsApp: `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_APP_SECRET`
   - LLM: `LLM_API_KEY` (NVIDIA NIM key)
   - RAG: `EMBEDDINGS_API_KEY`, `INGEST_TOKEN`
   - Studio: `META_ACCESS_TOKEN`, `META_PAGE_ID`, `META_IG_USER_ID`
   - (Other `sync: false` keys as listed in render.yaml)
8. Copy the Postgres connection string from the `truck-dede-db` dashboard → set `DATABASE_URL` on services via `fromDatabase` (already wired in render.yaml).
9. **Rewrite placeholder `*_URL` values** to the real deployed URLs once all services exist (e.g. `RASA_URL=https://truck-dede-rasa.onrender.com`). render.yaml ships with placeholder values.
10. Get deploy hooks: each service dashboard → Settings → Deploy Hook → copy URL → store as `RENDER_DEPLOY_HOOK_URL` (blueprint-wide) or `RENDER_DEPLOY_HOOK_<SERVICE>` in GitHub secrets / `.env`.

> **Warning — free tier caveats:** services spin down after ~15 min idle; first request after idle is a slow cold start. Free Postgres expires after 30 days — export regularly with `pg_dump`. No GPUs on Render — use `LLM_BACKEND=auto` with NVIDIA NIM (or stub). Celery worker/beat not free on Render — run them on a small VPS/Fly/locally against the Render Postgres. Rasa OSS needs ~1–2 GB RAM, exceeding the 512 MB free instance — run Rasa on a VPS/Fly or drop Rasa NLU (gateway + stub path).

### 3.3 WhatsApp Cloud API — Meta app, phone number, tokens, webhook

1. Go to https://developers.facebook.com, sign in, create an app (Business → WhatsApp).
2. Add the **WhatsApp** product to your app.
3. In the WhatsApp section:
   - A test phone number is provided; for production configure a real number and complete Meta business verification.
   - Copy **Phone number ID** → `WHATSAPP_PHONE_NUMBER_ID`
   - Generate a **permanent access token** (System User token recommended) → `WHATSAPP_TOKEN`
   - App dashboard → Settings → Advanced → Security → copy **App secret** → `WHATSAPP_APP_SECRET`
4. Choose a random string for `WHATSAPP_VERIFY_TOKEN` (you invent it; Meta echoes it back during verification).
5. Set `WHATSAPP_GRAPH_VERSION=v21.0` (or the current version shown in your app).
6. Configure the webhook in the WhatsApp product settings:
   - **Callback URL:** `https://<gateway-host>/webhooks/whatsapp` (locally `http://localhost:8003/webhooks/whatsapp`; on Render `https://truck-dede-whatsapp-gateway.onrender.com/webhooks/whatsapp`)
   - **Verify token:** value of `WHATSAPP_VERIFY_TOKEN`
   - **Subscribe to fields:** `messages` (add `message_deliveries`, `message_reads` if needed)
7. Click **Verify** and **Save**. Meta sends a GET handshake; the gateway echoes `hub.challenge` back.
8. For follow-ups outside the 24-hour customer-service window, create and submit **message templates** in Meta Business Manager (Marketing/API category) and reference their exact names in follow-up configs.

> **Tip:** Without `WHATSAPP_TOKEN` the gateway runs in dry-run mode (messages logged, not sent) — fine for local dev, no real WhatsApp delivery.

### 3.4 NVIDIA NIM — API key and model

1. Go to https://integration.nvidia.com, sign up, and create an API key (free tier includes monthly credits).
2. Copy the key → `LLM_API_KEY`.
3. Default model: `nvidia/nemotron-4-3b-instruct` → `LLM_MODEL` (verify the exact ID in the NIM model catalog; set `LLM_MODEL` if it differs).
4. Base URL: `https://integrate.api.nvidia.com/v1` → `LLM_BASE_URL`.
5. Backend: `LLM_BACKEND=auto` (uses NIM when `LLM_API_KEY` is set, else the deterministic stub).

> Without a NIM key, answers carry a `[stub]` prefix — the stack still works with templated responses.

### 3.5 PostHog — project and API key

1. Go to https://posthog.com, sign up, create a new project.
2. Project settings → copy the **Project API key** → `POSTHOG_API_KEY`.
3. Host: `https://us.i.posthog.com` → `POSTHOG_HOST` (or your self-hosted host).
4. Without a key, analytics is a silent no-op — the bot keeps working.

### 3.6 Cloudflare R2 — bucket and keys (optional)

Skip this unless you need persistent studio uploads on Render (free Render disk is ephemeral — uploads are lost on redeploy).

1. Go to https://dash.cloudflare.com → R2 → Create a bucket (e.g. `truckdede-uploads`).
2. R2 → Manage R2 API tokens → Create an API token → copy **Access key ID** and **Secret access key**.
3. Endpoint: `https://<account-id>.r2.cloudflarestorage.com` → `R2_ENDPOINT_URL`.
4. Public base URL (if you set up a custom domain / public bucket) → `R2_PUBLIC_BASE_URL`.
5. Set `STORAGE_BACKEND=r2` in studio env; otherwise studio defaults to `local`.

### 3.7 Fly.io — alternative host (if Render limits are hit)

Fly is pay-as-you-go (no permanent free tier for new orgs; small always-on machines cost a few USD/month).

1. Install `flyctl`: https://fly.io/docs/hands-on/install/
2. `fly auth login` (browser opens to authenticate).
3. One Fly app per service. Copy `fly.toml` per service, adjust `app`, `internal_port`, and `dockerfile`:

```powershell
fly launch --dockerfile image-service/Dockerfile
fly secrets set DATABASE_URL="postgresql://..." WHATSAPP_TOKEN="..." # etc.
fly deploy
```

4. `FLY_API_TOKEN` (`fly tokens create`) goes to GitHub secrets for CI deploys.
5. Celery worker/beat: one small always-on machine (`fly machines run`) works well on Fly.

---

## 4. Environment Variables

Copy `.env.example` to `.env` and fill real values. `.env` is never committed.

| Variable | Purpose | Required? | Example value | Where to get it |
|---|---|---|---|---|
| `DATABASE_URL` | SQLAlchemy/Postgres DSN (all services + Celery broker) | Yes | `postgresql+psycopg://truckdedo:truckdedo@postgres:5432/truckdedo` (local) / Render managed Postgres connection string (prod) | docker-compose default / Render `truck-dede-db` dashboard |
| `POSTGRES_USER` | Local Postgres username | Compose only | `truckdedo` | `.env.example` |
| `POSTGRES_PASSWORD` | Local Postgres password | Compose only | `truckdedo` | `.env.example` |
| `POSTGRES_DB` | Local Postgres database name | Compose only | `truckdedo` | `.env.example` |
| `SECRET_KEY` | App signing/session secret | Yes (prod) | `aB3x...` (48 chars) | `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `LOG_LEVEL` | Log verbosity | No | `INFO` | You choose (`DEBUG`/`INFO`/`WARNING`) |
| `WHATSAPP_TOKEN` | Meta permanent access token | Yes for real sending | `EAAB...` | Meta for Developers → WhatsApp |
| `WHATSAPP_PHONE_NUMBER_ID` | Cloud API phone number ID | Yes for real sending | `123456789012345` | Meta for Developers → WhatsApp |
| `WHATSAPP_VERIFY_TOKEN` | Webhook GET verification token | Yes for real sending | `truckdede-verify-abc123` | You choose (random string) |
| `WHATSAPP_APP_SECRET` | HMAC secret for `X-Hub-Signature-256` | Yes for real sending | `1a2b3c...` (secret) | Meta → App → Settings → Advanced → Security |
| `WHATSAPP_GRAPH_VERSION` | Graph API version | No | `v21.0` | Meta app dashboard |
| `RASA_URL` | Rasa REST base (gateway → Rasa) | No | `http://rasa:5005` (local) / `https://truck-dede-rasa.onrender.com` (prod) | compose default / your Render URL |
| `IMAGE_SERVICE_URL` | image-service base | No | `http://image-service:8001` / Render URL | compose default / your Render URL |
| `MCP_SERVER_URL` | mcp-server base | No | `http://mcp-server:8002` / Render URL | compose default / your Render URL |
| `LLM_SERVICE_URL` | llm-service base | No | `http://llm-service:8000` / Render URL | compose default / your Render URL |
| `RAG_SERVICE_URL` | rag-service base | No | `http://rag-service:8004` / Render URL | compose default / your Render URL |
| `WHATSAPP_GATEWAY_URL` | gateway base (Celery sender / internal) | No | `http://whatsapp-gateway:8003` / Render URL | compose default / your Render URL |
| `LLM_BACKEND` | LLM mode: `auto\|remote\|vllm\|stub` | No | `auto` | You choose |
| `LLM_BASE_URL` | LLM provider base URL | If remote/auto with key | `https://integrate.api.nvidia.com/v1` | NVIDIA NIM |
| `LLM_API_KEY` | LLM provider API key | If remote/auto with key | `nvapi-...` (secret) | NVIDIA NIM |
| `LLM_MODEL` | LLM model ID | No | `nvidia/nemotron-4-3b-instruct` | NVIDIA NIM catalog |
| `VLLM_BASE_URL` | Local vLLM endpoint | If `vllm` | `http://vllm:8000/v1` | Your GPU host |
| `VLLM_MODEL` | Local vLLM model | If `vllm` | `nvidia/Nemotron-4-3B-Instruct` | Your GPU host |
| `OPENAI_API_KEY` | OpenAI key (only if pointing at OpenAI directly) | Optional | `sk-...` | openai.com |
| `EMBEDDING_BACKEND` | Embedding mode: `auto\|remote\|local\|keyword` | No | `auto` | You choose |
| `EMBEDDINGS_URL` | Embeddings endpoint | If remote/auto with key | `https://api.openai.com/v1` | Your embeddings provider |
| `EMBEDDINGS_API_KEY` | Embeddings API key | If remote/auto with key | `sk-...` (secret) | Your embeddings provider |
| `EMBEDDING_MODEL` | Embedding model ID | No | `text-embedding-3-small` (remote) / `sentence-transformers/all-MiniLM-L6-v2` (local) | Your provider |
| `FAISS_INDEX_PATH` | FAISS index path | No | `data/faiss` | You choose |
| `RAG_BACKEND` | Retrieval implementation selector | No | `faiss` | You choose |
| `INGEST_TOKEN` | Guards rag-service `/ingest` | Recommended | `truckdede-ingest-...` | You choose (random string) |
| `POSTHOG_API_KEY` | PostHog project key | No | `phc_...` (secret) | PostHog project settings |
| `POSTHOG_HOST` | PostHog host | No | `https://us.i.posthog.com` | PostHog |
| `STORAGE_BACKEND` | Studio storage: `local` or `r2` | No | `local` | You choose |
| `UPLOAD_DIR` | Studio upload directory | No | `/app/data/uploads` | You choose |
| `R2_ENDPOINT_URL` | R2/S3 endpoint | Optional | `https://<acct>.r2.cloudflarestorage.com` | Cloudflare R2 |
| `R2_ACCESS_KEY_ID` | R2 access key | Optional (secret) | `...` | Cloudflare R2 |
| `R2_SECRET_ACCESS_KEY` | R2 secret key | Optional (secret) | `...` | Cloudflare R2 |
| `R2_BUCKET_NAME` | R2 bucket name | Optional | `truckdede-uploads` | Cloudflare R2 |
| `R2_PUBLIC_BASE_URL` | Public URL for R2 objects | Optional | `https://pub.example.com` | Your R2 domain |
| `META_ACCESS_TOKEN` | Meta token for FB/IG auto-publish | Optional (secret) | `EAAB...` | Meta for Developers |
| `META_API_VERSION` | Meta API version | No | `v21.0` | Meta app dashboard |
| `META_PAGE_ID` | Meta page ID for studio publish | Optional | `1234567890` | Meta page settings |
| `META_IG_USER_ID` | Instagram user ID for studio publish | Optional | `1234567890` | Instagram settings |
| `STUDIO_BASE_URL` | Studio public URL | No | `http://localhost:8005` / Render URL | Your studio URL |
| `CRM_DEFAULT_OWNER` | Default owner for new CRM records | No | `sales` | You choose |
| `CRM_STALE_DEAL_DAYS` | Days before a deal is stale | No | `7` | You choose |
| `RENDER_DEPLOY_HOOK_URL` | Render deploy hook (CI) | CI only (secret) | `https://api.render.com/deploy/srv-...?key=...` | Render service → Settings → Deploy Hook |
| `FLY_API_TOKEN` | Fly.io API token (CI) | CI only (secret) | `fly_at...` | `fly tokens create` |
| `GRAFANA_ADMIN_USER` | Local Grafana login | No | `admin` | You choose (dev only) |
| `GRAFANA_ADMIN_PASSWORD` | Local Grafana password | No | `admin` | You choose (dev only) |

**Required for production:** `DATABASE_URL`, `SECRET_KEY`, all four `WHATSAPP_*` vars (for real WhatsApp), `LLM_API_KEY` (for real LLM answers, else stub), `INGEST_TOKEN` (to protect RAG re-ingest).

**Required only for local compose:** `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` (Render manages these via `DATABASE_URL`).

**CI-only:** `RENDER_DEPLOY_HOOK_URL`, `FLY_API_TOKEN`.

---

## 5. Local Development Setup (Windows PowerShell)

### Prerequisites
- Docker Desktop (WSL2 backend) — installed and running
- ~8 GB free RAM
- Python 3.11+ (for host-side scripts: `verify_env.py`, `smoke_test.py`)
- git

### Steps

**Step 1 — Clone / open the repo**
```powershell
# The repo is already at D:\TRUCK DEDO. If starting fresh:
git clone https://github.com/<your-org>/truckdede.git
cd "D:\TRUCK DEDO"
```

**Step 2 — Configure environment**
```powershell
Copy-Item .env.example .env
# Open .env in Notepad or VS Code and fill in:
#   SECRET_KEY, DATABASE_URL, WHATSAPP_* (optional for dry-run),
#   LLM_API_KEY / LLM_MODEL (optional, else stub),
#   EMBEDDINGS_API_KEY / EMBEDDING_MODEL (optional, else keyword mode),
#   POSTHOG_API_KEY (optional), INGEST_TOKEN (recommended)
notepad .env
```

**Step 3 — Build and start the stack**
```powershell
docker compose up --build -d
```

This starts: Postgres, Rasa, whatsapp-gateway, image-service, mcp-server, llm-service, rag-service, scheduler-worker, scheduler-beat, metabase, prometheus, grafana, studio.

> Omit the `gpu` profile unless you have an NVIDIA GPU + NVIDIA Container Toolkit. vLLM is opt-in: `docker compose --profile gpu up -d vllm`.

**Step 4 — Wait for health**
```powershell
curl http://localhost:8003/health   # whatsapp-gateway
curl http://localhost:5005/         # rasa (root returns JSON status)
curl http://localhost:8001/health   # image-service
curl http://localhost:8002/health   # mcp-server
curl http://localhost:8000/health   # llm-service
curl http://localhost:8004/health   # rag-service
curl http://localhost:8005/health   # studio
```

**Step 5 — Seed the database**
Postgres auto-seeds from `db/init.sql` on first boot of a fresh volume. To re-apply manually:
```powershell
make seed
# or:
docker compose exec -T postgres psql -U truckdedo -d truckdedo -f /docker-entrypoint-initdb.d/init.sql
```

**Step 6 — Ingest RAG documents (one-off, required before `/ask` works)**
```powershell
make ingest
# or:
docker compose exec rag-service python -m rag.ingest
```
In keyword mode (no `EMBEDDINGS_API_KEY`) this is not needed; `/search` and `/ask` work without an index.

**Step 7 — Verify the environment**
```powershell
python scripts/verify_env.py
python scripts/smoke_test.py --base-prefix http://localhost
```
`verify_env.py` reports SET/UNSET for required and optional vars. `smoke_test.py` pings `/health` on all five FastAPI services and prints a PASS/FAIL table.

**Step 8 — Access the applications**
| What | URL |
|---|---|
| Studio dashboard (+ CRM at /crm) | http://localhost:8005/dashboard |
| CRM kanban | http://localhost:8005/crm |
| WhatsApp gateway | http://localhost:8003 |
| Rasa | http://localhost:5005 |
| image-service | http://localhost:8001 |
| mcp-server | http://localhost:8002 |
| llm-service | http://localhost:8000 |
| rag-service | http://localhost:8004 |
| Metabase BI | http://localhost:3000 (set admin email/password at first login) |
| Prometheus | http://localhost:9090 |
| Grafana | http://localhost:3001 (admin/admin — dev only) |

**Smoke test curl examples**
```powershell
# image-service: pick photos for a query
curl -X POST http://localhost:8001/select_image `
  -H "Content-Type: application/json" `
  -d '{"query": "volvo", "count": 2}'

# llm-service: generate (stub prefixes answers with "[stub] ")
curl -X POST http://localhost:8000/generate `
  -H "Content-Type: application/json" `
  -d '{"prompt": "Write a one-line truck listing ad.", "max_tokens": 60}'

# rag-service: retrieval-augmented answer (requires make ingest first)
curl -X POST http://localhost:8004/ask `
  -H "Content-Type: application/json" `
  -d '{"question": "How much does the Volvo FH16 cost?", "top_k": 3}'

# gateway webhook verification (Meta handshake; echoes the challenge back)
curl "http://localhost:8003/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=$env:WHATSAPP_VERIFY_TOKEN&hub.challenge=test123"
```

**Useful Make targets**
| Target | Command | Purpose |
|---|---|---|
| `make up` | `docker compose up --build -d` | Start full stack detached |
| `make down` | `docker compose down` | Stop stack (volumes kept) |
| `make logs` | `docker compose logs -f --tail=100` | Tail all service logs |
| `make ps` | `docker compose ps` | Show container status |
| `make test` | `pytest ... -q` | Run test suite (152 tests, heavy-ML self-skip) |
| `make lint` | `ruff check ...` | Lint all Python packages |
| `make seed` | `docker compose exec -T postgres psql ... -f init.sql` | Re-apply schema/seed |
| `make ingest` | `docker compose exec rag-service python -m rag.ingest` | Rebuild FAISS index |
| `make smoke` | `python scripts/smoke_test.py` | End-to-end smoke test |

---

## 6. Production Deployment (Render)

**Step 1 — Push to GitHub**
```powershell
git add .
git commit -m "message"
git push origin main
```

**Step 2 — Create the Render blueprint**
1. Render dashboard → **New** → **Blueprint** → select the `truckdede` repo.
2. Render reads `render.yaml`, creates the managed Postgres (`truck-dede-db`) and all web services.

**Step 3 — Fill sync: false secrets**
For every service in the Render dashboard (Settings → Environment), set the `sync: false` secrets: `SECRET_KEY`, `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_APP_SECRET`, `LLM_API_KEY`, `EMBEDDINGS_API_KEY`, `INGEST_TOKEN`, `META_ACCESS_TOKEN`, `META_PAGE_ID`, `META_IG_USER_ID`. Mark secret values as **Secret**.

**Step 4 — Rewrite placeholder `*_URL` values**
After all services exist, update each service's `*_URL` env vars to the real deployed URLs (e.g. `RASA_URL=https://truck-dede-rasa.onrender.com`). render.yaml ships placeholders; this rewrite is required for inter-service calls to work in production.

**Step 5 — Deploy**
Blueprint applies automatically on push. To trigger a redeploy manually:
```powershell
# From repo root (run via git-bash / WSL on Windows)
bash scripts/deploy_render.sh
```
Or trigger individual service hooks from Render dashboard → Settings → Deploy Hook.

**Step 6 — Post-deploy verification**
```powershell
python scripts/verify_env.py
python scripts/smoke_test.py --base-prefix https://truck-dede-whatsapp-gateway.onrender.com
bash scripts/verify_e2e.sh
```
`verify_e2e.sh` checks `/health` on all services, the webhook handshake (echoes `hub.challenge`), and an optional `/select_image` probe. Override URLs with `BASE_URLS="name=url ..."` pairs for non-local hosts.

Checklist:
- [ ] `GET /health` returns 200 on whatsapp-gateway, image-service, mcp-server, llm-service, rag-service; Rasa `GET /` responds
- [ ] Webhook handshake returns the challenge string
- [ ] Signed POST test (Meta "Test webhook") produces a bot reply path in logs
- [ ] `pg_dump` backup of the Render Postgres taken
- [ ] Metabase dashboard shows seed data; PostHog receives events (if key set)

> **Warning — Render free tier:** services spin down after ~15 min idle (cold start up to ~60 s). Free Postgres expires after 30 days — export with `pg_dump "$env:DATABASE_URL" -Fc -f backup.dump` and restore on a new instance. No GPUs — `LLM_BACKEND=auto` + NVIDIA NIM or stub. Celery worker/beat not free — run on a small VPS/Fly/locally against the Render Postgres, or upgrade. Rasa exceeds 512 MB free RAM — run Rasa on a VPS/Fly or drop Rasa NLU.

---

## 7. WhatsApp Flow (End-to-End)

1. **Customer messages** your WhatsApp number (via Meta WhatsApp Cloud API).
2. **Gateway verifies** the signature (`X-Hub-Signature-256` using `WHATSAPP_APP_SECRET`) and the verify token; upserts a `conversation` row and inserts a `message_event` (direction `in`).
3. **Rasa processes** the intent: buy / sell / group / location / follow-up / other (fallback).
4. **Actions call** image-service (`/select_image`), mcp-server (REST mirror of MCP tools), rag-service (`/ask`), llm-service (`/generate`) to build the reply.
5. **Reply sent** via WhatsApp Cloud API (`WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`); outbound `message_event` recorded and `conversations.state` updated.
6. **Conversation logged** in the CRM activity feed (`GET /crm/contacts/{id}/activity` merges messages, tasks, notes).
7. **Follow-ups scheduled** by Celery beat every 15 min (`scan_follow_ups`); due rows sent via the WhatsApp client, marked `sent`/`done`, with retry bookkeeping (max 3 attempts). Outside WhatsApp's 24-hour window, follow-ups use pre-approved message templates.

---

## 8. CRM Daily Workflow (Sales Team)

The CRM lives in the studio dashboard at `http://localhost:8005/crm` (or your Render studio URL).

- **Morning:** Open `/crm` kanban board; review deals grouped by stage (New Lead → Contacted → Qualified → Negotiation → Won → Lost).
- **Follow up on due tasks:** Open tasks with `due_at <= now` get WhatsApp reminders automatically (`crm_due_tasks`, every 15 min). Complete tasks in `/crm/tasks` to stop reminders.
- **Broadcast messages:** `POST /crm/broadcast` sends to all contacts or to contacts matching a `tag`. Real WhatsApp sends when `WHATSAPP_TOKEN` is set; dry-run (logged only) without it.
- **Update deal stages:** Move deals through the pipeline as conversations progress (`PUT /crm/deals`); stage changes update `updated_at`.
- **Review Metabase dashboard:** KPI cards for daily replies, conversion funnel, photo volume, seller pipeline, follow-up health at `http://localhost:3000` (local) or your Metabase URL.

CRM env vars: `CRM_DEFAULT_OWNER` (default `sales`), `CRM_STALE_DEAL_DAYS` (default `7`). Stale deals (open, untouched beyond N days) get a follow-up task created daily at 09:00 (`crm_stale_deals`).

---

## 9. Troubleshooting

| Issue | Likely cause | Fix |
|---|---|---|
| Rasa container won't start / OOM | 512 MB Render free instance < ~1–2 GB Rasa needs | Run Rasa on a small VPS/Fly, reduce DIET epochs in `rasa/config.yml`, or use gateway + stub path without Rasa NLU |
| Webhook 403 | `WHATSAPP_VERIFY_TOKEN` mismatch between Meta and `.env` | Make both values identical; re-verify webhook in Meta dashboard |
| WhatsApp sends dry-run / not delivered | `WHATSAPP_TOKEN` empty or missing | Set all four `WHATSAPP_*` vars; restart services |
| FAISS index 503 / "index not built" | No index built yet | Run `make ingest` (or `POST /ingest` with `X-Ingest-Token`) |
| rag-service keyword-ish results | No `EMBEDDINGS_API_KEY` → keyword mode | Set `EMBEDDINGS_API_KEY` + `EMBEDDING_MODEL` for semantic retrieval |
| LLM returns `[stub]` | `LLM_API_KEY` unset or provider errored | Set `LLM_API_KEY` (NVIDIA NIM) or `LLM_BACKEND=stub` intentionally |
| 502 on Render | Cold spin-down after ~15 min idle | Wait 30–60 s and retry; expected on free tier |
| `verify_env.py` shows UNSET required vars | Missing `.env` values | Fill `.env`, restart containers (`docker compose up -d`) |
| `smoke_test.py` fails | A service isn't healthy | Check `docker compose logs <service>`; confirm dependencies (Postgres) are up |
| Follow-ups not sending | Celery worker/beat not running | Start `scheduler-worker` + `scheduler-beat` (local compose) or on VPS/Fly against prod `DATABASE_URL` |
| Studio uploads lost on redeploy | Render free disk is ephemeral, `STORAGE_BACKEND=local` | Set `STORAGE_BACKEND=r2` with `R2_*` credentials, or accept uploads last until next redeploy |
| Postgres expired (Render) | Free plan 30-day expiry | Restore from `pg_dump` backup to a new Render Postgres instance |

**Log locations**
- Local: `docker compose logs -f <service>` (or `make logs`)
- Render: Render dashboard → service → Logs stream
- Metabase/Grafana: `localhost:3000` / `localhost:3001`

**Health check endpoints**
- `GET /health` — whatsapp-gateway, image-service, mcp-server, llm-service, rag-service, studio
- `GET /` — rasa (returns JSON status)
- `GET /metrics` — Prometheus scrape targets (`localhost:9090/targets`)
- `GET /webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=...&hub.challenge=...` — webhook verification (echoes challenge)

---

## 10. Support & Escalation

- **Logs:** `docker compose logs -f <service>` locally; Render dashboard → service → Logs in production.
- **Health checks:** `GET /health` on each service; `GET /` on Rasa; `GET /metrics` for Prometheus targets.
- **Scripts:** `scripts/verify_env.py` (env check), `scripts/smoke_test.py` (service health), `scripts/verify_e2e.sh` (end-to-end: health + webhook + image probe), `scripts/deploy_render.sh` (trigger Render deploy hooks).
- **Database backup:** `pg_dump "$env:DATABASE_URL" -Fc -f backup.dump`; restore with `pg_restore -d "$env:DATABASE_URL" --clean backup.dump`.
- **Escalation:** Contact the Truck Dede engineering team with: service name, error message from logs, `docker compose ps` output, and `verify_env.py` / `smoke_test.py` results.

---

**Related docs:** `docs/01-functional-requirements.md`, `docs/02-data-model.md`, `docs/03-architecture.md`, `docs/04-deployment.md`, `docs/05-usage-guide.md`, `docs/06-monitoring-kpis.md`, `docs/07-crm.md`. Template: `.env.example`.
