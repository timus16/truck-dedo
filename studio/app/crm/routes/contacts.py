"""CRM contact routes."""

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.crm.repo import (
    activity,
    create_contact,
    delete_contact,
    get_contact,
    list_contacts,
    update_contact,
)
from app.deps import get_session

router = APIRouter(prefix="/crm/contacts")
logger = logging.getLogger(__name__)


class ContactIn(BaseModel):
    phone_whatsapp: str
    name: str | None = None
    email: str | None = None
    company: str | None = None
    tags: list[str] = Field(default_factory=list)
    owner_id: str = "sales"
    lead_status: str = "lead"


class ContactOut(BaseModel):
    id: str
    phone_whatsapp: str
    name: str | None = None
    email: str | None = None
    company: str | None = None
    tags: list[str] = []
    owner_id: str = "sales"
    lead_status: str = "lead"
    created_at: str | None = None
    updated_at: str | None = None


def _contact_out(contact) -> ContactOut:
    return ContactOut(
        id=str(contact.id),
        phone_whatsapp=contact.phone_whatsapp,
        name=contact.name,
        email=contact.email,
        company=contact.company,
        tags=list(contact.tags or []),
        owner_id=contact.owner_id,
        lead_status=contact.lead_status,
        created_at=contact.created_at.isoformat() if contact.created_at else None,
        updated_at=contact.updated_at.isoformat() if contact.updated_at else None,
    )


@router.get("")
def list_contacts_route(
    q: str | None = Query(None),
    tag: str | None = Query(None),
    lead_status: str | None = Query(None),
    owner: str | None = Query(None),
    limit: int = Query(50, ge=1, le=500),
    session: Session = Depends(get_session),
) -> JSONResponse:
    contacts = list_contacts(
        session, q=q, tag=tag, lead_status=lead_status, owner=owner, limit=limit
    )
    return JSONResponse([_contact_out(c).model_dump() for c in contacts])


@router.post("", status_code=201)
def create_contact_route(
    payload: ContactIn, session: Session = Depends(get_session)
) -> JSONResponse:
    contact = create_contact(session, payload.model_dump())
    return JSONResponse(_contact_out(contact).model_dump(), status_code=201)


@router.get("/{contact_id}")
def get_contact_route(
    contact_id: uuid.UUID, session: Session = Depends(get_session)
) -> JSONResponse:
    contact = get_contact(session, contact_id)
    if contact is None:
        raise HTTPException(status_code=404, detail="contact not found")
    return JSONResponse(_contact_out(contact).model_dump())


@router.put("/{contact_id}")
def update_contact_route(
    contact_id: uuid.UUID, payload: ContactIn, session: Session = Depends(get_session)
) -> JSONResponse:
    contact = update_contact(session, contact_id, payload.model_dump())
    if contact is None:
        raise HTTPException(status_code=404, detail="contact not found")
    return JSONResponse(_contact_out(contact).model_dump())


@router.delete("/{contact_id}", status_code=204)
def delete_contact_route(
    contact_id: uuid.UUID, session: Session = Depends(get_session)
) -> Response:
    ok = delete_contact(session, contact_id)
    if not ok:
        raise HTTPException(status_code=404, detail="contact not found")
    return Response(status_code=204)


@router.get("/{contact_id}/activity")
def contact_activity_route(
    contact_id: uuid.UUID, session: Session = Depends(get_session)
) -> JSONResponse:
    contact = get_contact(session, contact_id)
    if contact is None:
        raise HTTPException(status_code=404, detail="contact not found")
    items = activity(session, contact_id)
    out = []
    for it in items:
        out.append(
            {
                "type": it["type"],
                "text": it["text"],
                "created_at": it["created_at"].isoformat() if it["created_at"] else None,
                "direction": it["direction"],
            }
        )
    return JSONResponse(out)
