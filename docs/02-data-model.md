# Truck Dede - Data Model

Canonical PostgreSQL 16 schema. Implemented in [../db/init.sql](../db/init.sql) (auto-mounted into
`/docker-entrypoint-initdb.d/init.sql` for fresh volumes; re-runnable with `psql -f`).
All services connect via `DATABASE_URL`.

Related: [01-functional-requirements.md](01-functional-requirements.md),
[03-architecture.md](03-architecture.md), [06-monitoring-kpis.md](06-monitoring-kpis.md).

---

## 1. Entity-Relationship Diagram

```mermaid
erDiagram
    sellers ||--o{ vehicles : "lists (seller_id)"
    vehicles ||--o{ vehicle_photos : "has photos"
    vehicles ||--o{ user_locations : "pinned at"
    conversations ||--o{ message_events : "logs"
    conversations ||--o{ follow_ups : "schedules"
    conversations ||--o{ kpi_events : "emits"

    sellers {
        UUID id PK "gen_random_uuid()"
        VARCHAR_160 name "NOT NULL"
        VARCHAR_32 phone_whatsapp UK "UNIQUE, nullable"
        VARCHAR_160 location
        TEXT notes
        VARCHAR_20 status "pending|approved|rejected, default pending"
        TIMESTAMPTZ created_at
    }
    vehicles {
        UUID id PK
        VARCHAR_80 make "NOT NULL"
        VARCHAR_120 model "NOT NULL"
        INT year "NOT NULL"
        NUMERIC_12_2 price_usd "NOT NULL default 0"
        INT mileage_km
        VARCHAR_20 condition "new|used, default used"
        VARCHAR_20 transmission
        VARCHAR_20 fuel
        VARCHAR_160 location
        TEXT description
        VARCHAR_20 status "available|reserved|sold, default available"
        UUID seller_id FK "nullable -> sellers.id"
        TIMESTAMPTZ created_at
        TIMESTAMPTZ updated_at
    }
    vehicle_photos {
        UUID id PK
        UUID vehicle_id FK "NOT NULL -> vehicles.id ON DELETE CASCADE"
        TEXT url "NOT NULL"
        TEXT caption
        NUMERIC_12_2 price_usd "NULL = inherit vehicle price"
        INT sort_order "default 0"
        BOOLEAN is_primary "default false"
        TIMESTAMPTZ created_at
    }
    seller_requests {
        UUID id PK
        VARCHAR_32 phone_whatsapp
        VARCHAR_160 seller_name
        VARCHAR_80 vehicle_make
        VARCHAR_120 vehicle_model
        INT vehicle_year
        NUMERIC_12_2 price_expectation
        JSONB photos "array of photo URLs"
        VARCHAR_160 location
        TEXT notes
        VARCHAR_20 status "new|contacted|closed, default new"
        TIMESTAMPTZ created_at
    }
    transport_group_members {
        UUID id PK
        VARCHAR_32 phone_whatsapp "NOT NULL"
        VARCHAR_160 name
        VARCHAR_160 location
        BOOLEAN active "NOT NULL default true"
        TIMESTAMPTZ joined_at "default now()"
    }
    user_locations {
        UUID id PK
        VARCHAR_32 phone_whatsapp
        UUID vehicle_id FK "nullable -> vehicles.id"
        DOUBLE_PRECISION lat
        DOUBLE_PRECISION lng
        VARCHAR_255 address
        VARCHAR_40 source "default whatsapp"
        TIMESTAMPTZ created_at
    }
    conversations {
        UUID id PK
        VARCHAR_32 phone_whatsapp UK "UNIQUE NOT NULL"
        JSONB state "NOT NULL default {}"
        VARCHAR_80 last_intent
        TIMESTAMPTZ created_at
        TIMESTAMPTZ updated_at
    }
    message_events {
        BIGSERIAL id PK
        UUID conversation_id FK "nullable -> conversations.id"
        VARCHAR_4 direction "in|out"
        VARCHAR_20 channel "default whatsapp"
        VARCHAR_80 intent
        TEXT text
        JSONB payload
        TIMESTAMPTZ created_at
    }
    follow_ups {
        UUID id PK
        UUID conversation_id FK "nullable -> conversations.id"
        VARCHAR_32 phone_whatsapp
        VARCHAR_40 template
        TIMESTAMPTZ scheduled_at
        VARCHAR_20 status "pending|sent|cancelled|done, default pending"
        INT attempts "NOT NULL default 0"
        TEXT last_error
        TIMESTAMPTZ created_at
        TIMESTAMPTZ sent_at
    }
    kpi_events {
        BIGSERIAL id PK
        VARCHAR_40 event_type "reply|photo_sent|seller_request|group_join|followup_sent"
        UUID conversation_id "soft ref, no FK"
        VARCHAR_32 phone_whatsapp
        JSONB metadata
        TIMESTAMPTZ created_at
    }
```

