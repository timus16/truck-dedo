"""MCP JSON-RPC 2.0 + REST mirror for client connections & live AI replies.

Any MCP-compatible client (Claude, Cursor, Antigravity, or custom agent) can
connect to ``POST /mcp`` using a Bearer JWT or ``X-MCP-Token`` header to:
  - Connect & inspect WhatsApp / Instagram / Facebook client channels
  - Sync images, videos, and Reels from connected client accounts
  - Generate and send policy-checked multilingual live replies
  - Search catalog/media, update CRM deals, and open after-sales tickets
"""

import hmac
import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from truckde_shared.config import get_settings
from truckde_shared.models import MessageEvent
from truckde_shared.whatsapp import WhatsAppClient

from app.agent.orchestrator import SalesAgentOrchestrator
from app.agent.tools import execute_tool
from app.auth import get_optional_user
from app.bus import bus
from app.deps import get_async_client, get_session, get_storage
from app.models import SocialAccount, SocialMediaAsset
from app.policy.engine import get_active_policy
from app.repo import create_outbound_event, upsert_conversation
from app.social.sync import (
    WHATSAPP_VIDEO_LIMIT_BYTES,
    send_asset_to_whatsapp,
    sync_social_account,
)

logger = logging.getLogger(__name__)
router = APIRouter(tags=["mcp"])

MCP_PROTOCOL_VERSION = "2024-11-05"

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "connect_client_channel",
        "description": "Connect or update a client's WhatsApp, Instagram Business, or Facebook Page channel.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "platform": {"type": "string", "enum": ["whatsapp", "instagram", "facebook"]},
                "account_name": {"type": "string"},
                "external_id": {"type": "string", "description": "Phone Number ID, IG User ID, or FB Page ID"},
                "access_token": {"type": "string"},
                "metadata": {"type": "object"},
            },
            "required": ["platform", "account_name", "external_id"],
        },
    },
    {
        "name": "list_client_connections",
        "description": "List all connected client channels (WhatsApp, Instagram, Facebook) and their status.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "sync_client_media",
        "description": "Sync images, videos, and Reels from a connected Instagram or Facebook client account.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "account_id": {"type": "string", "description": "UUID of the SocialAccount"},
                "mirror_media": {"type": "boolean", "default": True},
            },
            "required": ["account_id"],
        },
    },
    {
        "name": "live_reply",
        "description": (
            "Generate a multilingual, policy-checked live AI reply using NVIDIA NIM and optionally "
            "deliver it (text + matched photos/videos/Reels) to the client's customer on WhatsApp."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "phone_or_id": {"type": "string", "description": "Customer phone number, BSUID, or social sender ID"},
                "message": {"type": "string", "description": "Inbound customer message"},
                "channel": {"type": "string", "enum": ["whatsapp", "instagram", "facebook"], "default": "whatsapp"},
                "send": {"type": "boolean", "default": True},
            },
            "required": ["phone_or_id", "message"],
        },
    },
    {
        "name": "send_client_media",
        "description": "Send a specific synced image, video, or Reel asset to a WhatsApp customer.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "to": {"type": "string"},
                "asset_id": {"type": "string"},
                "caption": {"type": "string"},
            },
            "required": ["to", "asset_id"],
        },
    },
    {
        "name": "search_catalog_and_media",
        "description": "Search available vehicles and matching photos, videos, or Reels.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "max_price": {"type": "number"},
                "media_type": {"type": "string", "enum": ["all", "image", "video", "reel"], "default": "all"},
            },
        },
    },
    {
        "name": "get_active_policy",
        "description": "Read the active Policy Box instructions, discount cap, forbidden terms, and tool permissions.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel": {"type": "string", "default": "all"},
                "language": {"type": "string", "default": "all"},
            },
        },
    },
    {
        "name": "upsert_crm_deal",
        "description": "Create or update a CRM deal linked to a customer phone number.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "phone_whatsapp": {"type": "string"},
                "title": {"type": "string"},
                "value_usd": {"type": "number"},
                "stage": {"type": "string", "enum": ["New Lead", "Contacted", "Qualified", "Negotiation"]},
            },
            "required": ["phone_whatsapp", "title"],
        },
    },
    {
        "name": "create_after_sales_ticket",
        "description": "Open an after-sales support ticket for delivery, RC/documents, warranty, service, or complaints.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "phone_whatsapp": {"type": "string"},
                "subject": {"type": "string"},
                "category": {"type": "string", "default": "general"},
                "priority": {"type": "string", "default": "normal"},
                "description": {"type": "string"},
            },
            "required": ["phone_whatsapp", "subject"],
        },
    },
]


