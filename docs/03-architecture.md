# Truck Dede - Architecture

Related: [01-functional-requirements.md](01-functional-requirements.md),
[02-data-model.md](02-data-model.md), [04-deployment.md](04-deployment.md),
[06-monitoring-kpis.md](06-monitoring-kpis.md). Schema: [../db/init.sql](../db/init.sql).

---

## 1. Overview

Truck Dede is a WhatsApp chatbot + backend for a truck/vehicle marketplace. Users chat with
the bot on WhatsApp; a FastAPI **whatsapp-gateway** service receives Meta WhatsApp Cloud API
webhooks and forwards messages to **Rasa 3.x OSS** over its REST API. Rasa handles NLU and
dialogue; its custom actions call out to microservices over plain REST:

- **image-service** (:8001) - selects/returns truck photos, captions, prices (`/select_image`).
- **mcp-server** (:8002) - Model Context Protocol server exposing tools (`get_vehicle_info`,
  `get_vehicle_photos`, `submit_seller_request`, `join_transport_group`, `get_location`)
  **plus a REST mirror** so Rasa (which cannot speak MCP natively) can call the same tools.
- **llm-service** (:8000) - text generation backend. `LLM_BACKEND=stub` (default, deterministic,
  no GPU needed) or `LLM_BACKEND=vllm` pointing at a vLLM server running
  `nvidia/Nemotron-4-3B-Instruct` 4-bit under the compose `gpu` profile.
- **rag-service** (:8004) - retrieval-augmented Q&A: sentence-transformers
  (`all-MiniLM-L6-v2`) embeddings + FAISS index + Haystack pipeline, answering questions about
  the truck catalog.
- **whatsapp-gateway** (:8003) - Meta Cloud API webhook ingress/egress, signature verification,
  template-message fallback for the 24h window.
- **rasa** (:5005) - NLU + dialogue management (Rasa OSS 3.6).
- **Celery worker + beat** - scheduled follow-ups; broker and result backend are PostgreSQL
  via SQLAlchemy (no Redis).
- **PostgreSQL 16** - single source of truth for all domain data + Celery broker.
- **Metabase** - KPI dashboards reading PostgreSQL directly.
- **PostHog Cloud** - product analytics (no-op when `POSTHOG_API_KEY` is unset).
- **Prometheus + Grafana** - metrics and the provisioned `truckdede-kpis` dashboard.

Capacity target: 10,000 inbound replies/month (~0.004 rps average), with headroom for 10 rps
bursts. Primary host: Render.com free tier (Fly.io documented alternative).

---

## 2. Architecture Diagram

```mermaid
flowchart TB
    U((WhatsApp User))

    subgraph Meta["Meta Platform"]
        WA[WhatsApp Cloud API]
    end

    subgraph App["Truck Dede Services (FastAPI unless noted)"]
        GW["whatsapp-gateway :8003"]
        RASA["Rasa OSS 3.6 :5005"]
        ACT["Rasa custom actions"]
        IMG["image-service :8001"]
        MCP["mcp-server :8002 (MCP + REST mirror)"]
        LLM["llm-service :8000 (stub | vllm)"]
        RAG["rag-service :8004 (FAISS + Haystack)"]
        CELERY["Celery worker + beat (follow-ups)"]
    end

    subgraph Data["Data & Scheduling"]
        PG[("PostgreSQL 16<br/>domain data + Celery broker")]
        FAISS[("FAISS index<br/>FAISS_INDEX_PATH")]
    end

    subgraph Ops["Ops & Analytics"]
        PROM[Prometheus]
        GRAF[Grafana<br/>truckdede-kpis]
        META[Metabase]
        PH[PostHog Cloud]
        VLLM["vLLM (gpu profile)<br/>Nemotron-4-3B 4-bit"]
    end

    U -->|send message| WA
    WA -->|webhook POST<br/>X-Hub-Signature-256| GW
    GW -->|REST /webhooks/rest/webhook<br/>RASA_URL| RASA
    RASA <--> ACT
    ACT -->|/select_image| IMG
    ACT -->|REST mirror of MCP tools| MCP
    ACT -->|/generate| LLM
    ACT -->|/query| RAG
    LLM -.->|LLM_BACKEND=vllm<br/>VLLM_BASE_URL| VLLM
    RAG --> FAISS
    MCP --> PG
    IMG --> PG
    RASA --> PG
    GW --> PG
    CELERY <-->|SQLAlchemy broker| PG
    CELERY -->|send via gateway/client| GW
    META --> PG
    PROM --> GW & RASA & IMG & MCP & LLM & RAG
    PROM --> GRAF
```

