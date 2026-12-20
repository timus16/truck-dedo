# Truck Dede - Usage Guide

Related: [01-functional-requirements.md](01-functional-requirements.md) (requirements),
[02-data-model.md](02-data-model.md) (schema), [06-monitoring-kpis.md](06-monitoring-kpis.md)
(KPI queries). Environment variables: [04-deployment.md](04-deployment.md) section 3.

---

## 1. Conversation Scripts (buyer/seller/group/location/follow-up)

Below, **User** = WhatsApp message, **Bot** = expected reply. Message flows assume
`LLM_BACKEND=stub` unless noted; with `vllm`, phrasing may vary but behavior matches.

### 1.1 Welcome and main menu

> **User:** Hi
>
> **Bot:** Welcome to Truck Dede! Reply **1** to buy, **2** to sell, **3** to join the
> transport group, **4** to share your location.

Any first message (or "menu", "start") produces this. The conversation row is created in
`conversations` and a `reply` KPI event is recorded.

### 1.2 Buyer flow

> **User:** 1
>
> **Bot:** Great! Tell me the make and model you are looking for, or say "show trucks".

> **User:** show trucks
>
> **Bot:** Available trucks:
> 1. Volvo FH16 2021 - $145,000 - Rotterdam, NL
> 2. Mercedes-Benz Actros 2020 - $120,000 - Antwerp, BE
> 3. Scania R500 2019 - $98,000 - Hamburg, DE
> ... (max ~5 per reply)

> **User:** tell me about the Volvo FH16
>
> **Bot:** Volvo FH16 2021, $145,000, 320,000 km, automated manual, diesel, Rotterdam NL.
> Flagship FH16 750, full service history...

> **User:** send me photos
>
> **Bot:** [photo 1] Volvo FH16 front view - $145,000
> [photo 2] FH16 cabin interior
> [photo 3] FH16 engine bay
> Want to reserve or ask more questions?

Photos come from image-service `POST /select_image` (captions + prices; a photo's
`price_usd` overrides the vehicle price when set). A `photo_sent` KPI event fires, and a
follow-up is scheduled ~24h later (section 1.5).

> **User:** what is the mileage?
>
> **Bot:** The Volvo FH16 2021 has done 320,000 km and comes with full service history.

(Factual Q&A may be routed through rag-service -> llm-service; with the stub backend answers
are templated from catalog fields.)

### 1.3 Seller flow

> **User:** 2
>
> **Bot:** Sure! Please share your name, the truck make/model/year, your location, and photos
> if you have them.

> **User:** John Mensah, Volvo FM 2017, Accra, expecting $45,000
>
> **Bot:** Thanks John! Your listing request is saved (ref d4000000...). Our team will
> contact you shortly.

A `seller_requests` row is created with `status = 'new'`, a `seller_request` KPI event fires,
and a follow-up is scheduled ~24h later. Photos sent as WhatsApp media are attached to the
request's `photos` JSONB array.

> **User:** what is the status of my request?
>
> **Bot:** Your request (Volvo FM 2017) is currently: **new** / **contacted** / **closed**.

### 1.4 Transport group flow

> **User:** 3
>
> **Bot:** Welcome to the transport group! What is your name and location?

> **User:** Kwame Boateng, Accra
>
> **Bot:** You are in! The transport group now has **4** active members. We will share load
> and vehicle updates here.

Inserts/updates `transport_group_members`, fires `group_join`.

### 1.5 Location flow and follow-ups

> **User:** 4
>
> **Bot:** Share your location (use the WhatsApp attachment -> Location, or send lat,lng).

> **User:** [shares live location]
>
> **Bot:** Location received and saved. Thanks!

> **User:** where is the Scania R500?
>
> **Bot:** The Scania R500 2019 is located in Hamburg, Germany (Hafencity).

**Follow-ups** (automatic): ~24h after a photo request or seller request, if the user has not
replied, the bot sends a template follow-up ("Just checking in about the Volvo FH16...").
Replying to the bot cancels pending follow-ups for that number. Outside WhatsApp's 24-hour
customer service window, follow-ups are sent as pre-approved template messages.

### 1.6 Other / fallback

> **User:** do you deliver to Ghana?
>
> **Bot:** We can arrange transport through our transport group. Would you like to join?

Unmatched input triggers the NLU fallback; the intent is logged as `other`.

---

## 2. Admin Guide

### 2.1 Manual follow-up trigger

Trigger the follow-up scan immediately (instead of waiting for the 15-minute beat tick):

```bash
# from a machine with DATABASE_URL set (VPS or local against prod DB)
celery -A scheduler.celery_app call scheduler.tasks.scan_follow_ups
# or enqueue a single follow-up by id:
celery -A scheduler.celery_app call scheduler.tasks.scan_follow_ups
```

Inspect the queue:

```sql
SELECT status, count(*) FROM follow_ups GROUP BY status;
SELECT * FROM follow_ups WHERE status = 'pending' ORDER BY scheduled_at;
```

### 2.2 RAG re-ingest

After catalog changes (new vehicles/photos), rebuild the FAISS index:

```bash
curl -X POST "$RAG_SERVICE_URL/ingest" -H "X-Ingest-Token: $INGEST_TOKEN"
# or rebuild locally from the repo (reads DATABASE_URL, writes FAISS_INDEX_PATH):
python -m rag.ingest
# or via compose:
make ingest
```

`INGEST_TOKEN` is required; requests without it are rejected (401/403).

### 2.3 KPI queries

Quick SQL (psql or Metabase - full dashboard SQL in
[06-monitoring-kpis.md](06-monitoring-kpis.md)):

```bash
psql "$DATABASE_URL" -c "SELECT event_type, count(*) FROM kpi_events WHERE created_at > now() - interval '7 days' GROUP BY event_type;"
```

### 2.4 Seller pipeline management

```sql
-- list new requests
SELECT id, seller_name, vehicle_make, vehicle_model, created_at
FROM seller_requests WHERE status = 'new' ORDER BY created_at;

-- mark contacted / closed
UPDATE seller_requests SET status = 'contacted' WHERE id = '<uuid>';
UPDATE seller_requests SET status = 'closed'    WHERE id = '<uuid>';

-- approve a seller
UPDATE sellers SET status = 'approved' WHERE phone_whatsapp = '+1555...';
```

### 2.5 Scripts

| Script | Purpose |
|---|---|
| `scripts/verify_env.py` | Checks that all required env vars are set and services answer `/health`; exits non-zero on failure. Run after every deploy. |
| `scripts/smoke_test.py` | Pings `/health` on all five FastAPI services (gateway, image, mcp, llm, rag) and prints a PASS/FAIL table; exits non-zero on any failure. |

Usage:

```powershell
python scripts/verify_env.py
python scripts/smoke_test.py --base-prefix http://localhost   # or http://<host> for remote stacks
```

(Exact flags are owned by the scripts' author; see the script docstrings.)

### 2.6 Database backup (free-tier Postgres)

```powershell
pg_dump "$env:DATABASE_URL" -Fc -f ("backup_" + (Get-Date -Format yyyyMMdd) + ".dump")
# restore:
pg_restore -d "$env:DATABASE_URL" --clean backup_YYYYMMDD.dump
```

Render free Postgres expires after 30 days - keep exports off-platform.