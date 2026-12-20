# Truck Dede - Monitoring and KPIs

Related: [02-data-model.md](02-data-model.md) (event catalog), [03-architecture.md](03-architecture.md)
(services), [04-deployment.md](04-deployment.md) (hosts). Seed events: [../db/init.sql](../db/init.sql).

---

## 1. Prometheus + Grafana

### 1.1 Targets

Prometheus (compose service, port 9090) scrapes every service's `/metrics` endpoint:

| Job / target | Endpoint |
|---|---|
| whatsapp-gateway | `whatsapp-gateway:8003/metrics` |
| rasa | `rasa:5005/metrics` (or webhook stats endpoint) |
| image-service | `image-service:8001/metrics` |
| mcp-server | `mcp-server:8002/metrics` |
| llm-service | `llm-service:8000/metrics` |
| rag-service | `rag-service:8004/metrics` |
| postgres-exporter (if enabled) | `postgres-exporter:9187/metrics` |
| celery (flower/prometheus export, if enabled) | worker metrics |

Verify at `http://localhost:9090/targets` - all should be `UP`.

### 1.2 Grafana provisioned dashboard

- Dashboard UID: **`truckdede-kpis`** (provisioned via compose volume; opens at
  `http://localhost:3001/d/truckdede-kpis`).
- Panels:
  1. **Request rate by service** - `sum(rate(http_requests_total[5m])) by (service)`.
  2. **p95 latency** - `histogram_quantile(0.95, sum(rate(http_request_duration_seconds_bucket[5m])) by (le, service))`.
  3. **Error rate** - `sum(rate(http_requests_total{status=~"5.."}[5m])) by (service)`.
  4. **Targets up** - `up` per job (stat panel, red when any target is down).

---

## 2. Metabase KPI SQL

Run in Metabase (native questions) or via `psql "$DATABASE_URL"`. Data source: `kpi_events`
and domain tables (see [02-data-model.md](02-data-model.md) section 5 for the event catalog).

### 2.1 Daily replies

```sql
SELECT date_trunc('day', created_at) AS day,
       count(*)                      AS replies
FROM kpi_events
WHERE event_type = 'reply'
GROUP BY 1
ORDER BY 1 DESC;
```

### 2.2 Conversion rate - seller funnel

```sql
-- seller_requests pipeline: new -> contacted -> closed
SELECT status, count(*) AS requests
FROM seller_requests
GROUP BY status
ORDER BY CASE status WHEN 'new' THEN 0 WHEN 'contacted' THEN 1 ELSE 2 END;

-- photo_sent -> seller_request conversion (per day)
SELECT date_trunc('day', p.created_at) AS day,
       count(DISTINCT p.phone_whatsapp) FILTER (WHERE p.event_type = 'photo_sent')      AS photo_users,
       count(DISTINCT s.phone_whatsapp) FILTER (WHERE s.event_type = 'seller_request')  AS seller_users
FROM kpi_events p
FULL JOIN kpi_events s
  ON s.event_type = 'seller_request'
 AND date_trunc('day', s.created_at) = date_trunc('day', p.created_at)
GROUP BY 1
ORDER BY 1 DESC;
```

Simplified funnel rate:

```sql
SELECT
  count(*) FILTER (WHERE event_type = 'photo_sent')     AS photos_sent,
  count(*) FILTER (WHERE event_type = 'seller_request') AS seller_requests,
  round(100.0 * count(*) FILTER (WHERE event_type = 'seller_request')
        / NULLIF(count(*) FILTER (WHERE event_type = 'photo_sent'), 0), 1) AS conversion_pct
FROM kpi_events
WHERE created_at > now() - interval '30 days';
```

### 2.3 Photo volume

```sql
SELECT date_trunc('day', created_at) AS day,
       count(*)                      AS photo_batches,
       coalesce(sum((metadata ->> 'count')::int), 0) AS photos
FROM kpi_events
WHERE event_type = 'photo_sent'
GROUP BY 1
ORDER BY 1 DESC;
```

### 2.4 Seller pipeline (counts by status)

```sql
SELECT r.status,
       count(*)                                   AS requests,
       count(*) FILTER (WHERE r.created_at > now() - interval '7 days') AS last_7d
FROM seller_requests r
GROUP BY r.status
ORDER BY r.status;
```

### 2.5 Follow-up health

```sql
SELECT template, status, count(*)
FROM follow_ups
GROUP BY template, status
ORDER BY template, status;

-- backlog: pending rows overdue by more than 1 hour
SELECT count(*) AS backlog
FROM follow_ups
WHERE status = 'pending' AND scheduled_at < now() - interval '1 hour';
```

---

## 3. Alerting Ideas

| Alert | Condition | Channel |
|---|---|---|
| 5xx rate | `rate(http_requests_total{status=~"5.."}[5m]) > 0.05` for 10 min | Grafana alert -> email/Slack |
| Target down | `up == 0` for any service for 5 min | Grafana alert |
| Follow-up backlog | `follow_ups` pending overdue > 1h count > 10 (Metabase/psql cron check) | email |
| Celery stalled | no `followup_sent` kpi_event for 24h while pending rows exist | email |
| Webhook signature failures | gateway log metric `webhook_signature_failures_total` rising | log-based alert |
| Cold-start latency | p95 > 30s on Render free tier (expected occasionally; alert on sustained) | Grafana |

---

## 4. Load-Testing and Capacity Notes

- **Steady state:** 10,000 inbound replies/month = ~0.004 requests/second average. Any of the
  free-tier services handles this with huge headroom; the binding constraint is cold starts,
  not throughput.
- **Bursts:** design for ~10 rps bursts (viral post, group broadcast). Stateless FastAPI
  services scale horizontally; Rasa is the heaviest single component - keep one instance and
  queue at the gateway if needed (gateway should 200 the webhook immediately and process
  async, which Meta requires anyway to avoid webhook retries).
- **Database:** at this volume, PostgreSQL is idle most of the time; the Celery broker scan
  (every 15 min, indexed on `follow_ups.scheduled_at`) is the only periodic load.
- **LLM batching (when vLLM is enabled):**
  - vLLM **continuous batching** handles concurrent requests efficiently; set
    `--max-num-seqs` (e.g. 64) to bound memory on a 4-bit 3B model.
  - Batch prompts where possible: e.g. extract all `collected` fields for a message in one
    generation call rather than per-field calls.
  - With `LLM_BACKEND=stub` there is no GPU cost at all - prefer stub unless answer quality
    demands vLLM.
- **Smoke/load tooling:** `scripts/smoke_test.py` (functional); for load, any HTTP flood tool
  against `POST /webhooks/whatsapp` with valid signatures (e.g. `k6`, `hey`) - keep volume
  modest and watch Grafana p95/error panels.