# Metabase - Truck Dede BI setup

Metabase runs locally via `docker compose up` (http://localhost:3000) and
stores its own app database in the `metabase-data` volume.

## First-run setup

1. Start the stack: `docker compose up -d metabase postgres`
2. Open http://localhost:3000 and complete the onboarding wizard
   (create the admin account you will log in with).
3. Add the database:
   - **Admin console -> Databases -> Add database -> Postgres**
   - Host: `postgres` (inside the compose network; use `localhost` only if
     Metabase were running outside Docker)
   - Port: `5432`, Database: `truckdedo`, User: `truckdedo`,
     Password: `truckdedo` (or whatever is set in `.env`)
4. Pick a schema/collection and save. Metabase will introspect the schema
   created by `db/init.sql`.

## KPI SQL

### Daily replies

```sql
SELECT date_trunc('day', created_at) AS d,
       count(*)
FROM kpi_events
WHERE event_type = 'reply'
GROUP BY 1
ORDER BY 1;
```

### Conversion rate (seller_requests funnel)

New -> contacted -> closed, plus photo_sent -> seller_request conversion:

```sql
WITH funnel AS (
  SELECT
    count(*) FILTER (WHERE status = 'new')       AS new_requests,
    count(*) FILTER (WHERE status = 'contacted') AS contacted,
    count(*) FILTER (WHERE status = 'closed')    AS closed
  FROM seller_requests
)
SELECT
  new_requests,
  contacted,
  closed,
  CASE WHEN new_requests > 0 THEN round(contacted::numeric / new_requests, 4) END AS new_to_contacted,
  CASE WHEN contacted > 0    THEN round(closed::numeric / contacted, 4) END       AS contacted_to_closed
FROM funnel;
```

Photo-sent -> seller-request conversion:

```sql
SELECT
  (SELECT count(*) FROM kpi_events WHERE event_type = 'photo_sent')      AS photos_sent,
  (SELECT count(*) FROM kpi_events WHERE event_type = 'seller_request')  AS seller_requests,
  CASE
    WHEN (SELECT count(*) FROM kpi_events WHERE event_type = 'photo_sent') > 0
    THEN round(
      (SELECT count(*) FROM kpi_events WHERE event_type = 'seller_request')::numeric
      / (SELECT count(*) FROM kpi_events WHERE event_type = 'photo_sent'), 4)
  END AS photo_to_request_rate;
```

### Photo volume per day

```sql
SELECT date_trunc('day', created_at) AS d,
       count(*)
FROM kpi_events
WHERE event_type = 'photo_sent'
GROUP BY 1
ORDER BY 1;
```

### Seller pipeline (status counts)

```sql
SELECT status,
       count(*) AS requests
FROM seller_requests
GROUP BY status
ORDER BY requests DESC;
```

## Building the dashboard

1. **New -> Question -> SQL question**, paste one of the queries above,
   pick a visualization (line/bar for trends, number for rates), save it
   with a KPI name (e.g. "Daily replies").
2. Repeat for each KPI, then **New -> Dashboard** and add the saved
   questions as cards.
3. Set the dashboard refresh interval and time range (last 30 days is a
   sensible default for the funnel KPIs).

## Reference export

`metabase/dashboard-truckdede-kpis.json` in this directory is a
**best-effort reference export** of the four KPI questions/dashboard.
Metabase export formats vary between versions and may not import cleanly -
treat it as documentation of the intended dashboard shape (queries and
layout) and rebuild via the UI steps above if import fails.
