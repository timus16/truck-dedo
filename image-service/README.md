# Truck Dede image-service

FastAPI service (host port **8001**) that selects vehicle photos for the
WhatsApp marketplace chatbot: by vehicle id, by free-text keyword query, or a
random available vehicle.

## Endpoints

### GET /health
```bash
curl http://localhost:8001/health
# {"status":"ok","service":"image-service"}
```

### GET /metrics
Prometheus exposition format (request counters + latency histograms).
```bash
curl http://localhost:8001/metrics
```

### POST /select_image
Request body (all fields optional):

| field        | type       | default | notes                          |
|--------------|------------|---------|--------------------------------|
| `vehicle_id` | string     | null    | exact vehicle lookup           |
| `query`      | string     | null    | case-insensitive keyword match on make/model/description |
| `count`      | int        | 3       | clamped to 1..10               |

Precedence: `vehicle_id` > `query` > random available vehicle.
Unknown / malformed `vehicle_id` returns `404 {"detail": "vehicle not found"}`.

```bash
curl -X POST http://localhost:8001/select_image \
  -H "Content-Type: application/json" \
  -d '{"vehicle_id": "b2000000-0000-4000-8000-000000000001", "count": 2}'

curl -X POST http://localhost:8001/select_image \
  -H "Content-Type: application/json" \
  -d '{"query": "volvo"}'

curl -X POST http://localhost:8001/select_image \
  -H "Content-Type: application/json" \
  -d '{}'
```

Response shape:
```json
{
  "vehicle_id": "b2000000-...",
  "make": "Volvo",
  "model": "FH16",
  "images": [
    {"url": "https://...", "caption": "FH16 front", "price_usd": 145000.0}
  ]
}
```
Per-image price = `vehicle_photos.price_usd` when set, otherwise the
vehicle price. Photos ordered `is_primary` first, then `sort_order`.

### GET /vehicles
Query params: `status` (optional, e.g. `available`), `limit` (default 50).

```bash
curl "http://localhost:8001/vehicles?status=available&limit=10"
```

Response items: `{"id","make","model","year","price_usd","status","location","primary_photo_url"}`,
ordered by `created_at` desc.

## Environment variables

| var            | default | notes                          |
|----------------|---------|--------------------------------|
| `DATABASE_URL` | postgres DSN via shared settings (`postgresql+psycopg://...`) | sqlite URLs also work (tests) |

Loaded through `truckde_shared.config.get_settings()` (`.env` supported).

## Run (local)

```bash
pip install -e ./shared
pip install -r image-service/requirements.txt
cd image-service
uvicorn app.main:app --host 0.0.0.0 --port 8001
```

## Run (Docker)

From the repo root:
```bash
docker build -f image-service/Dockerfile -t truckdedo/image-service .
docker run -p 8001:8001 --env-file .env truckdedo/image-service
```

## Tests

```bash
pytest image-service/tests -q
```
Tests use an in-memory SQLite database (StaticPool) with seeded vehicles and
photos; no PostgreSQL required.
