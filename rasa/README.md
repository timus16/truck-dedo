# Truck Dede - Rasa Chatbot

WhatsApp conversational bot for the Truck Dede truck/vehicle marketplace,
plus the WhatsApp Cloud API gateway that bridges Meta webhooks and Rasa.

## Layout

```
rasa/
  config.yml                  Rasa OSS pipeline (WhitespaceTokenizer + CountVectors + DIET)
  credentials.yml             REST channel only (WhatsApp arrives via the gateway)
  endpoints.yml               Action server at http://localhost:5055/webhook
  domain.yml                  13 intents, 5 entities, 12 responses, 9 actions, 2 forms
  data/
    nlu.yml                   >=25 examples per intent with entity annotations
    stories.yml               buyer / seller / group / location / out-of-scope journeys
    rules.yml                 greet, photo_request, nlu_fallback, followup, thankyou
  actions/
    actions.py                Custom actions (vehicle search, seller requests, RAG Q&A, ...)
    db.py                     Engine override helper (tests inject sqlite)
    http_client.py            httpx helper with injectable transport (tests use MockTransport)
  whatsapp_gateway/
    main.py                   FastAPI app: Meta webhook -> Rasa -> WhatsApp sends
  entrypoint.sh               Starts action server (:5055) + Rasa server (:5005)
  Dockerfile                  Rasa image (trains at build time; takes a few minutes)
  Dockerfile.whatsapp-gateway Gateway image (uvicorn on :8003)
  tests/                      pytest suite (domain, NLU/stories, actions, gateway)
  README.md
```

## Actions (exact names)

`action_welcome`, `action_main_menu`, `action_vehicle_search`,
`action_submit_seller_request`, `action_join_transport_group`,
`action_get_location`, `action_answer_question`, `action_schedule_followup`,
`action_default_fallback`.

External calls made by the actions (all via httpx, never crash the action):

- `POST {IMAGE_SERVICE_URL}/select_image` `{"query": ..., "count": 3}`
- `POST {MCP_SERVER_URL}/tools/submit_seller_request`
- `POST {MCP_SERVER_URL}/tools/join_transport_group`
- `POST {MCP_SERVER_URL}/tools/get_location`
- `POST {RAG_SERVICE_URL}/ask` `{"question": ..., "top_k": 4}`

DB writes go through `truckde_shared` (`session_scope` + `make_engine`):
conversations, message events, follow-ups (`photo_request_24h` /
`user_request_followup` templates), and `photo_sent` KPI events.

## Run locally

```bash
pip install -e ./shared          # once
pip install "rasa>=3.6,<3.7" "rasa-sdk>=3.6,<3.7"

cd rasa
rasa train
rasa run --enable-api --cors "*" --port 5005   # terminal 1
rasa run actions --port 5055                    # terminal 2
```

Test a conversation:

```bash
curl -X POST http://localhost:5005/webhooks/rest/webhook \
  -H "Content-Type: application/json" \
  -d '{"sender": "15551234567", "message": "I want to buy a truck"}'
```

## WhatsApp gateway

```bash
uvicorn whatsapp_gateway.main:app --host 0.0.0.0 --port 8003
```

Meta Cloud API dashboard setup (App dashboard -> WhatsApp -> Configuration):

- Callback URL: `https://<your-host>/webhooks/whatsapp`
- Verify token: any string; set the same value in `WHATSAPP_VERIFY_TOKEN`
  (the GET challenge echoes `hub.challenge` only when the token matches).
- Subscribe the app to the `messages` webhook field.

Behaviour:

- `GET /webhooks/whatsapp` - subscription verification (403 on token mismatch).
- `POST /webhooks/whatsapp` - verifies `X-Hub-Signature-256` when
  `WHATSAPP_APP_SECRET` is set (timing-safe compare), persists the incoming
  message, tracks a `reply` KPI event, forwards to
  `POST {RASA_URL}/webhooks/rest/webhook`, and sends every Rasa reply back
  through the Cloud API (`text` -> send_text, `attachments[].type=image` ->
  send_image). Always answers 200 so Meta does not retry; errors are logged.
- Without `WHATSAPP_TOKEN` the WhatsAppClient runs in dry-run mode (logs only).

Environment variables are read from `truckde_shared.config.Settings`
(`DATABASE_URL`, `RASA_URL`, `WHATSAPP_*`, `IMAGE_SERVICE_URL`,
`MCP_SERVER_URL`, `RAG_SERVICE_URL`, `POSTHOG_API_KEY`, ...).

## Docker

The `rasa` compose service builds from `rasa/Dockerfile` (build context is the
repo root) and runs both servers via `entrypoint.sh`. `rasa train` at image
build time takes several minutes - that is intentional. The `whatsapp-gateway`
service builds from `rasa/Dockerfile.whatsapp-gateway` and listens on :8003.

## Tests

```bash
pip install pytest rasa-sdk fastapi httpx pyyaml sqlalchemy pydantic-settings prometheus-client
python -m pytest rasa/tests -q
```

28 tests: domain integrity, NLU coverage (>=20 examples per intent), story and
rule presence, action behaviour against a sqlite engine with a mocked httpx
transport, and gateway webhook flow (verify token, signature, Meta payload
parsing, DB rows, KPI event) with TestClient.