def require_mcp_auth(
    request: Request,
    user: dict[str, Any] | None = Depends(get_optional_user),  # noqa: B008
) -> dict[str, Any]:
    """Authenticate MCP callers via user session/JWT OR INTERNAL_API_TOKEN."""
    if user is not None:
        return user
    settings = get_settings()
    token = settings.internal_api_token
    provided = request.headers.get("X-MCP-Token") or ""
    if not provided:
        auth = request.headers.get("Authorization") or ""
        if auth.startswith("Bearer "):
            provided = auth[7:].strip()
    if token and provided and hmac.compare_digest(provided, token):
        return {"id": "mcp-service", "email": "mcp@truckdede.local", "name": "MCP Client", "role": "admin"}
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="MCP authentication required")


async def dispatch_mcp_tool(
    name: str,
    args: dict[str, Any],
    *,
    session: Session,
    storage: Any,
) -> dict[str, Any]:
    """Execute one MCP client-connection or live-reply tool."""
    settings = get_settings()
    if name == "connect_client_channel":
        platform = str(args.get("platform") or "").lower()
        if platform not in ("whatsapp", "instagram", "facebook"):
            return {"ok": False, "error": "platform must be whatsapp, instagram, or facebook"}
        account_name = str(args.get("account_name") or "").strip()[:160]
        external_id = str(args.get("external_id") or "").strip()[:160]
        if not account_name or not external_id:
            return {"ok": False, "error": "account_name and external_id are required"}
        existing = session.execute(
            select(SocialAccount).where(
                SocialAccount.platform == platform, SocialAccount.external_id == external_id
            )
        ).scalar_one_or_none()
        meta = args.get("metadata") if isinstance(args.get("metadata"), dict) else {}
        if existing is None:
            acct = SocialAccount(
                platform=platform,
                account_name=account_name,
                external_id=external_id,
                access_token=args.get("access_token"),
                status="connected",
                event_metadata=meta,
            )
            session.add(acct)
        else:
            acct = existing
            acct.account_name = account_name
            if args.get("access_token"):
                acct.access_token = str(args["access_token"])
            if meta:
                acct.event_metadata = {**(acct.event_metadata or {}), **meta}
            acct.status = "connected"
        session.commit()
        session.refresh(acct)
        webhook_path = "/webhooks/whatsapp" if platform == "whatsapp" else "/webhooks/meta"
        return {
            "ok": True,
            "connection_id": str(acct.id),
            "platform": acct.platform,
            "account_name": acct.account_name,
            "external_id": acct.external_id,
            "status": acct.status,
            "webhook_url": f"{settings.studio_base_url.rstrip('/')}{webhook_path}",
        }

    if name == "list_client_connections":
        rows = session.scalars(select(SocialAccount).order_by(SocialAccount.created_at.desc())).all()
        return {
            "ok": True,
            "connections": [
                {
                    "id": str(a.id),
                    "platform": a.platform,
                    "account_name": a.account_name,
                    "external_id": a.external_id,
                    "status": a.status,
                    "has_token": bool(a.access_token),
                    "last_synced_at": a.last_synced_at.isoformat() if a.last_synced_at else None,
                }
                for a in rows
            ],
        }

    if name == "sync_client_media":
        try:
            aid = uuid.UUID(str(args.get("account_id") or ""))
        except ValueError:
            return {"ok": False, "error": "Invalid account_id"}
        acct = session.get(SocialAccount, aid)
        if acct is None:
            return {"ok": False, "error": "Client connection not found"}
        res = await sync_social_account(
            session,
            acct,
            storage=storage,
            api_version=settings.meta_api_version,
            mirror_media=bool(args.get("mirror_media", True)),
            http_client=get_async_client(),
        )
        return {"ok": "error" not in res, **res}

    if name == "live_reply":
        phone = str(args.get("phone_or_id") or "").strip()[:32]
        message = str(args.get("message") or "").strip()
        channel = str(args.get("channel") or "whatsapp").lower()
        send = bool(args.get("send", True))
        if not phone or not message:
            return {"ok": False, "error": "phone_or_id and message are required"}

        conv = upsert_conversation(session, phone, source_channel=channel)
        now = datetime.now(UTC)
        conv.last_inbound_at = now
        session.add(
            MessageEvent(
                conversation_id=conv.id,
                direction="in",
                channel=channel,
                text=message,
                payload={"source": "mcp_live_reply"},
            )
        )
        session.commit()

        if conv.ai_paused:
            return {"ok": True, "skipped": True, "reason": "ai_paused (human takeover active)"}

        orchestrator = SalesAgentOrchestrator(settings, get_async_client())
        result = await orchestrator.run_turn(
            session=session,
            user_text=message,
            phone_whatsapp=phone,
            channel=channel,
            conversation=conv,
        )
        reply_text = result["reply"]
        create_outbound_event(
            session,
            conv,
            reply_text,
            channel=channel,
            payload={"source": "mcp_live_reply", "language": result["language"], "action": result["action"]},
        )

        delivered = False
        if send and channel == "whatsapp":
            wa = WhatsAppClient(
                settings.whatsapp_token,
                settings.whatsapp_phone_number_id,
                settings.whatsapp_graph_version,
            )
            await run_in_threadpool(wa.send_text, phone, reply_text)
            for item in result["media"][:3]:
                media_url = item.get("url") or ""
                mtype = item.get("media_type") or "image"
                title = item.get("title") or ""
                if mtype in ("video", "reel"):
                    size = item.get("size_bytes") or 0
                    if media_url.startswith(("http://", "https://")) and size <= WHATSAPP_VIDEO_LIMIT_BYTES:
                        await run_in_threadpool(wa.send_video, phone, media_url, title)
                    elif item.get("permalink") or media_url:
                        await run_in_threadpool(
                            wa.send_text, phone, f"{title}\nWatch Reel: {item.get('permalink') or media_url}".strip(), True
                        )
                elif media_url.startswith(("http://", "https://")):
                    await run_in_threadpool(wa.send_image, phone, media_url, title)
            delivered = True

        bus.publish(
            {
                "type": "mcp_live_reply",
                "payload": {
                    "phone": phone,
                    "channel": channel,
                    "language": result["language"],
                    "action": result["action"],
                    "delivered": delivered,
                },
            }
        )
        return {"ok": True, "delivered": delivered, **result}

    if name == "send_client_media":
        to = str(args.get("to") or "").strip()[:32]
        try:
            aid = uuid.UUID(str(args.get("asset_id") or ""))
        except ValueError:
            return {"ok": False, "error": "Invalid asset_id"}
        asset = session.get(SocialMediaAsset, aid)
        if asset is None:
            return {"ok": False, "error": "Media asset not found"}
        wa = WhatsAppClient(
            settings.whatsapp_token,
            settings.whatsapp_phone_number_id,
            settings.whatsapp_graph_version,
        )
        res = await run_in_threadpool(send_asset_to_whatsapp, wa, to, asset, args.get("caption"))
        return {"ok": True, "mode": res["mode"], "dry_run": wa.dry_run}

    if name == "search_catalog_and_media":
        policy = get_active_policy(session)
        veh_res, _ = execute_tool(
            "search_vehicles", args, session=session, policy=policy, phone_whatsapp="mcp"
        )
        media_res, _ = execute_tool(
            "get_vehicle_media", args, session=session, policy=policy, phone_whatsapp="mcp"
        )
        return {"ok": True, "vehicles": veh_res.get("vehicles", []), "media": media_res.get("media", [])}

    if name == "get_active_policy":
        policy = get_active_policy(
            session, channel=str(args.get("channel") or "all"), language=str(args.get("language") or "all")
        )
        if policy is None:
            return {"ok": False, "error": "No active policy published"}
        return {
            "ok": True,
            "policy": {
                "id": str(policy.id),
                "name": policy.name,
                "version": policy.version,
                "system_instructions": policy.system_instructions,
                "max_discount_pct": float(policy.max_discount_pct or 0),
                "forbidden_terms": policy.forbidden_terms or [],
                "escalation_keywords": policy.escalation_keywords or [],
                "tool_permissions": policy.tool_permissions or {},
            },
        }

    if name == "upsert_crm_deal":
        phone = str(args.get("phone_whatsapp") or "").strip()[:32]
        if not phone:
            return {"ok": False, "error": "phone_whatsapp is required"}
        policy = get_active_policy(session)
        res, _ = execute_tool(
            "create_or_update_deal", args, session=session, policy=policy, phone_whatsapp=phone
        )
        return res

    if name == "create_after_sales_ticket":
        phone = str(args.get("phone_whatsapp") or "").strip()[:32]
        if not phone:
            return {"ok": False, "error": "phone_whatsapp is required"}
        policy = get_active_policy(session)
        res, _ = execute_tool(
            "create_support_ticket", args, session=session, policy=policy, phone_whatsapp=phone
        )
        return res

    return {"ok": False, "error": f"Unknown MCP tool: {name}"}