---

## 3. Service Table

| Name | Port | Tech | Responsibility | Dockerfile |
|---|---|---|---|---|
| whatsapp-gateway | 8003 | FastAPI | Meta webhook in/out, `hub.verify_token` + `X-Hub-Signature-256` checks, 24h-window template fallback, forwards to Rasa | `rasa/Dockerfile.whatsapp-gateway` |
| rasa | 5005 | Rasa OSS 3.6 (pinned) | NLU, dialogue policies, custom action server host | `rasa/Dockerfile` |
| image-service | 8001 | FastAPI | `POST /select_image` - pick photos/captions/prices for a vehicle | `image-service/Dockerfile` |
| mcp-server | 8002 | FastAPI + MCP SDK | MCP tools + REST mirror: `get_vehicle_info`, `get_vehicle_photos`, `submit_seller_request`, `join_transport_group`, `get_location` | `mcp-server/Dockerfile` |
| llm-service | 8000 | FastAPI | `POST /generate`; `LLM_BACKEND=stub` (default) or `vllm` via `VLLM_BASE_URL`/`VLLM_MODEL` | `llm-service/Dockerfile` |
| rag-service | 8004 | FastAPI + Haystack + FAISS + sentence-transformers | Ingest catalog docs, retrieve + answer (`EMBEDDING_MODEL`, `FAISS_INDEX_PATH`, `RAG_BACKEND`) | `rag/Dockerfile` |
| celery-worker / celery-beat | - | Celery + SQLAlchemy broker | `scan_follow_ups` every 15 min; send due follow-ups; retry bookkeeping | `scheduler/Dockerfile` |
| postgres | 5432 | PostgreSQL 16 | Domain data + Celery broker; seeded by `db/init.sql` | official image |
| metabase | 3000 | Metabase | KPI dashboards over PostgreSQL | official image |
| prometheus / grafana | 9090 / 3001 | Prometheus, Grafana | Metrics scrape + `truckdede-kpis` dashboard | official images |
| vllm | 8000 (internal, gpu profile only) | vLLM | Serves `nvidia/Nemotron-4-3B-Instruct` 4-bit; only under compose `gpu` profile | `llm-service/Dockerfile.vllm` |

Service directories and Dockerfiles live at the repo root (`rasa/`, `image-service/`,
`mcp-server/`, `llm-service/`, `rag/`, `scheduler/`) and are referenced by
`docker-compose.yml` and `render.yaml` with those exact paths.

---
## 4. Key Sequence Flows

### 4a. Inbound WhatsApp message -> reply

```mermaid
sequenceDiagram
    autonumber
    participant U as WhatsApp User
    participant M as Meta Cloud API
    participant G as whatsapp-gateway :8003
    participant R as Rasa :5005
    participant A as Custom Actions
    participant S as image/mcp/rag/llm services
    participant DB as PostgreSQL

    U->>M: sends message
    M->>G: POST /webhooks/whatsapp (X-Hub-Signature-256)
    G->>G: verify signature (WHATSAPP_APP_SECRET) + dedupe
    G->>DB: upsert conversations row, insert message_events (in)
    G->>DB: insert kpi_events (reply)
    G->>R: POST {RASA_URL}/webhooks/rest/webhook {sender, message}
    R->>A: run custom action (e.g. action_browse_trucks)
    A->>S: REST calls (/select_image, MCP mirror, /query, /generate)
    S->>DB: read vehicles / photos / locations (via MCP or direct)
    S-->>A: photos / answers / tool results
    A-->>R: action responses (attachments, custom JSON)
    R-->>G: bot replies
    G->>M: POST messages (WHATSAPP_TOKEN, WHATSAPP_PHONE_NUMBER_ID)
    G->>DB: insert message_events (out), update conversations.state
    M->>U: delivered
```

