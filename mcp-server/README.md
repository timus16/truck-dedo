# mcp-server (Truck Dede)

MCP server exposing 5 vehicle-marketplace tools over the Model Context
Protocol (streamable HTTP at `/mcp`), plus a plain-REST mirror at
`POST /tools/{tool_name}` that Rasa custom actions call.

Service name: `mcp-server` - host port **8002**.

## Tools

| Tool | Args | Returns |
|---|---|---|
| `get_vehicle_info` | `vehicle_id?: str`, `query?: str` | `{"vehicle": {id, make, model, year, price_usd, condition, transmission, fuel, location, description, status}}` or `{"error": "vehicle not found"}` |
| `get_vehicle_photos` | `vehicle_id: str`, `limit?: int = 5` | `{"vehicle_id", "images": [{"url", "caption", "price_usd"}]}` (primary first, then sort_order) or `{"error": ...}` |
| `submit_seller_request` | `phone_whatsapp: str`, `name: str`, `vehicle_details: str`, `location?: str`, `notes?: str`, `photos?: list` | `{"request_id": str, "status": "new"}` (inserts `seller_requests`, tracks `seller_request` KPI event) |
| `join_transport_group` | `phone_whatsapp: str`, `name: str`, `location?: str` | `{"member_id": str, "status": "joined", "phone_whatsapp"}` (idempotent upsert by phone, tracks `group_join`) |
| `get_location` | `phone_whatsapp?: str`, `vehicle_id?: str` | `{"locations": [{lat, lng, address, source, created_at}]}` (most recent 5) for phone; `{"vehicle_id", "vehicle_location", "locations"}` for vehicle; `{"error": "provide phone_whatsapp or vehicle_id"}` otherwise |

Tool "errors" are business results inside `result` (e.g. `{"ok": true,
"result": {"error": "vehicle not found"}}`), not HTTP failures.

## REST mirror (Rasa integration)

Rasa custom actions should call the REST mirror - no MCP client needed:

```bash
curl -X POST http://mcp-server:8002/tools/get_vehicle_info \
  -H "Content-Type: application/json" \
  -d '{"query": "volvo fh16"}'
# -> {"ok": true, "result": {"vehicle": {...}}}

curl -X POST http://mcp-server:8002/tools/get_vehicle_photos \
  -H "Content-Type: application/json" \
  -d '{"vehicle_id": "b2000000-0000-4000-8000-000000000001", "limit": 5}'

curl -X POST http://mcp-server:8002/tools/submit_seller_request \
  -H "Content-Type: application/json" \
  -d '{"phone_whatsapp": "+15550100101", "name": "John", "vehicle_details": "Volvo FM 2017", "location": "Accra"}'
# -> {"ok": true, "result": {"request_id": "...", "status": "new"}}

curl -X POST http://mcp-server:8002/tools/join_transport_group \
  -H "Content-Type: application/json" \
  -d '{"phone_whatsapp": "+15550100201", "name": "Kwame", "location": "Accra"}'

curl -X POST http://mcp-server:8002/tools/get_location \
  -H "Content-Type: application/json" \
  -d '{"phone_whatsapp": "+15550100001"}'
```

Unknown tool -> `404 {"ok": false, "error": "unknown tool"}`.
Bad args -> `400`; internal failure -> `500`.

Also serves `GET /health` and `GET /metrics` (Prometheus).

## MCP client config (streamable HTTP)

```json
{
  "mcpServers": {
    "truck-dede": {
      "type": "http",
      "url": "http://mcp-server:8002/mcp"
    }
  }
}
```

From the host during development: `http://localhost:8002/mcp`.

## Run

```bash
# from repo root (deps installed, shared package installed)
pip install -e ./shared
pip install -r mcp-server/requirements.txt
uvicorn mcp_server.app:app --host 0.0.0.0 --port 8002   # cwd: mcp-server/
```

Docker (built from repo root): `docker build -f mcp-server/Dockerfile .`

Note: `mcp` is pinned to `>=1.2,<2` because mcp 2.x renamed
`mcp.server.fastmcp.FastMCP`. If `mcp` is not installed the service still
serves the REST mirror and logs a warning.

## Test

```bash
python -m pytest mcp-server/tests -q
```

Tests run on in-memory sqlite (seeded with 2 vehicles + photos) - no
Postgres needed.