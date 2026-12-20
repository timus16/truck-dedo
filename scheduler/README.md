# Truck Dede Scheduler

Celery worker + beat for the Truck Dede WhatsApp marketplace chatbot. Sends
scheduled WhatsApp follow-ups and rolls up daily KPI counts to PostHog.
PostgreSQL only - **no Redis anywhere in this project**.

## Layout

| File | Purpose |
| --- | --- |
| `scheduler/celery_app.py` | Celery instance (`truckdedo`), SQLAlchemy broker, beat schedule |
| `scheduler/tasks.py` | `scan_follow_ups` + `daily_kpi_rollup` tasks and message templates |
| `scheduler/Dockerfile` | Image built from the REPO ROOT (`docker build -f scheduler/Dockerfile .`) |
| `scheduler/requirements.txt` | Runtime deps |
| `scheduler/tests/` | pytest suite (SQLite + fakes, no broker) |

## Run commands

Worker (default Dockerfile CMD):

```bash
celery -A scheduler.celery_app worker --loglevel=INFO
```

Beat (compose overrides `command`):

```bash
celery -A scheduler.celery_app beat --loglevel=INFO --schedule /tmp/celerybeat-schedule
```

The `-A scheduler.celery_app` flag resolves the instance named `celery`
(`app` is an alias) exported by `scheduler/celery_app.py`.

## Beat schedule

| Entry | Task | Schedule (UTC) |
| --- | --- | --- |
| `scan-follow-ups` | `scheduler.tasks.scan_follow_ups` | every 15 minutes (`crontab(minute="*/15")`) |
| `daily-kpi-rollup` | `scheduler.tasks.daily_kpi_rollup` | daily at 06:00 (`crontab(hour=6, minute=0)`) |

## Tasks

- `scheduler.tasks.scan_follow_ups` - selects `follow_ups` rows where
  `status = 'pending' AND scheduled_at <= now() AND attempts < 3`, sends the
  mapped template via the WhatsApp Cloud API, marks rows `sent` (+ `sent_at`)
  and records a `followup_sent` KPI event. On `WhatsAppError` the row stays
  `pending`, `attempts` is incremented and `last_error` is stored (max 3
  attempts). Returns `{"scanned": n, "sent": s, "failed": f}`.
- `scheduler.tasks.daily_kpi_rollup` - counts yesterday's (UTC) `kpi_events`
  grouped by `event_type`, captures `kpi_daily_rollup` in PostHog
  (`distinct_id="system"`) and returns the counts dict.

## Broker choice

The broker is Celery's **SQLAlchemy transport** (bundled with Kombu), pointed
at the same Postgres as the rest of the app:

```
broker_url = "sqlalchemy+" + DATABASE_URL
# e.g. sqlalchemy+postgresql+psycopg://user:pass@postgres:5432/truckdedo
```

No extra infrastructure; Kombu manages its queue tables in the same database.
`result_backend` is set explicitly to `rpc://` (Celery's default) to silence
warnings - results are not consumed.

Fallback options if the SQLAlchemy transport misbehaves in a real deploy:

1. Run a tiny Redis container for Celery only and point `broker_url` /
   `result_backend` at it - no task code changes needed.
2. Drop Celery beat and trigger tasks from cron via
   `celery -A scheduler.celery_app call scheduler.tasks.scan_follow_ups`.
3. Move beat to a different transport (e.g. SQS) while the worker stays on
   SQLAlchemy.

## Manual trigger

```bash
celery -A scheduler.celery_app call scheduler.tasks.scan_follow_ups
celery -A scheduler.celery_app call scheduler.tasks.daily_kpi_rollup
```

## Environment variables

Read via `truckde_shared.config.get_settings()` (env + `.env`):

| Variable | Used for |
| --- | --- |
| `DATABASE_URL` | DB engine **and** Celery broker (SQLAlchemy transport) |
| `WHATSAPP_TOKEN` | Cloud API auth (empty => dry-run sends) |
| `WHATSAPP_PHONE_NUMBER_ID` | Cloud API phone number id |
| `WHATSAPP_GRAPH_VERSION` | Graph API version (default `v21.0`) |
| `POSTHOG_API_KEY` | Enables PostHog capture (empty => no-op) |
| `POSTHOG_HOST` | PostHog host |
| `LOG_LEVEL` | Logging level |

## Tests

```bash
python -m pytest scheduler/tests -q
```

All tests run against SQLite with a monkeypatched engine factory and fake
WhatsApp/PostHog clients; tasks are executed synchronously (direct call or
`.apply()`), so **no broker is ever contacted**.