"""CRM broadcast routes."""

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.crm.repo import (
    create_broadcast,
    create_broadcast_recipients,
    list_broadcast_recipients,
    list_contacts,
)
from app.deps import get_session

router = APIRouter(prefix="/crm/broadcast")
logger = logging.getLogger(__name__)


class BroadcastIn(BaseModel):
    message: str
    contact_ids: list[str] = Field(default_factory=list)
    tag: str | None = None


@router.post("")
def create_broadcast_route(
    payload: BroadcastIn, session: Session = Depends(get_session)
) -> JSONResponse:
    contact_ids = list(payload.contact_ids)
    tag = payload.tag
    if not contact_ids and not tag:
        contacts = list_contacts(session, limit=1000)
        contact_ids = [str(c.id) for c in contacts]
    elif tag and not contact_ids:
        contacts = list_contacts(session, tag=tag, limit=1000)
        contact_ids = [str(c.id) for c in contacts]

    broadcast = create_broadcast(session, payload.message, sent_by="sales")
    recipients = create_broadcast_recipients(session, broadcast.id, contact_ids)
    broadcast.total = len(recipients)
    session.commit()

    return JSONResponse(
        {
            "broadcast_id": str(broadcast.id),
            "total": len(recipients),
            "sent": 0,
            "failed": 0,
            "recipients": [
                {
                    "id": str(r.id),
                    "broadcast_id": str(r.broadcast_id),
                    "contact_id": str(r.contact_id),
                    "status": r.status,
                    "error": r.error,
                }
                for r in recipients
            ],
        }
    )


@router.get("/{broadcast_id}/recipients")
def list_broadcast_recipients_route(
    broadcast_id: uuid.UUID, session: Session = Depends(get_session)
) -> JSONResponse:
    recipients = list_broadcast_recipients(session, broadcast_id)
    return JSONResponse(
        [
            {
                "id": str(r.id),
                "broadcast_id": str(r.broadcast_id),
                "contact_id": str(r.contact_id),
                "status": r.status,
                "error": r.error,
            }
            for r in recipients
        ]
    )
