"""CRM task routes."""

import logging
import uuid
from datetime import datetime

from app.crm.repo import (
    create_task,
    get_task,
    list_tasks,
    update_task,
)
from app.deps import get_session
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

router = APIRouter(prefix="/crm/tasks")
logger = logging.getLogger(__name__)


class TaskIn(BaseModel):
    contact_id: str | None = None
    deal_id: str | None = None
    type: str = "followup"
    title: str
    description: str | None = None
    due_at: datetime | None = None
    status: str = "open"
    owner_id: str = "sales"


class TaskPatch(BaseModel):
    contact_id: str | None = None
    deal_id: str | None = None
    type: str | None = None
    title: str | None = None
    description: str | None = None
    due_at: datetime | None = None
    status: str | None = None
    owner_id: str | None = None


class TaskOut(BaseModel):
    id: str
    contact_id: str | None = None
    deal_id: str | None = None
    type: str
    title: str
    description: str | None = None
    due_at: str | None = None
    status: str
    owner_id: str = "sales"
    attempts: int = 0
    last_error: str | None = None
    created_at: str | None = None
    completed_at: str | None = None


def _task_out(task) -> TaskOut:
    return TaskOut(
        id=str(task.id),
        contact_id=str(task.contact_id) if task.contact_id else None,
        deal_id=str(task.deal_id) if task.deal_id else None,
        type=task.type,
        title=task.title,
        description=task.description,
        due_at=task.due_at.isoformat() if task.due_at else None,
        status=task.status,
        owner_id=task.owner_id,
        attempts=task.attempts,
        last_error=task.last_error,
        created_at=task.created_at.isoformat() if task.created_at else None,
        completed_at=task.completed_at.isoformat() if task.completed_at else None,
    )


@router.get("")
def list_tasks_route(
    status: str | None = Query(None),
    owner: str | None = Query(None),
    overdue: bool = Query(False),
    limit: int = Query(50, ge=1, le=500),
    session: Session = Depends(get_session),
) -> JSONResponse:
    tasks = list_tasks(session, status=status, owner=owner, overdue=overdue, limit=limit)
    return JSONResponse([_task_out(t).model_dump() for t in tasks])


@router.post("", status_code=201)
def create_task_route(
    payload: TaskIn, session: Session = Depends(get_session)
) -> JSONResponse:
    task = create_task(session, payload.model_dump())
    return JSONResponse(_task_out(task).model_dump(), status_code=201)


@router.get("/{task_id}")
def get_task_route(
    task_id: uuid.UUID, session: Session = Depends(get_session)
) -> JSONResponse:
    task = get_task(session, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="task not found")
    return JSONResponse(_task_out(task).model_dump())


@router.put("/{task_id}")
def update_task_route(
    task_id: uuid.UUID, payload: TaskIn, session: Session = Depends(get_session)
) -> JSONResponse:
    task = update_task(session, task_id, payload.model_dump())
    if task is None:
        raise HTTPException(status_code=404, detail="task not found")
    return JSONResponse(_task_out(task).model_dump())


@router.patch("/{task_id}")
def patch_task_route(
    task_id: uuid.UUID, payload: TaskPatch, session: Session = Depends(get_session)
) -> JSONResponse:
    task = update_task(session, task_id, payload.model_dump(exclude_unset=True))
    if task is None:
        raise HTTPException(status_code=404, detail="task not found")
    return JSONResponse(_task_out(task).model_dump())
