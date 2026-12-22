"""Validated tool registry executed by the NVIDIA NIM Sales Agent."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload
from truckde_shared.models import Contact, Conversation, Deal, FollowUp, Vehicle

from app.agent.language import format_price
from app.models import ChatPolicy, SocialMediaAsset, SupportTicket
from app.policy.engine import is_tool_allowed

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_vehicles",
            "description": "Search available trucks/vehicles by make, model, city, fuel, or max price.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search keyword (e.g. Volvo, Tata, tipper, Pune)"},
                    "max_price": {"type": "number", "description": "Optional maximum price filter"},
                    "limit": {"type": "integer", "default": 3, "minimum": 1, "maximum": 5},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_vehicle_media",
            "description": "Fetch vehicle photos, videos, and connected social media Reels to send to the buyer.",
            "parameters": {
                "type": "object",
                "properties": {
                    "vehicle_id": {"type": "string", "description": "UUID of the vehicle"},
                    "query": {"type": "string", "description": "Keyword to match media titles/captions/tags"},
                    "media_type": {
                        "type": "string",
                        "enum": ["all", "image", "video", "reel"],
                        "default": "all",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_or_update_deal",
            "description": "Create or update a CRM sales deal when a buyer shares interest, budget, or timeline.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Short deal title (e.g. Volvo FH16 - Delhi)"},
                    "value_usd": {"type": "number", "description": "Estimated deal value"},
                    "stage": {
                        "type": "string",
                        "enum": ["New Lead", "Contacted", "Qualified", "Negotiation"],
                        "default": "Qualified",
                    },
                },
                "required": ["title"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "schedule_followup",
            "description": "Schedule a WhatsApp follow-up message for this buyer.",
            "parameters": {
                "type": "object",
                "properties": {
                    "template": {"type": "string", "default": "photo_request_followup"},
                    "hours_from_now": {"type": "integer", "default": 24, "minimum": 1, "maximum": 168},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_support_ticket",
            "description": "Open an after-sales support ticket for delivery, warranty, RC/documents, service, or complaints.",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "enum": ["delivery", "warranty", "documents", "service", "complaint", "refund", "general"],
                        "default": "general",
                    },
                    "subject": {"type": "string"},
                    "description": {"type": "string"},
                    "priority": {
                        "type": "string",
                        "enum": ["low", "normal", "high", "urgent"],
                        "default": "normal",
                    },
                },
                "required": ["subject"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "escalate_to_human",
            "description": "Pause AI replies and hand the conversation off to a human sales or support agent.",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "Why human takeover is requested"},
                },
                "required": ["reason"],
            },
        },
    },
]


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def execute_tool(
    name: str,
    args: dict[str, Any],
    *,
    session: Session,
    policy: ChatPolicy | None,
    phone_whatsapp: str,
    conversation: Conversation | None = None,
    currency: str = "INR",
    sandbox: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Execute one agent tool safely. Returns (tool_output, media_attachments)."""
    if not is_tool_allowed(name, policy):
        return {"ok": False, "error": f"Tool '{name}' is disabled by the active policy."}, []

    if name == "search_vehicles":
        return _tool_search_vehicles(session, args, currency=currency), []
    if name == "get_vehicle_media":
        return _tool_get_vehicle_media(session, args)
    if sandbox:
        return {"ok": True, "sandbox": True, "tool": name, "args": args}, []
    if name == "create_or_update_deal":
        return _tool_create_or_update_deal(session, args, phone_whatsapp), []
    if name == "schedule_followup":
        return _tool_schedule_followup(session, args, phone_whatsapp, conversation), []
    if name == "create_support_ticket":
        return _tool_create_support_ticket(session, args, phone_whatsapp), []
    if name == "escalate_to_human":
        return _tool_escalate_to_human(args, conversation), []
    return {"ok": False, "error": f"Unknown tool: {name}"}, []


