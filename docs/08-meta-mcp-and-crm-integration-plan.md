# Meta Official MCP + Open-Source WhatsApp CRM & Third-Party API Integration Plan

This document outlines how to combine **Meta's official hosted MCP servers**, **Truck Dede's runtime MCP + NVIDIA NIM stack**, and an **open-source WhatsApp CRM / third-party API** into one cohesive production architecture.

---

## 1. Role of Meta's Official MCP Servers vs. Truck Dede MCP

Meta provides two official remote MCP servers (Streamable HTTP + Meta Developer OAuth):

| MCP Server | Endpoint | Role in This Stack |
|---|---|---|
| **WhatsApp Business Tools MCP** | `https://mcp.facebook.com/whatsapp_business_tools` | **Setup & Control Plane:** Discover WABAs/businesses, register phone numbers, create & check message templates, configure webhooks, send test messages (`whatsapp_biz_*` tools). *Does not store/read chat history.* |
| **Meta Social Technologies MCP** | `https://mcp.facebook.com/devtools` | **App & Webhook Ops:** Inspect Meta App config, API health, App Review status, webhook subscriptions, and Graph API changelogs (`devtools_*` tools). |
| **Truck Dede MCP (this repo)** | `https://<your-cloud-domain>/mcp` | **Runtime Sales & CRM Plane:** Reads/stores chat history, runs NVIDIA NIM multilingual sales playbooks (`en`/`hi`/`hi-en`), enforces Policy Box guardrails, syncs & sends IG/FB Reels, updates CRM deals & after-sales tickets. |

### Recommended Combined `.mcp.json`
Included at the repo root (`.mcp.json`) so Cursor, Claude Code, and MCP-compatible agents can use all three together:
1. Use `meta_devtools` + `whatsapp_business_tools` to set up the Meta App, register the WhatsApp number, create approved templates, and point webhooks to `https://<your-domain>/webhooks/whatsapp`.
2. Use `truck-dedo` (`/mcp`) for live customer replies, synced Instagram/Facebook Reels, CRM deals, and after-sales support.

---

## 2. Open-Source WhatsApp CRM & Third-Party API Options

### Option A (Recommended): **Chatwoot (Open-Source) + Direct Meta Cloud API v23.0**
- **Why Chatwoot:** MIT/open-source multi-agent team inbox supporting **WhatsApp Cloud API, Instagram DMs, Facebook Messenger, Email, and Web Chat** with **$0 per-message BSP markup**.
- **How it integrates with Truck Dede:**
  1. **Agent Bot Webhook:** Chatwoot forwards inbound WhatsApp/IG/FB messages to Truck Dede (`POST /webhooks/chatwoot-bot` -> `SalesAgentOrchestrator`).
  2. **Human Takeover:** When a human agent clicks *Assign to me* or *Pause AI* in Chatwoot (or in Truck Dede's Unified Inbox), AI replies pause automatically (`conversations.ai_paused = true`).
  3. **Dashboard App Embed:** Embed Truck Dede's **Policy Box, Reels Media Picker, and Deal/Ticket Panel** right inside Chatwoot's sidebar via Chatwoot Dashboard Apps.
  4. **Sync:** Sync Chatwoot contacts & conversation labels <-> Truck Dede `contacts`, `deals`, and `support_tickets`.

### Option B (Quick Dev / QR-Code Fallback): **Evolution API**
- **Why Evolution API:** Open-source Apache-2.0 REST gateway supporting **both** Meta Cloud API and Baileys (WhatsApp Web QR pairing).
- **When to use:** Useful only during early demos/staging when Meta Business Verification is still pending, or for connecting a secondary test number.
- **Production caveat:** Always use **Meta Cloud API v23.0** for production customer numbers to prevent WhatsApp Web account restrictions.

### Option C (Managed Third-Party BSPs — India & Global)
If you prefer a managed provider with INR billing, template approval UI, or Coexistence onboarding instead of raw Meta Cloud API:
- **India-focused:** **Interakt**, **AiSensy**, **Gupshup**, **WATI**
- **Global:** **Twilio**, **360dialog**, **MessageBird**
- **Integration path:** Swap/extend `WhatsAppClient` in `shared/truckde_shared/whatsapp.py` with a provider adapter (`WhatsAppProvider` interface) so `SalesAgentOrchestrator` and `Publisher` work identically regardless of provider.

---

## 3. Phased Integration Roadmap

### Phase 1 — Connect Meta Official MCPs (Done in `.mcp.json`)
- Add `whatsapp_business_tools` and `meta_devtools` to `.mcp.json`.
- Authenticate via Meta OAuth in your IDE/agent client and run a read-only check (`devtools_*` / `whatsapp_biz_*`) to verify your WABA, Phone Number ID, and webhook URL.

### Phase 2 — Chatwoot Open-Source CRM Bridge (Next Implementation)
1. Add `chatwoot` (optional Compose/Railway service) + `CHATWOOT_BASE_URL`, `CHATWOOT_API_TOKEN`, `CHATWOOT_ACCOUNT_ID` to `Settings`.
2. Add `POST /webhooks/chatwoot` in `studio/app/social/webhooks.py`:
   - Receives `message_created` (incoming) -> runs `SalesAgentOrchestrator` (NVIDIA NIM + Policy Box + Reels) -> replies via Chatwoot Messages API.
   - Respects Chatwoot `assignee_id` / `status == "open"` human takeover.
3. Add `POST /integrations/chatwoot/sync` to mirror contacts, deals, and after-sales tickets.

### Phase 3 — Provider Abstraction for Third-Party APIs (Optional)
1. Extract a `MessagingAdapter` protocol from `WhatsAppClient` (`send_text`, `send_image`, `send_video`, `send_template`, `send_interactive_buttons`).
2. Add adapters for **Evolution API** (dev/QR) and **Gupshup / Interakt / Twilio** (managed BSP), selectable via `WHATSAPP_PROVIDER=meta|chatwoot|evolution|twilio`.

### Phase 4 — Cloud Deployment & Verification
- Deploy `truck-dede-studio` (`railway.json` / `render.yaml`) + optional `chatwoot` service.
- Use `whatsapp_business_tools` MCP to register templates (`photo_request_followup`, `after_sales_csat`, `stale_deal_nudge`) and verify webhook delivery.
