"""CRUD helpers for the WhatsApp CRM module.

All functions take a SQLAlchemy ``Session`` and commit it, mirroring the
pattern used by :mod:`app.repo`. Sessions are supplied by callers (typically
the FastAPI ``get_session`` dependency).
"""

import logging
from datetime import UTC, datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload
from truckde_shared.models import (
    Broadcast,
    BroadcastRecipient,
    Contact,
    Conversation,
    Deal,
    DealStage,
    MessageEvent,
    Note,
    Task,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Contacts
# ---------------------------------------------------------------------------

def list_contacts(
    session: Session,
    q: str | None = None,
    tag: str | None = None,
    lead_status: str | None = None,
    owner: str | None = None,
    limit: int = 50,
) -> list[Contact]:
    stmt = select(Contact)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(
            (Contact.name.ilike(like))
            | (Contact.phone_whatsapp.ilike(like))
            | (Contact.company.ilike(like))
        )
    if lead_status:
        stmt = stmt.where(Contact.lead_status == lead_status)
    if owner:
        stmt = stmt.where(Contact.owner_id == owner)
    stmt = stmt.order_by(Contact.created_at.desc())
    rows = list(session.scalars(stmt).all())
    if tag:
        rows = [c for c in rows if tag in (c.tags or [])]
    limit = max(1, min(500, limit))
    return rows[:limit]


def get_contact(session: Session, contact_id: UUID) -> Contact | None:
    return session.get(Contact, contact_id)


def create_contact(session: Session, data: dict) -> Contact:
    contact = Contact(
        phone_whatsapp=data["phone_whatsapp"],
        name=data.get("name"),
        email=data.get("email"),
        company=data.get("company"),
        tags=list(data.get("tags") or []),
        owner_id=data.get("owner_id", "sales"),
        lead_status=data.get("lead_status", "lead"),
    )
    session.add(contact)
    session.commit()
    session.refresh(contact)
    return contact


def update_contact(session: Session, contact_id: UUID, data: dict) -> Contact | None:
    contact = session.get(Contact, contact_id)
    if contact is None:
        return None
    for field in ("phone_whatsapp", "name", "email", "company", "owner_id", "lead_status"):
        if field in data:
            setattr(contact, field, data[field])
    if "tags" in data:
        contact.tags = list(data["tags"] or [])
    contact.updated_at = datetime.now(UTC)
    session.commit()
    session.refresh(contact)
    return contact


def delete_contact(session: Session, contact_id: UUID) -> bool:
    contact = session.get(Contact, contact_id)
    if contact is None:
        return False
    session.delete(contact)
    session.commit()
    return True


# ---------------------------------------------------------------------------
# Deal stages & deals
# ---------------------------------------------------------------------------

def list_deal_stages(session: Session) -> list[DealStage]:
    stmt = select(DealStage).order_by(DealStage.sort_order.asc(), DealStage.name.asc())
    return list(session.scalars(stmt).all())


def list_deals(
    session: Session,
    stage: str | None = None,
    status: str | None = None,
    owner: str | None = None,
    contact_id: UUID | None = None,
    limit: int = 50,
) -> list[Deal]:
    stmt = select(Deal).options(joinedload(Deal.contact))
    if stage:
        stmt = stmt.where(Deal.stage == stage)
    if status:
        stmt = stmt.where(Deal.status == status)
    if owner:
        stmt = stmt.where(Deal.owner_id == owner)
    if contact_id is not None:
        stmt = stmt.where(Deal.contact_id == contact_id)
    stmt = stmt.order_by(Deal.created_at.desc()).limit(max(1, min(500, limit)))
    return list(session.scalars(stmt).all())


def get_deal(session: Session, deal_id: UUID) -> Deal | None:
    return session.get(Deal, deal_id)


def create_deal(session: Session, data: dict) -> Deal:
    deal = Deal(
        contact_id=UUID(data["contact_id"]) if data.get("contact_id") else None,
        title=data["title"],
        value_usd=data.get("value_usd", 0),
        stage=data.get("stage", "New Lead"),
        status=data.get("status", "open"),
        expected_close=data.get("expected_close"),
        owner_id=data.get("owner_id", "sales"),
    )
    session.add(deal)
    session.commit()
    session.refresh(deal)
    return deal


def update_deal(session: Session, deal_id: UUID, data: dict) -> Deal | None:
    deal = session.get(Deal, deal_id)
    if deal is None:
        return None
    for field in ("title", "value_usd", "stage", "status", "owner_id"):
        if field in data:
            setattr(deal, field, data[field])
    if "contact_id" in data:
        deal.contact_id = UUID(data["contact_id"]) if data["contact_id"] else None
    if "expected_close" in data:
        deal.expected_close = data["expected_close"]
    deal.updated_at = datetime.now(UTC)
    session.commit()
    session.refresh(deal)
    return deal


def pipeline(session: Session) -> list[dict]:
    stages = list_deal_stages(session)
    result: list[dict] = []
    for stage in stages:
        deals = list_deals(session, stage=stage.name, limit=500)
        result.append({"stage": stage, "deals": deals})
    return result


# ---------------------------------------------------------------------------
# Tasks
# ---------------------------------------------------------------------------

def list_tasks(
    session: Session,
    status: str | None = None,
    owner: str | None = None,
    overdue: bool = False,
    limit: int = 50,
) -> list[Task]:
    stmt = select(Task)
    if status:
        stmt = stmt.where(Task.status == status)
    if owner:
        stmt = stmt.where(Task.owner_id == owner)
    if overdue:
        now = datetime.now(UTC)
        stmt = stmt.where(
            Task.due_at.is_not(None), Task.due_at < now, Task.status != "done"
        )
    stmt = stmt.order_by(Task.due_at.asc().nullslast(), Task.created_at.desc()).limit(
        max(1, min(500, limit))
    )
    return list(session.scalars(stmt).all())


def get_task(session: Session, task_id: UUID) -> Task | None:
    return session.get(Task, task_id)


def create_task(session: Session, data: dict) -> Task:
    task = Task(
        contact_id=UUID(data["contact_id"]) if data.get("contact_id") else None,
        deal_id=UUID(data["deal_id"]) if data.get("deal_id") else None,
        type=data.get("type", "followup"),
        title=data["title"],
        description=data.get("description"),
        due_at=data.get("due_at"),
        status=data.get("status", "open"),
        owner_id=data.get("owner_id", "sales"),
        created_at=datetime.now(timezone.utc),  # noqa: UP017
    )
    session.add(task)
    session.commit()
    session.refresh(task)
    return task


def update_task(session: Session, task_id: UUID, data: dict) -> Task | None:
    task = session.get(Task, task_id)
    if task is None:
        return None
    for field in ("type", "title", "description", "due_at", "owner_id"):
        if field in data:
            setattr(task, field, data[field])
    if "status" in data:
        task.status = data["status"]
    if task.status == "done":
        task.completed_at = datetime.now(timezone.utc)  # noqa: UP017
    elif task.completed_at is not None and task.status != "done":
        task.completed_at = None
    session.commit()
    session.refresh(task)
    return task


# ---------------------------------------------------------------------------
# Notes
# ---------------------------------------------------------------------------

def list_notes(session: Session, contact_id: UUID) -> list[Note]:
    stmt = (
        select(Note)
        .where(Note.contact_id == contact_id)
        .order_by(Note.created_at.desc())
    )
    return list(session.scalars(stmt).all())


def create_note(session: Session, contact_id: UUID, body: str, author: str) -> Note:
    note = Note(contact_id=contact_id, body=body, author=author)
    session.add(note)
    session.commit()
    session.refresh(note)
    return note


# ---------------------------------------------------------------------------
# Activity
# ---------------------------------------------------------------------------

def activity(session: Session, contact_id: UUID) -> list[dict]:
    items: list[dict] = []
    contact = session.get(Contact, contact_id)
    if contact is not None:
        rows = session.execute(
            select(MessageEvent)
            .join(MessageEvent.conversation)
            .where(Conversation.phone_whatsapp == contact.phone_whatsapp)
        ).scalars().all()
        for m in rows:
            items.append(
                {
                    "type": "message",
                    "text": m.text,
                    "created_at": m.created_at,
                    "direction": m.direction,
                }
            )
    for t in session.execute(select(Task).where(Task.contact_id == contact_id)).scalars().all():
        items.append(
            {
                "type": "task",
                "text": t.title,
                "created_at": t.created_at,
                "direction": "out",
            }
        )
    for n in session.execute(select(Note).where(Note.contact_id == contact_id)).scalars().all():
        items.append(
            {
                "type": "note",
                "text": n.body,
                "created_at": n.created_at,
                "direction": None,
            }
        )

    def _sort_key(item: dict) -> float:
        dt = item.get("created_at")
        if dt is None:
            return 0.0
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)  # noqa: UP017
        return dt.timestamp()

    items.sort(key=_sort_key, reverse=True)
    return items


