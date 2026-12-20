"""CRM deal routes."""

import logging
import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.crm.repo import (
    create_deal,
    get_deal,
    list_deals,
    pipeline,
    update_deal,
)
from app.deps import get_session

router = APIRouter(prefix="/crm/deals")
logger = logging.getLogger(__name__)


class DealIn(BaseModel):
    contact_id: str | None = None
    title: str
    value_usd: float = 0.0
    stage: str = "New Lead"
    status: str = "open"
    expected_close: date | None = None
    owner_id: str = "sales"


class DealOut(BaseModel):
    id: str
    contact_id: str | None = None
    contact: str | None = None
    title: str
    value_usd: float
    stage: str
    status: str
    expected_close: str | None = None
    owner_id: str = "sales"
    created_at: str | None = None
    updated_at: str | None = None


def _deal_out(deal) -> DealOut:
    return DealOut(
        id=str(deal.id),
        contact_id=str(deal.contact_id) if deal.contact_id else None,
        contact=deal.contact.name if deal.contact else None,
        title=deal.title,
        value_usd=float(deal.value_usd),
        stage=deal.stage,
        status=deal.status,
        expected_close=deal.expected_close.isoformat() if deal.expected_close else None,
        owner_id=deal.owner_id,
        created_at=deal.created_at.isoformat() if deal.created_at else None,
        updated_at=deal.updated_at.isoformat() if deal.updated_at else None,
    )


@router.get("")
def list_deals_route(
    stage: str | None = Query(None),
    status: str | None = Query(None),
    owner: str | None = Query(None),
    contact_id: str | None = Query(None),
    limit: int = Query(50, ge=1, le=500),
    session: Session = Depends(get_session),
) -> JSONResponse:
    cid = uuid.UUID(contact_id) if contact_id else None
    deals = list_deals(
        session,
        stage=stage,
        status=status,
        owner=owner,
        contact_id=cid,
        limit=limit,
    )
    return JSONResponse([_deal_out(d).model_dump() for d in deals])


@router.get("/pipeline")
def pipeline_route(session: Session = Depends(get_session)) -> JSONResponse:
    data = pipeline(session)
    out = []
    for entry in data:
        stage = entry["stage"]
        out.append(
            {
                "stage": {
                    "id": str(stage.id),
                    "name": stage.name,
                    "sort_order": stage.sort_order,
                    "color": stage.color,
                },
                "deals": [_deal_out(d).model_dump() for d in entry["deals"]],
            }
        )
    return JSONResponse(out)


@router.post("", status_code=201)
def create_deal_route(
    payload: DealIn, session: Session = Depends(get_session)
) -> JSONResponse:
    deal = create_deal(session, payload.model_dump())
    return JSONResponse(_deal_out(deal).model_dump(), status_code=201)


@router.get("/{deal_id}")
def get_deal_route(
    deal_id: uuid.UUID, session: Session = Depends(get_session)
) -> JSONResponse:
    deal = get_deal(session, deal_id)
    if deal is None:
        raise HTTPException(status_code=404, detail="deal not found")
    return JSONResponse(_deal_out(deal).model_dump())


@router.put("/{deal_id}")
def update_deal_route(
    deal_id: uuid.UUID, payload: DealIn, session: Session = Depends(get_session)
) -> JSONResponse:
    deal = update_deal(session, deal_id, payload.model_dump())
    if deal is None:
        raise HTTPException(status_code=404, detail="deal not found")
    return JSONResponse(_deal_out(deal).model_dump())