@router.get("/mcp/tools")
def list_mcp_tools(
    _caller: dict[str, Any] = Depends(require_mcp_auth),  # noqa: B008
) -> dict[str, Any]:
    return {"tools": MCP_TOOLS}


@router.post("/mcp/tools/{tool_name}")
async def call_mcp_tool_rest(
    tool_name: str,
    request: Request,
    _caller: dict[str, Any] = Depends(require_mcp_auth),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
    storage=Depends(get_storage),  # noqa: B008
) -> JSONResponse:
    try:
        args = await request.json()
    except ValueError:
        args = {}
    if not isinstance(args, dict):
        return JSONResponse(status_code=400, content={"ok": False, "error": "JSON object required"})
    res = await dispatch_mcp_tool(tool_name, args, session=session, storage=storage)
    status_code = 200 if res.get("ok") else 400
    return JSONResponse(status_code=status_code, content=res)


@router.post("/mcp")
async def mcp_jsonrpc_endpoint(
    request: Request,
    _caller: dict[str, Any] = Depends(require_mcp_auth),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
    storage=Depends(get_storage),  # noqa: B008
) -> JSONResponse:
    """Standard MCP JSON-RPC 2.0 Streamable HTTP endpoint."""
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse(
            status_code=400,
            content={"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
        )

    rpc_id = body.get("id")
    method = str(body.get("method") or "")
    params = body.get("params") or {}

    if method == "initialize":
        return JSONResponse(
            {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "truck-dede-mcp", "version": "2.0.0"},
                },
            }
        )
    if method in ("notifications/initialized", "ping"):
        return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "result": {}})
    if method == "tools/list":
        return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "result": {"tools": MCP_TOOLS}})
    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        tool_args = params.get("arguments") or {}
        if not isinstance(tool_args, dict):
            tool_args = {}
        res = await dispatch_mcp_tool(tool_name, tool_args, session=session, storage=storage)
        return JSONResponse(
            {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(res, default=str)}],
                    "isError": not bool(res.get("ok", True)),
                },
            }
        )
    return JSONResponse(
        status_code=400,
        content={
            "jsonrpc": "2.0",
            "id": rpc_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        },
    )
