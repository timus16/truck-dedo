# Truck Dede - Functional Requirements Document (FRD)

Version: 1.0 | Status: Draft for implementation
Scope: WhatsApp chatbot + backend for a truck/vehicle marketplace.

Companion docs:
- [02-data-model.md](02-data-model.md) - canonical schema (implemented in [../db/init.sql](../db/init.sql))
- [03-architecture.md](03-architecture.md) - services and flows
- [06-monitoring-kpis.md](06-monitoring-kpis.md) - KPI catalog and dashboards

---

## 1. Personas

| Persona | Description | Primary goals |
|---|---|---|
| **Buyer** | Individual or fleet manager looking to purchase a truck | Browse listings with photos, captions, prices, locations; ask questions; request photos; get follow-ups |
| **Seller** | Owner/dealer wanting to list a vehicle | Submit a vehicle-listing request with details and photos; track status (`new` -> `contacted` -> `closed`) |
| **Transport-group member** | Driver or transporter who wants load/vehicle coordination | Join the transport group with name + location; receive group updates |
| **Admin** | Operator of the marketplace | Review seller requests, approve sellers, manage inventory, run KPI dashboards, trigger follow-ups |

---

## 2. Functional Requirements

### FR-01 Welcome flow

The bot greets every new or returning conversation and offers the main menu.

**Acceptance criteria**
- Given any first inbound WhatsApp message, when the gateway forwards it to Rasa, then the bot replies with a greeting that lists the four menu options within 5 seconds.
- Given a returning user (row exists in `conversations`), when they message again, then the bot still greets and shows the menu (state is loaded from `conversations.state`).
- Every inbound and outbound message is written to `message_events` (`direction` = `in`/`out`) and linked to the user's `conversations` row.
- A `reply` KPI event is recorded for each inbound user message.

### FR-02 Main menu

**Menu options**

| Option | Action |
|---|---|
| `1` | Buy - browse trucks |
| `2` | Sell - submit a vehicle-listing request |
| `3` | Join transport group |
| `4` | Share / look up location |
| anything else | Fall back to "other" handling (Rasa `nlu_fallback` / `chitchat`) |

**Acceptance criteria**
- Given the user replies `1`/`2`/`3`/`4` (also accepted as words: "buy", "sell", "group", "location"), when the message is received, then the corresponding flow starts and `conversations.state` is updated to the matching `stage` (`buyer`, `seller`, `group`, `location`).
- Given free text that matches no menu option, then the bot replies with a helpful fallback message and re-offers the menu; the intent is logged as `other` or the NLU fallback intent.
- Menu selections persist across messages until the user completes or abandons the flow.

### FR-03 Buyer: browse trucks and photo requests

**Acceptance criteria**
- Given the user asks to see trucks (option `1` or "show trucks"), when the request is handled, then the bot queries available vehicles (via MCP tool `get_vehicle_info` / REST mirror) and replies with make, model, year, price, and location for each match (max ~5 per reply to stay chat-friendly).
- Given the user asks for photos of a specific truck, when handled, then the bot calls image-service `POST /select_image` (or MCP `get_vehicle_photos`), receives the photo URLs, captions, and prices, and sends each photo with its caption and price as a WhatsApp message.
- If `vehicle_photos.price_usd` is set for a photo, that price overrides `vehicles.price_usd` in the reply.
- Given no matching vehicles, then the bot says so and offers to notify the user when stock arrives (schedules a follow-up, see FR-07).
- A `photo_sent` KPI event is recorded per photo batch sent, with `vehicle_id` and photo count in metadata.

### FR-04 Seller: vehicle-listing requests

**Acceptance criteria**
- Given the user picks option `2`, then the bot collects: seller name, vehicle make, model, year, expected price, location, and optional photos (WhatsApp media URLs or free-text).
- Collection is resumable: partial answers are stored in `conversations.state.collected`; if the user sends everything in one message, all fields are extracted at once (LLM stub may be used for extraction; deterministic regex fallback must work without an LLM).
- On completion, a row is inserted into `seller_requests` with `status = 'new'`, and the user receives a confirmation containing the request reference.
- A `seller_request` KPI event is recorded.
- Pipeline: admins move requests `new` -> `contacted` (when the team reaches out) -> `closed` (listed, rejected, or withdrawn). The bot answers "status of my request" queries by looking up `seller_requests` by phone number.
- A follow-up is scheduled ~24h after submission (FR-07).

### FR-05 Transport group

**Acceptance criteria**
- Given the user picks option `3`, then the bot collects `name` and `location` and inserts a row into `transport_group_members` (`active = true`).
- The user receives a confirmation message including the current number of active members (`SELECT count(*) ... WHERE active = true`).
- Re-joining with the same phone number updates the existing row instead of creating duplicates (upsert on `phone_whatsapp`).
- A `group_join` KPI event is recorded.

### FR-06 Location: share and lookup

