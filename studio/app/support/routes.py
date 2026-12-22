"""After-Sales Support Desk routes: tickets, SLA, WhatsApp replies, CSAT, and milestones."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload
from starlette.concurrency import run_in_threadpool
from truckde_shared.config import get_settings
from truckde_shared.models import Contact
from truckde_shared.whatsapp import WhatsAppClient

from app.auth import get_current_user
from app.deps import get_session
from app.models import AfterSalesEvent, SupportTicket, TicketMessage
from app.repo import create_outbound_event, upsert_conversation

router = APIRouter(prefix="/support", tags=["support"])

VALID_CATEGORIES = ("delivery", "warranty", "documents", "service", "complaint", "refund", "general")
VALID_PRIORITIES = ("low", "normal", "high", "urgent")
VALID_STATUSES = ("new", "in_progress", "waiting_customer", "resolved", "closed")


class TicketIn(BaseModel):
    contact_id: str | None = None
    deal_id: str | None = None
    vehicle_id: str | None = None
    category: str = Field(default="general")
    priority: str = Field(default="normal")
    subject: str = Field(min_length=1, max_length=255)
    description: str | None = None
    assigned_to: str = Field(default="support", max_length=80)
    sla_hours: int = Field(default=24, ge=1, le=720)


class TicketPatch(BaseModel):
    status: str | None = None
    priority: str | None = None
    category: str | None = None
    assigned_to: str | None = None
    subject: str | None = None
    description: str | None = None


class TicketMessageIn(BaseModel):
    body: str = Field(min_length=1, max_length=4000)
    is_internal: bool = False
    send_whatsapp: bool = True


class CsatIn(BaseModel):
    score: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=1000)


class MilestoneIn(BaseModel):
    deal_id: str | None = None
    contact_id: str | None = None
    milestone: str = Field(min_length=1, max_length=64)
    notes: str | None = None
    due_at: datetime | None = None


class MilestonePatch(BaseModel):
    status: str = Field(pattern="^(pending|completed|overdue)$")
    notes: str | None = None


def _parse_uuid(raw: str | None, field: str) -> uuid.UUID | None:
    if not raw:
        return None
    try:
        return uuid.UUID(raw)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid {field}") from exc


def _ticket_out(t: SupportTicket, include_messages: bool = False) -> dict[str, Any]:
    now = datetime.now(UTC)
    sla_breached = False
    if t.sla_due_at and t.status not in ("resolved", "closed"):
        due = t.sla_due_at if t.sla_due_at.tzinfo else t.sla_due_at.replace(tzinfo=UTC)
        sla_breached = due < now
    out = {
        "id": str(t.id),
        "ticket_number": t.ticket_number,
        "contact_id": str(t.contact_id) if t.contact_id else None,
        "contact_name": t.contact.name if t.contact else None,
        "contact_phone": t.contact.phone_whatsapp if t.contact else None,
        "deal_id": str(t.deal_id) if t.deal_id else None,
        "vehicle_id": str(t.vehicle_id) if t.vehicle_id else None,
        "category": t.category,
        "priority": t.priority,
        "status": t.status,
        "subject": t.subject,
        "description": t.description,
        "assigned_to": t.assigned_to,
        "sla_due_at": t.sla_due_at,
        "sla_breached": sla_breached,
        "resolved_at": t.resolved_at,
        "csat_score": t.csat_score,
        "csat_comment": t.csat_comment,
        "created_at": t.created_at,
        "updated_at": t.updated_at,
    }
    if include_messages:
        out["messages"] = [
            {
                "id": str(m.id),
                "sender_type": m.sender_type,
                "sender_name": m.sender_name,
                "body": m.body,
                "is_internal": m.is_internal,
                "created_at": m.created_at,
            }
            for m in sorted(t.messages or [], key=lambda x: x.created_at or now)
        ]
    return out


@router.get("/summary")
def support_summary(
    _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> dict[str, Any]:
    now = datetime.now(UTC)
    tickets = session.scalars(select(SupportTicket)).all()
    open_count = sum(1 for t in tickets if t.status not in ("resolved", "closed"))
    resolved_count = sum(1 for t in tickets if t.status in ("resolved", "closed"))
    breached = 0
    for t in tickets:
        if t.sla_due_at and t.status not in ("resolved", "closed"):
            due = t.sla_due_at if t.sla_due_at.tzinfo else t.sla_due_at.replace(tzinfo=UTC)
            if due < now:
                breached += 1
    avg_csat = session.execute(
        select(func.avg(SupportTicket.csat_score)).where(SupportTicket.csat_score.is_not(None))
    ).scalar()
    return {
        "total": len(tickets),
        "open": open_count,
        "resolved": resolved_count,
        "sla_breached": breached,
        "avg_csat": round(float(avg_csat), 2) if avg_csat is not None else None,
    }


@router.get("/tickets")
def list_tickets(
    status: str | None = None,
    category: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> list[dict[str, Any]]:
    stmt = select(SupportTicket).options(selectinload(SupportTicket.contact))
    if status:
        stmt = stmt.where(SupportTicket.status == status)
    if category:
        stmt = stmt.where(SupportTicket.category == category)
    rows = session.scalars(stmt.order_by(SupportTicket.created_at.desc()).limit(limit)).all()
    return [_ticket_out(t) for t in rows]


@router.post("/tickets", status_code=201)
def create_ticket(
    payload: TicketIn,
    _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> dict[str, Any]:
    if payload.category not in VALID_CATEGORIES:
        raise HTTPException(status_code=400, detail=f"Invalid category: {payload.category}")
    if payload.priority not in VALID_PRIORITIES:
        raise HTTPException(status_code=400, detail=f"Invalid priority: {payload.priority}")
    now = datetime.now(UTC)
    ticket = SupportTicket(
        ticket_number=f"TD-{uuid.uuid4().hex[:6].upper()}",
        contact_id=_parse_uuid(payload.contact_id, "contact_id"),
        deal_id=_parse_uuid(payload.deal_id, "deal_id"),
        vehicle_id=_parse_uuid(payload.vehicle_id, "vehicle_id"),
        category=payload.category,
        priority=payload.priority,
        status="new",
        subject=payload.subject,
        description=payload.description,
        assigned_to=payload.assigned_to,
        sla_due_at=now + timedelta(hours=payload.sla_hours),
    )
    session.add(ticket)
    session.commit()
    session.refresh(ticket)
    return _ticket_out(ticket)


@router.get("/tickets/{ticket_id}")
def get_ticket(
    ticket_id: str,
    _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> dict[str, Any]:
    tid = _parse_uuid(ticket_id, "ticket_id")
    ticket = session.execute(
        select(SupportTicket)
        .options(selectinload(SupportTicket.contact), selectinload(SupportTicket.messages))
        .where(SupportTicket.id == tid)
    ).scalar_one_or_none()
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found")
    return _ticket_out(ticket, include_messages=True)


@router.patch("/tickets/{ticket_id}")
def patch_ticket(
    ticket_id: str,
    payload: TicketPatch,
    _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> dict[str, Any]:
    tid = _parse_uuid(ticket_id, "ticket_id")
    ticket = session.get(SupportTicket, tid)
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found")
    data = payload.model_dump(exclude_unset=True)
    if "status" in data and data["status"] not in VALID_STATUSES:
        raise HTTPException(status_code=400, detail=f"Invalid status: {data['status']}")
    if "priority" in data and data["priority"] not in VALID_PRIORITIES:
        raise HTTPException(status_code=400, detail=f"Invalid priority: {data['priority']}")
    if "category" in data and data["category"] not in VALID_CATEGORIES:
        raise HTTPException(status_code=400, detail=f"Invalid category: {data['category']}")
    for k, v in data.items():
        setattr(ticket, k, v)
    now = datetime.now(UTC)
    ticket.updated_at = now
    if data.get("status") in ("resolved", "closed") and ticket.resolved_at is None:
        ticket.resolved_at = now
    session.commit()
    session.refresh(ticket)
    return _ticket_out(ticket)


@router.post("/tickets/{ticket_id}/messages", status_code=201)
async def add_ticket_message(
    ticket_id: str,
    payload: TicketMessageIn,
    user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> dict[str, Any]:
    tid = _parse_uuid(ticket_id, "ticket_id")
    ticket = session.execute(
        select(SupportTicket)
        .options(selectinload(SupportTicket.contact))
        .where(SupportTicket.id == tid)
    ).scalar_one_or_none()
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found")
    msg = TicketMessage(
        ticket_id=ticket.id,
        sender_type="agent",
        sender_name=user.get("name") or user.get("email") or "support",
        body=payload.body,
        is_internal=payload.is_internal,
    )
    session.add(msg)
    ticket.updated_at = datetime.now(UTC)
    session.commit()
    session.refresh(msg)

    sent_whatsapp = False
    if not payload.is_internal and payload.send_whatsapp and ticket.contact and ticket.contact.phone_whatsapp:
        settings = get_settings()
        wa = WhatsAppClient(
            settings.whatsapp_token,
            settings.whatsapp_phone_number_id,
            settings.whatsapp_graph_version,
        )
        text = f"[{ticket.ticket_number}] {payload.body}"
        await run_in_threadpool(wa.send_text, ticket.contact.phone_whatsapp, text)
        conv = upsert_conversation(session, ticket.contact.phone_whatsapp)
        create_outbound_event(session, conv, text, channel="whatsapp")
        sent_whatsapp = True

    return {
        "id": str(msg.id),
        "ticket_id": str(msg.ticket_id),
        "sender_name": msg.sender_name,
        "body": msg.body,
        "is_internal": msg.is_internal,
        "sent_whatsapp": sent_whatsapp,
        "created_at": msg.created_at,
    }


@router.post("/tickets/{ticket_id}/resolve")
async def resolve_ticket(
    ticket_id: str,
    send_csat: bool = Query(default=True),
    _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> dict[str, Any]:
    tid = _parse_uuid(ticket_id, "ticket_id")
    ticket = session.execute(
        select(SupportTicket)
        .options(selectinload(SupportTicket.contact))
        .where(SupportTicket.id == tid)
    ).scalar_one_or_none()
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found")
    now = datetime.now(UTC)
    ticket.status = "resolved"
    ticket.resolved_at = now
    ticket.updated_at = now
    session.commit()

    csat_sent = False
    if send_csat and ticket.contact and ticket.contact.phone_whatsapp:
        settings = get_settings()
        wa = WhatsAppClient(
            settings.whatsapp_token,
            settings.whatsapp_phone_number_id,
            settings.whatsapp_graph_version,
        )
        csat_text = (
            f"Your support ticket {ticket.ticket_number} ({ticket.subject}) has been resolved! "
            "How would you rate our support from 1 (poor) to 5 (excellent)?"
        )
        await run_in_threadpool(wa.send_text, ticket.contact.phone_whatsapp, csat_text)
        csat_sent = True

    return {"ok": True, "status": "resolved", "csat_sent": csat_sent, "ticket": _ticket_out(ticket)}


@router.post("/tickets/{ticket_id}/csat")
def record_csat(
    ticket_id: str,
    payload: CsatIn,
    session: Session = Depends(get_session),  # noqa: B008
) -> dict[str, Any]:
    tid = _parse_uuid(ticket_id, "ticket_id")
    ticket = session.get(SupportTicket, tid)
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found")
    ticket.csat_score = payload.score
    ticket.csat_comment = payload.comment
    ticket.updated_at = datetime.now(UTC)
    session.commit()
    return {"ok": True, "csat_score": ticket.csat_score}


@router.get("/events")
def list_after_sales_events(
    deal_id: str | None = None,
    _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> list[dict[str, Any]]:
    stmt = select(AfterSalesEvent)
    if deal_id:
        stmt = stmt.where(AfterSalesEvent.deal_id == _parse_uuid(deal_id, "deal_id"))
    rows = session.scalars(stmt.order_by(AfterSalesEvent.created_at.desc()).limit(100)).all()
    return [
        {
            "id": str(r.id),
            "deal_id": str(r.deal_id) if r.deal_id else None,
            "contact_id": str(r.contact_id) if r.contact_id else None,
            "milestone": r.milestone,
            "status": r.status,
            "notes": r.notes,
            "due_at": r.due_at,
            "completed_at": r.completed_at,
            "created_at": r.created_at,
        }
        for r in rows
    ]


@router.post("/events", status_code=201)
def create_after_sales_event(
    payload: MilestoneIn,
    _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> dict[str, Any]:
    cid = _parse_uuid(payload.contact_id, "contact_id")
    if cid is not None and session.get(Contact, cid) is None:
        raise HTTPException(status_code=404, detail="Contact not found")
    ev = AfterSalesEvent(
        deal_id=_parse_uuid(payload.deal_id, "deal_id"),
        contact_id=cid,
        milestone=payload.milestone,
        notes=payload.notes,
        due_at=payload.due_at,
        status="pending",
    )
    session.add(ev)
    session.commit()
    session.refresh(ev)
    return {
        "id": str(ev.id),
        "deal_id": str(ev.deal_id) if ev.deal_id else None,
        "contact_id": str(ev.contact_id) if ev.contact_id else None,
        "milestone": ev.milestone,
        "status": ev.status,
        "notes": ev.notes,
        "due_at": ev.due_at,
        "completed_at": ev.completed_at,
    }


@router.patch("/events/{event_id}")
def patch_after_sales_event(
    event_id: str,
    payload: MilestonePatch,
    _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> dict[str, Any]:
    eid = _parse_uuid(event_id, "event_id")
    ev = session.get(AfterSalesEvent, eid)
    if ev is None:
        raise HTTPException(status_code=404, detail="After-sales event not found")
    ev.status = payload.status
    if payload.notes is not None:
        ev.notes = payload.notes
    if payload.status == "completed":
        ev.completed_at = datetime.now(UTC)
    session.commit()
    return {"id": str(ev.id), "status": ev.status, "completed_at": ev.completed_at}