# ---------------------------------------------------------------------------
# Broadcasts
# ---------------------------------------------------------------------------

def list_broadcasts(session: Session) -> list[Broadcast]:
    stmt = select(Broadcast).order_by(Broadcast.sent_at.desc().nullslast())
    return list(session.scalars(stmt).all())


def create_broadcast(session: Session, message: str, sent_by: str) -> Broadcast:
    broadcast = Broadcast(message=message, sent_by=sent_by, total=0, sent_count=0, failed_count=0)
    session.add(broadcast)
    session.commit()
    session.refresh(broadcast)
    return broadcast


def list_broadcast_recipients(session: Session, broadcast_id: UUID) -> list[BroadcastRecipient]:
    stmt = (
        select(BroadcastRecipient)
        .where(BroadcastRecipient.broadcast_id == broadcast_id)
        .order_by(BroadcastRecipient.id.asc())
    )
    return list(session.scalars(stmt).all())


def create_broadcast_recipients(
    session: Session, broadcast_id: UUID, contact_ids: list
) -> list[BroadcastRecipient]:
    recipients: list[BroadcastRecipient] = []
    for contact_id in contact_ids:
        try:
            cid = UUID(contact_id) if isinstance(contact_id, str) else contact_id
        except (ValueError, AttributeError, TypeError):
            logger.exception("Invalid contact id in broadcast recipients: %r", contact_id)
            continue
        recipient = BroadcastRecipient(
            broadcast_id=broadcast_id, contact_id=cid, status="pending"
        )
        session.add(recipient)
        recipients.append(recipient)
    session.commit()
    for r in recipients:
        session.refresh(r)
    return recipients