**Acceptance criteria**
- Given the user shares a WhatsApp live location (or sends lat/lng as text), when received, then a row is inserted into `user_locations` with `lat`, `lng`, `source = 'whatsapp'`, linked to the user's phone number, and optionally to a `vehicle_id` if the conversation was about a specific truck.
- Given the user asks "where is truck X?", then the bot looks up `user_locations` joined to `vehicles` (or the vehicle's `location` column) and replies with the address/coordinates.
- Given a user asks for trucks near them, then the bot filters vehicles by matching `vehicles.location` against the user's most recent `user_locations` row (city-level match is sufficient).
- The MCP tool `get_location` and its REST mirror expose the same capability to Rasa.

### FR-07 Follow-ups

**Acceptance criteria**
- A follow-up is scheduled automatically:
  - ~24h after a photo request with no subsequent purchase question (template `photo_request_followup`);
  - ~24h after a seller request is submitted (template `seller_request_followup`);
  - optionally after group join / location share (templates `group_join_followup`, `location_followup`).
- Follow-ups are rows in `follow_ups` with `status = 'pending'` and a `scheduled_at` timestamp; a Celery beat task scans every 15 minutes and sends due rows via the WhatsApp client, then marks them `sent` (or `done`) and records a `followup_sent` KPI event.
- **Cancel on reply:** when the user replies within an active conversation, all `pending` follow-ups for that `phone_whatsapp` are set to `cancelled`.
- **Retry limits:** a failed send increments `attempts` and records `last_error`; after 3 attempts the row is left `pending` but skipped by the scanner until manual intervention (or marked `cancelled` - implementation choice, documented in code).
- **WhatsApp 24-hour window constraint:** WhatsApp Cloud API only allows free-form messages within 24 hours of the user's last message. Follow-ups scheduled *outside* that window MUST be sent as approved template messages (Meta business-initiated conversation). The gateway must check the age of the last inbound message and switch to the template path when the window has expired. Template names/content must be pre-approved in Meta Business Manager.
- Scheduling is handled with Celery + SQLAlchemy broker on PostgreSQL (no Redis); see [03-architecture.md](03-architecture.md).

### FR-08 KPI tracking

**Acceptance criteria**
- Every event in the catalog below is written to `kpi_events` and mirrored to PostHog (when `POSTHOG_API_KEY` is set; no-op otherwise):

| event_type | PostHog event | Trigger |
|---|---|---|
| `reply` | `reply_received` | Any inbound user message |
| `photo_sent` | `photo_sent` | Photo batch delivered to a buyer |
| `seller_request` | `seller_request_submitted` | `seller_requests` row created |
| `group_join` | `group_joined` | Transport-group member added/updated |
| `followup_sent` | `followup_sent` | Follow-up message delivered |

- Full catalog with properties: [06-monitoring-kpis.md](06-monitoring-kpis.md) and [02-data-model.md](02-data-model.md).

### FR-09 Admin operations

**Acceptance criteria**
- Admins can list/update `seller_requests` status via SQL or an admin tool; the bot reflects changes to users who ask.
- Admins can approve/reject sellers (`sellers.status`); approved sellers' vehicles can be linked via `vehicles.seller_id`.
- Follow-ups can be triggered manually (Celery call) and inspected via Metabase dashboards.
- Inventory changes (add/edit/retire vehicles, `status` in `available`/`reserved`/`sold`) are made directly in PostgreSQL or via future admin endpoints; the bot always reads live data.

---

## 3. Non-Functional Requirements

### NFR-01 Capacity

- Target: **10,000 inbound replies/month** (~0.004 requests/second average).
- The system must tolerate short bursts of up to **10 rps** without queue collapse (Celery handles async work; web services are stateless).
- See load-testing notes in [06-monitoring-kpis.md](06-monitoring-kpis.md).

### NFR-02 Free-tier constraints

- **No GPU:** vLLM (Nemotron-4-3B-Instruct 4-bit) runs only under the compose `gpu` profile. Default deployment uses `LLM_BACKEND=stub` (deterministic responses); switching to `vllm` requires `VLLM_BASE_URL`/`VLLM_MODEL`.
- **Render free web services spin down** after inactivity; first request after idle incurs a cold start (up to ~60s). Acceptable at 0.004 rps average; document in [04-deployment.md](04-deployment.md).
- **Free Postgres expires** (Render free Postgres: 30-day expiry / 1GB limit). Data export procedure documented in [04-deployment.md](04-deployment.md).
- **Celery worker/beat are not free on Render**; run them on a small VPS or locally, or upgrade. Render cron jobs are paid.

### NFR-03 WhatsApp Cloud API constraints

- **24-hour customer service window:** free-form replies only within 24h of the user's last message. Outside the window, only approved **template messages** may be sent (see FR-07).
- Webhook security: GET verification via `WHATSAPP_VERIFY_TOKEN` (`hub.verify_token`), and every POST must be validated against `X-Hub-Signature-256` using `WHATSAPP_APP_SECRET` (HMAC-SHA256, constant-time compare).
- Graph API version pinned via `WHATSAPP_GRAPH_VERSION`; token via `WHATSAPP_TOKEN`; target number via `WHATSAPP_PHONE_NUMBER_ID`.

### NFR-04 Security

- `SECRET_KEY` signs/encrypts any session material; never committed (`.env` only).
- Signature verification (NFR-03) on all inbound webhooks; reject 403 on mismatch.
- `INGEST_TOKEN` guards the RAG re-ingest endpoint.
- No secrets in logs; `LOG_LEVEL` controls verbosity.
- SQL access is parameterized (SQLAlchemy); no string-built queries.

### NFR-05 Observability

- Every service exposes `/health` (and `/metrics` where Prometheus scrapes).
- Structured logs with request IDs; `LOG_LEVEL` env var (`DEBUG`/`INFO`/`WARNING`).
- Prometheus + Grafana dashboards (uid `truckdede-kpis`); Metabase KPI dashboards; PostHog funnels. Details: [06-monitoring-kpis.md](06-monitoring-kpis.md).
- Follow-up backlog and error rate are alertable metrics.