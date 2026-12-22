---
name: truckdedo-live-reply
description: Connect client WhatsApp, Instagram, and Facebook channels via MCP and deliver policy-checked, multilingual live sales and after-sales replies (with photos, videos, and Reels).
---

# Truck Dede — MCP Client Connection & Live Reply Skill

Use this skill whenever connecting a client's messaging/social accounts or handling **live customer replies** across **WhatsApp Cloud API (v23.0)**, **Instagram Business (DMs & Reels)**, and **Facebook Pages**.

---

## 1. MCP Server Connection

Connect any MCP-compatible client (Claude, Cursor, Antigravity, or custom agent) to the deployed Truck Dede cloud server:

```json
{
  "mcpServers": {
    "truck-dedo": {
      "url": "https://<your-deployed-domain>/mcp",
      "headers": {
        "Authorization": "Bearer <INTERNAL_API_TOKEN_OR_USER_JWT>"
      }
    },
    "whatsapp_business_tools": {
      "url": "https://mcp.facebook.com/whatsapp_business_tools"
    },
    "meta_devtools": {
      "url": "https://mcp.facebook.com/devtools"
    },
    "render": {
      "url": "https://mcp.render.com/mcp",
      "headers": {
        "Authorization": "Bearer <RENDER_API_KEY>"
      }
    }
  }
}
```

- **Truck Dede MCP (`POST /mcp`):** Runtime chat history, NVIDIA NIM live replies, Policy Box, synced IG/FB Reels, CRM & after-sales tickets.
- **Meta `whatsapp_business_tools` & `meta_devtools`:** Meta OAuth control plane for WABA setup, phone registration, template approval, and webhook configuration. See [docs/08-meta-mcp-and-crm-integration-plan.md](docs/08-meta-mcp-and-crm-integration-plan.md).

- **Protocol:** MCP JSON-RPC 2.0 over HTTP (`POST /mcp`)
- **REST Mirror:** `GET /mcp/tools` and `POST /mcp/tools/{tool_name}`
- **Auth Header:** `Authorization: Bearer <token>` or `X-MCP-Token: <INTERNAL_API_TOKEN>`

---

## 2. Available MCP Tools

| Tool | Purpose | Key Arguments |
|---|---|---|
| `connect_client_channel` | Connect or update a client's WhatsApp, Instagram, or Facebook account | `platform`, `account_name`, `external_id`, `access_token`, `metadata` |
| `list_client_connections` | List all connected client channels & sync status | `{}` |
| `sync_client_media` | Pull photos, videos, and Reels from IG/FB & mirror to R2 | `account_id`, `mirror_media` |
| `get_active_policy` | Read live Policy Box rules, discount cap, forbidden terms, tool permissions | `channel`, `language` |
| `search_catalog_and_media` | Find matching vehicles + photos/videos/Reels | `query`, `max_price`, `media_type` |
| `live_reply` | Run NVIDIA NIM + Policy Box + Playbook and send live reply + media | `phone_or_id`, `message`, `channel`, `send` |
| `send_client_media` | Send a specific synced image, video, or Reel to WhatsApp | `to`, `asset_id`, `caption` |
| `upsert_crm_deal` | Create or update a CRM deal for the customer | `phone_whatsapp`, `title`, `value_usd`, `stage` |
| `create_after_sales_ticket` | Open an after-sales ticket (`delivery`, `documents`, `warranty`, `service`, `complaint`, `refund`) | `phone_whatsapp`, `subject`, `category`, `priority` |

---

## 3. Workflow A — Connect a New Client via MCP

1. Call `connect_client_channel` for each client channel:
   - **WhatsApp:** `platform="whatsapp"`, `external_id="<PHONE_NUMBER_ID>"`, `access_token="<WHATSAPP_TOKEN>"`
   - **Instagram Business:** `platform="instagram"`, `external_id="<IG_USER_ID>"`, `access_token="<META_ACCESS_TOKEN>"`
   - **Facebook Page:** `platform="facebook"`, `external_id="<PAGE_ID>"`, `access_token="<META_ACCESS_TOKEN>"`
2. Configure the returned `webhook_url` (`/webhooks/whatsapp` or `/webhooks/meta`) in the Meta App Dashboard.
3. If Instagram or Facebook was connected, call `sync_client_media(account_id=..., mirror_media=True)` to import all photos, videos, and Reels.
4. Verify all active connections with `list_client_connections`.

---

## 4. Workflow B — Live Reply Protocol (Mandatory Steps)

Whenever a customer message arrives (or an operator triggers a live reply):

1. **Check Policy First (`get_active_policy`):**
   - Never exceed `max_discount_pct`.
   - Never output any phrase in `forbidden_terms`.
   - If the message contains any `escalation_keywords` (`refund`, `legal`, `fraud`, `complaint`, `manager`, etc.), **do not negotiate** — escalate immediately and pause AI.
2. **Match Language & Sales Strategy:**
   - **English (`en`):** Professional, spec-led, transparent pricing, offer walkaround Reel + callback.
   - **Hindi (`hi`):** Warm respectful Devanagari Hindi, build trust first, offer real yard photos/Reels and EMI info.
   - **Hinglish (`hi-en`):** Natural conversational Hinglish, short punchy WhatsApp replies, qualify budget + city.
3. **Attach Real Media (`search_catalog_and_media` / `send_client_media`):**
   - Quote **only** verified vehicle prices from the catalog.
   - When sending a Reel or video on WhatsApp: videos `<= 16 MB` send natively; videos `> 16 MB` automatically fall back to **thumbnail + Reel permalink**.
4. **Execute & Deliver (`live_reply`):**
   - Call `live_reply(phone_or_id=..., message=..., channel="whatsapp", send=True)`.
   - If `ai_paused` is true (human takeover active), stop and let the human agent reply.
5. **Update CRM / After-Sales:**
   - When a buyer shares budget, city, or model interest, call `upsert_crm_deal`.
   - When an existing buyer asks about RC/documents, delivery, warranty, or service, call `create_after_sales_ticket`.