def _tool_search_vehicles(
    session: Session, args: dict[str, Any], currency: str = "INR"
) -> dict[str, Any]:
    query = str(args.get("query") or "").strip()[:120]
    limit = max(1, min(5, int(args.get("limit") or 3)))
    stmt = (
        select(Vehicle)
        .options(selectinload(Vehicle.photos))
        .where(Vehicle.status == "available")
    )
    if query:
        escaped = f"%{_escape_like(query.lower())}%"
        tokens = [t for t in query.split()[:4] if len(t) >= 2]
        clauses = [
            Vehicle.make.ilike(escaped, escape="\\"),
            Vehicle.model.ilike(escaped, escape="\\"),
            Vehicle.location.ilike(escaped, escape="\\"),
            Vehicle.description.ilike(escaped, escape="\\"),
        ]
        for tok in tokens:
            pat = f"%{_escape_like(tok.lower())}%"
            clauses.extend(
                [
                    Vehicle.make.ilike(pat, escape="\\"),
                    Vehicle.model.ilike(pat, escape="\\"),
                    Vehicle.location.ilike(pat, escape="\\"),
                ]
            )
        stmt = stmt.where(or_(*clauses))
    max_price = args.get("max_price")
    if max_price is not None:
        try:
            stmt = stmt.where(Vehicle.price_usd <= float(max_price))
        except (TypeError, ValueError):
            pass
    vehicles = session.scalars(stmt.order_by(Vehicle.created_at.desc()).limit(limit)).all()
    items = [
        {
            "id": str(v.id),
            "name": f"{v.year} {v.make} {v.model}",
            "price": format_price(float(v.price_usd) if v.price_usd is not None else None, currency),
            "price_raw": float(v.price_usd) if v.price_usd is not None else None,
            "location": v.location,
            "condition": v.condition,
            "mileage_km": v.mileage_km,
            "photo_count": len(v.photos or []),
        }
        for v in vehicles
    ]
    return {"ok": True, "count": len(items), "vehicles": items}