Notes:
- `gen_random_uuid()` is built into PostgreSQL 13+; no extensions are installed.
- `kpi_events.conversation_id` is intentionally a soft reference (no FK) so analytics writes
  never block on conversation lifecycle.
- Indexes cover all FK columns, `phone_whatsapp` lookups, status columns,
  `follow_ups.scheduled_at` (Celery scan), and `kpi_events(created_at, event_type)`.

---

## 2. Table Reference

### 2.1 `sellers`
Approved or pending vehicle sellers. `phone_whatsapp` is unique; `status` gates whether a
seller's vehicles may be published.

| Column | Type | Notes |
|---|---|---|
| id | UUID PK | `gen_random_uuid()` |
| name | VARCHAR(160) | NOT NULL |
| phone_whatsapp | VARCHAR(32) | UNIQUE, nullable |
| location | VARCHAR(160) | |
| notes | TEXT | |
| status | VARCHAR(20) | `pending` / `approved` / `rejected`, default `pending` |
| created_at | TIMESTAMPTZ | default `now()` |

### 2.2 `vehicles`
Marketplace inventory. `price_usd` is the headline price; individual photos may override it.

| Column | Type | Notes |
|---|---|---|
| id | UUID PK | |
| make | VARCHAR(80) | NOT NULL |
| model | VARCHAR(120) | NOT NULL |
| year | INT | NOT NULL |
| price_usd | NUMERIC(12,2) | NOT NULL, default 0 |
| mileage_km | INT | nullable |
| condition | VARCHAR(20) | `new` / `used`, default `used` |
| transmission | VARCHAR(20) | e.g. `manual`, `automated manual` |
| fuel | VARCHAR(20) | e.g. `diesel`, `petrol`, `electric` |
| location | VARCHAR(160) | city/country level |
| description | TEXT | |
| status | VARCHAR(20) | `available` / `reserved` / `sold`, default `available` |
| seller_id | UUID FK -> sellers.id | nullable |
| created_at / updated_at | TIMESTAMPTZ | default `now()` |

### 2.3 `vehicle_photos`
Photo gallery per vehicle. `url` points at object storage or any public URL (seeds use
`https://picsum.photos/seed/...`). `price_usd` overrides the vehicle price when set;
`is_primary` marks the lead image; `sort_order` controls display order.
Deleting a vehicle cascades to its photos.

### 2.4 `seller_requests`
Inbound "I want to sell" requests captured by the bot. `photos` is a JSONB array of URLs.
Status pipeline: `new` -> `contacted` -> `closed` (see state machine below).

### 2.5 `transport_group_members`
Users who joined the transport group. `active` allows soft removal without losing history.

### 2.6 `user_locations`
Locations shared by users (WhatsApp live location or text), optionally pinned to a vehicle.
`source` defaults to `whatsapp`; `manual` is used for admin-entered rows.

### 2.7 `conversations`
One row per WhatsApp conversation, keyed by the unique `phone_whatsapp`. `state` holds the
dialogue state (see section 4). `last_intent` caches the most recent NLU intent.

