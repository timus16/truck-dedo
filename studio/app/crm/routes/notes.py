"""CRM note routes."""

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.crm.repo import create_note, get_contact, list_notes
from app.deps import get_session

router = APIRouter(prefix="/crm/notes")
logger = logging.getLogger(__name__)


class NoteIn(BaseModel):
    body: str
    author: str = "sales"


class NoteOut(BaseModel):
    id: str
    contact_id: str
    body: str
    author: str
    created_at: str | None = None


def _note_out(note) -> NoteOut:
    return NoteOut(
        id=str(note.id),
        contact_id=str(note.contact_id),
        body=note.body,
        author=note.author,
        created_at=note.created_at.isoformat() if note.created_at else None,
    )


@router.get("/{contact_id}")
def list_notes_route(
    contact_id: uuid.UUID, session: Session = Depends(get_session)
) -> JSONResponse:
    contact = get_contact(session, contact_id)
    if contact is None:
        raise HTTPException(status_code=404, detail="contact not found")
    notes = list_notes(session, contact_id)
    return JSONResponse([_note_out(n).model_dump() for n in notes])


@router.post("/{contact_id}", status_code=201)
def create_note_route(
    contact_id: uuid.UUID, payload: NoteIn, session: Session = Depends(get_session)
) -> JSONResponse:
    contact = get_contact(session, contact_id)
    if contact is None:
        raise HTTPException(status_code=404, detail="contact not found")
    note = create_note(session, contact_id, payload.body, payload.author)
    return JSONResponse(_note_out(note).model_dump(), status_code=201)