def _tool_get_vehicle_media(
    session: Session, args: dict[str, Any]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    vehicle_id_raw = args.get("vehicle_id")
    query = str(args.get("query") or "").strip()[:120]
    media_type = str(args.get("media_type") or "all").lower()
    attachments: list[dict[str, Any]] = []

    vid: uuid.UUID | None = None
    if vehicle_id_raw:
        try:
            vid = uuid.UUID(str(vehicle_id_raw))
        except ValueError:
            vid = None

    # 1. Social media library (images, videos, Reels)
    stmt = select(SocialMediaAsset)
    if vid is not None:
        stmt = stmt.where(SocialMediaAsset.vehicle_id == vid)
    if media_type in ("image", "video", "reel"):
        stmt = stmt.where(SocialMediaAsset.media_type == media_type)
    if query and vid is None:
        pat = f"%{_escape_like(query.lower())}%"
        stmt = stmt.where(
            or_(
                SocialMediaAsset.title.ilike(pat, escape="\\"),
                SocialMediaAsset.caption.ilike(pat, escape="\\"),
            )
        )
    assets = session.scalars(stmt.order_by(SocialMediaAsset.created_at.desc()).limit(3)).all()
    for a in assets:
        url = a.mirrored_url or a.source_url or a.permalink
        attachments.append(
            {
                "id": str(a.id),
                "media_type": a.media_type,
                "platform": a.platform,
                "title": a.title or a.caption or f"{a.platform} {a.media_type}",
                "url": url,
                "thumbnail_url": a.thumbnail_url,
                "permalink": a.permalink,
                "size_bytes": a.size_bytes,
            }
        )

    # 2. Vehicle catalog photos & uploaded videos fallback
    if len(attachments) < 3:
        from truckde_shared.config import get_settings

        base_url = get_settings().studio_base_url.rstrip("/")
        vstmt = select(Vehicle).options(selectinload(Vehicle.photos))
        if vid is not None:
            vstmt = vstmt.where(Vehicle.id == vid)
        elif query:
            pat = f"%{_escape_like(query.lower())}%"
            vstmt = vstmt.where(
                or_(Vehicle.make.ilike(pat, escape="\\"), Vehicle.model.ilike(pat, escape="\\"))
            )
        v = session.scalars(vstmt.limit(1)).first()
        if v and v.photos:
            for p in v.photos:
                if len(attachments) >= 3:
                    break
                raw_url = p.url or ""
                is_vid = raw_url.lower().endswith((".mp4", ".mov", ".webm"))
                inferred_type = "video" if is_vid else "image"
                if media_type in ("image", "video") and inferred_type != media_type:
                    continue
                if media_type == "reel" and not is_vid:
                    continue
                abs_url = f"{base_url}{raw_url}" if raw_url.startswith("/") and base_url else raw_url
                attachments.append(
                    {
                        "id": str(p.id),
                        "media_type": inferred_type,
                        "platform": "upload",
                        "title": p.caption or f"{v.year} {v.make} {v.model}",
                        "url": abs_url,
                        "thumbnail_url": abs_url if not is_vid else None,
                        "permalink": None,
                        "size_bytes": None,
                    }
                )

    return {"ok": True, "count": len(attachments), "media": attachments}, attachments


def _ensure_contact(session: Session, phone_whatsapp: str) -> Contact:
    contact = session.execute(
        select(Contact).where(Contact.phone_whatsapp == phone_whatsapp)
    ).scalar_one_or_none()
    if contact is None:
        contact = Contact(phone_whatsapp=phone_whatsapp[:32], name="", lead_status="lead")
        session.add(contact)
        session.flush()
    return contact


def _tool_create_or_update_deal(
    session: Session, args: dict[str, Any], phone_whatsapp: str
) -> dict[str, Any]:
    contact = _ensure_contact(session, phone_whatsapp)
    title = str(args.get("title") or "Truck inquiry").strip()[:255]
    stage = str(args.get("stage") or "Qualified")
    if stage not in ("New Lead", "Contacted", "Qualified", "Negotiation"):
        stage = "Qualified"
    value = args.get("value_usd")
    deal = session.execute(
        select(Deal).where(Deal.contact_id == contact.id, Deal.status == "open")
    ).scalars().first()
    if deal is None:
        deal = Deal(
            contact_id=contact.id,
            title=title,
            stage=stage,
            value_usd=float(value) if value is not None else 0,
            status="open",
        )
        session.add(deal)
    else:
        deal.title = title
        deal.stage = stage
        if value is not None:
            deal.value_usd = float(value)
        deal.updated_at = datetime.now(UTC)
    session.commit()
    session.refresh(deal)
    return {"ok": True, "deal_id": str(deal.id), "stage": deal.stage}


def _tool_schedule_followup(
    session: Session,
    args: dict[str, Any],
    phone_whatsapp: str,
    conversation: Conversation | None,
) -> dict[str, Any]:
    hours = max(1, min(168, int(args.get("hours_from_now") or 24)))
    template = str(args.get("template") or "photo_request_followup")[:64]
    fu = FollowUp(
        conversation_id=conversation.id if conversation else None,
        phone_whatsapp=phone_whatsapp[:32],
        template=template,
        scheduled_at=datetime.now(UTC) + timedelta(hours=hours),
        status="pending",
    )
    session.add(fu)
    session.commit()
    session.refresh(fu)
    return {"ok": True, "follow_up_id": str(fu.id), "scheduled_in_hours": hours}


def _tool_create_support_ticket(
    session: Session, args: dict[str, Any], phone_whatsapp: str
) -> dict[str, Any]:
    contact = _ensure_contact(session, phone_whatsapp)
    category = str(args.get("category") or "general")
    if category not in ("delivery", "warranty", "documents", "service", "complaint", "refund", "general"):
        category = "general"
    priority = str(args.get("priority") or "normal")
    if priority not in ("low", "normal", "high", "urgent"):
        priority = "normal"
    ticket = SupportTicket(
        ticket_number=f"TD-{uuid.uuid4().hex[:6].upper()}",
        contact_id=contact.id,
        category=category,
        priority=priority,
        status="new",
        subject=str(args.get("subject") or "Customer support request")[:255],
        description=str(args.get("description") or "")[:2000] or None,
        sla_due_at=datetime.now(UTC) + timedelta(hours=24),
    )
    session.add(ticket)
    session.commit()
    session.refresh(ticket)
    return {"ok": True, "ticket_number": ticket.ticket_number, "ticket_id": str(ticket.id)}


def _tool_escalate_to_human(
    args: dict[str, Any], conversation: Conversation | None
) -> dict[str, Any]:
    if conversation is not None:
        conversation.ai_paused = True
    return {"ok": True, "escalated": True, "reason": str(args.get("reason") or "human requested")}