### 2.8 `message_events`
Append-only audit log of every inbound (`in`) and outbound (`out`) message. `payload` carries
raw provider data (message ids, media ids) when useful.

### 2.9 `follow_ups`
Scheduled outbound follow-ups consumed by Celery beat/worker. `template` selects the message
template; `scheduled_at` drives the 15-minute scan; `attempts` / `last_error` support retries.

### 2.10 `kpi_events`
Analytics event stream (see section 5). `metadata` is free-form JSONB per event type.
---

## 3. State Machines

### 3.1 `seller_requests.status`

```mermaid
stateDiagram-v2
    [*] --> new : bot creates row on seller request
    new --> contacted : admin/team reaches out to seller
    contacted --> closed : listed, rejected, or withdrawn
    closed --> [*]
```

Rules:
- Transitions are forward-only; `closed` is terminal.
- Every transition should be recorded by updating `status`; timestamps live in `created_at`
  (and, if needed, an admin-maintained `notes` field).

### 3.2 `follow_ups.status`

```mermaid
stateDiagram-v2
    [*] --> pending : scheduled (beat task or Rasa action)
    pending --> sent : delivered within 24h window (free-form)
    pending --> done : delivered via approved template outside window
    pending --> cancelled : user replied first / admin cancelled
    sent --> [*]
    done --> [*]
    cancelled --> [*]
```

Rules:
- The Celery scanner only selects rows with `status = 'pending'` and
  `scheduled_at <= now()` (index `idx_follow_ups_scheduled_at`).
- On send failure: `attempts += 1`, `last_error` set; row stays `pending` for retry up to
  3 attempts, then is skipped (or cancelled - see FR-07).
- `cancelled` rows are never retried.

### 3.3 `vehicles.status`

```mermaid
stateDiagram-v2
    [*] --> available : listing published
    available --> reserved : buyer hold / deposit
    reserved --> sold : deal completed
    reserved --> available : hold released
    sold --> [*]
```

Rules:
- Only `available` vehicles are shown to buyers by default (MCP tool `get_vehicle_info`).
- `reserved` / `sold` remain queryable for analytics and admin views.

---

## 4. `conversations.state` JSONB Shape

```json
{
  "stage": "welcome|menu|buyer|seller|group|location|followup",
  "collected": {
    "make": "Volvo",
    "model": "FH16",
    "budget_usd": 150000,
    "vehicle_make": "Volvo",
    "vehicle_model": "FM",
    "vehicle_year": 2017,
    "name": "John Mensah",
    "location": "Accra, Ghana"
  },
  "menu_context": null
}
```

- `stage` drives which Rasa stories/policies apply and which fields the bot still needs.
- `collected` is an open object: only the keys relevant to the current `stage` are present.
  Partial collection is expected and resumable across messages.
- `menu_context` is a free-form slot used by menu flows (e.g. `"sell"`, `"buy:volvo"`).
- Default value is `{}`; writers must merge, not replace (read-modify-write under the
  conversation row, or use `jsonb_set` / `||` operators).

---

## 5. KPI Event Catalog

Events are written to `kpi_events` (event_type) and mirrored to PostHog (event name).

| event_type | PostHog event name | Trigger | Properties (metadata JSONB) |
|---|---|---|---|
| `reply` | `reply_received` | Any inbound user message processed by the bot | `intent`, `direction` (`in`), `channel` |
| `photo_sent` | `photo_sent` | A photo batch is delivered to a buyer (FR-03) | `vehicle_id`, `count`, `make`, `model` |
| `seller_request` | `seller_request_submitted` | A `seller_requests` row is created (FR-04) | `seller_request_id`, `vehicle_make`, `vehicle_model` |
| `group_join` | `group_joined` | Transport-group member added/updated (FR-05) | `member_id`, `location` |
| `followup_sent` | `followup_sent` | Follow-up message delivered (FR-07) | `template`, `follow_up_id` |

Dashboards and SQL for these events: [06-monitoring-kpis.md](06-monitoring-kpis.md).