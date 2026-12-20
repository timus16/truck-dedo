# truckde-shared

Shared Python library for the **Truck Dede** project — a WhatsApp-first truck marketplace
with LLM-powered sales support, photo management, seller onboarding, transport-group
coordination, and follow-up automation.

This package contains the common building blocks used by every service in the platform:
database models, settings, observability, and tracking utilities.

## Install

```bash
pip install -e ./shared
```

Or from the project root:

```bash
pip install -e shared
```

## Module tour

| Module | Purpose |
|---|---|
| `truckde_shared.config` | `Settings` (pydantic-settings) loaded from `.env` / environment; `get_settings()` cached |
| `truckde_shared.models` | SQLAlchemy 2.0 ORM models matching `db/init.sql` exactly (10 tables) |
| `truckde_shared.db` | Engine factory, session scope, and FastAPI `get_session()` dependency |
| `truckde_shared.whatsapp` | `WhatsAppClient` for Cloud API with dry-run mode when no token is set |
| `truckde_shared.tracking` | `track()` — inserts `KpiEvent` rows and optionally fires PostHog events |
| `truckde_shared.posthog_client` | Lazy PostHog client; returns `None` when no API key configured |
| `truckde_shared.observability` | `add_observability(app, name)` — Prometheus middleware + `/health` + `/metrics` |

## Run tests

```bash
pytest shared/tests -q
```

Install test dependencies first if needed:

```bash
pip install -e "./shared[dev]"
```

## Scripts

- `scripts/smoke_test.py` — ping each service's `/health` endpoint; prints a table, exits 1 on failure
- `scripts/verify_env.py` — print a report of required and optional environment variables