Latency notes: at 0.004 rps average this path is I/O bound, not compute bound. Rasa cold
starts on Render free tier can add up to ~60s after idle (see NFR-02).

### 4b. RAG question flow

```mermaid
sequenceDiagram
    autonumber
    participant A as Rasa Action
    participant RAG as rag-service :8004
    participant F as FAISS index
    participant L as llm-service :8000
    participant V as vLLM (optional)

    A->>RAG: POST /query {question, top_k}
    RAG->>RAG: embed question (EMBEDDING_MODEL, all-MiniLM-L6-v2)
    RAG->>F: vector search (FAISS_INDEX_PATH)
    F-->>RAG: top-k catalog chunks (Haystack retriever)
    RAG->>L: POST /generate {prompt: question + context}
    alt LLM_BACKEND=stub
        L-->>RAG: deterministic templated answer
    else LLM_BACKEND=vllm
        L->>V: OpenAI-compatible chat completions (VLLM_BASE_URL, VLLM_MODEL)
        V-->>L: generated tokens
        L-->>RAG: generated answer
    end
    RAG-->>A: answer + source references
```

Re-ingest is guarded by `INGEST_TOKEN` (see [05-usage-guide.md](05-usage-guide.md)).

### 4c. Follow-up cycle

```mermaid
sequenceDiagram
    autonumber
    participant B as Celery beat
    participant W as Celery worker
    participant DB as PostgreSQL (SQLAlchemy broker)
    participant G as whatsapp-gateway
    participant M as Meta Cloud API
    participant U as User

    loop every 15 minutes
        B->>DB: SELECT * FROM follow_ups WHERE status='pending' AND scheduled_at <= now()
        B->>W: enqueue send_follow_up task (via PG broker)
    end
    W->>DB: lock row, attempts += 1
    W->>G: request send (free-form if last inbound < 24h, else approved template)
    G->>M: POST message / template message
    M->>U: delivered
    W->>DB: status = sent|done, sent_at = now(), insert kpi_events (followup_sent)
    Note over W,DB: failure -> last_error set, retried up to 3 attempts
```

---

## 5. Key Decisions and Rationale

| Decision | Rationale |
|---|---|
| **Render.com as primary free-tier host** | Free web services, free Postgres (with expiry caveat), deploy hooks for CI, Blueprint (`render.yaml`) support. Fly.io documented as alternative (pay-as-you-go billing now). See [04-deployment.md](04-deployment.md). |
| **Stub-LLM fallback (`LLM_BACKEND=stub` default)** | Free tiers have no GPU. vLLM serving Nemotron-4-3B-Instruct 4-bit only runs under the compose `gpu` profile; everything else (dialogue, extraction, RAG answers) must work deterministically without an LLM. |
| **SQLAlchemy Celery broker on PostgreSQL (no Redis)** | One fewer stateful service to run/pay for on free tiers; Postgres is already required. Throughput needs (~1 task/15min) are trivial for PG. |
| **MCP REST mirror for Rasa actions** | Rasa cannot speak MCP natively; the mcp-server exposes the same tools over plain REST so Rasa custom actions and MCP clients share one implementation. |
| **WhatsApp via gateway + REST instead of a Rasa channel** | A custom FastAPI gateway gives full control over webhook security (`hub.verify_token`, `X-Hub-Signature-256`), the 24h-window template fallback, and deployment on Render (Rasa channel packages are awkward on free tiers); Rasa consumes a simple REST webhook. |
| **Rasa OSS 3.6 pinned** | Rasa Pro is commercial; OSS 3.6 is the last stable 3.x line and matches the REST API used by the gateway. Pin exactly (`rasa==3.6.*`) to avoid breaking NLU/policy changes. |
| **PostHog no-op without API key** | Analytics must never block the message path; `POSTHOG_API_KEY` unset => silent no-op sink. |
| **FAISS + sentence-transformers + Haystack** | Local, free, CPU-friendly retrieval for a small catalog; `RAG_BACKEND` allows swapping implementations later. |
