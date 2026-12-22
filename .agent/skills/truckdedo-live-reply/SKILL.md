---
name: truckdedo-live-reply
description: Connect client WhatsApp, Instagram, and Facebook channels via MCP and deliver policy-checked, multilingual live sales and after-sales replies (with photos, videos, and Reels).
---

# Truck Dede — MCP Client Connection & Live Reply Skill

Use this skill to manage client channel connections via MCP and send live, policy-compliant replies on WhatsApp and Meta social channels.

## MCP Endpoint
- **URL:** `https://<your-deployed-domain>/mcp`
- **Auth:** `Authorization: Bearer <INTERNAL_API_TOKEN_OR_JWT>` (or `X-MCP-Token`)

## Core Tools
1. `connect_client_channel` — connect WhatsApp, Instagram, or Facebook client credentials and get the webhook URL.
2. `list_client_connections` — inspect connected client channels.
3. `sync_client_media` — sync photos, videos, and Reels from Instagram/Facebook into the media library.
4. `get_active_policy` — read live Policy Box instructions, discount cap, forbidden terms, and escalation rules.
5. `search_catalog_and_media` — find matching trucks and photos/videos/Reels.
6. `live_reply` — run NVIDIA NIM + Policy Box + multilingual playbook (`en`, `hi`, `hi-en`) and send the live reply + media.
7. `send_client_media` — send a specific image, video, or Reel asset via WhatsApp (auto-handles >16 MB Reel permalink fallback).
8. `upsert_crm_deal` — create/update CRM deal from buyer intent.
9. `create_after_sales_ticket` — open an after-sales support ticket for delivery, RC/documents, warranty, or complaints.

## Live Reply Rules
- Always enforce the active Policy Box (`max_discount_pct`, `forbidden_terms`, `escalation_keywords`).
- Reply in the customer's detected language (`en`, `hi`, `hi-en`, etc.).
- Respect `ai_paused` (never override human takeover).
- Quote only verified prices from `search_catalog_and_media`.
