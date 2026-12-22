"""REST routes for connected social accounts and the rich media library (images/videos/Reels)."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from truckde_shared.config import get_settings
from truckde_shared.whatsapp import WhatsAppClient

from app.auth import get_current_user, require_roles
from app.deps import get_async_client, get_session, get_storage
from app.models import SocialAccount, SocialMediaAsset
from app.repo import create_outbound_event, upsert_conversation
from app.social.sync import send_asset_to_whatsapp, sync_social_account

router = APIRouter(prefix="/social", tags=["social"])


class SocialAccountIn(BaseModel):
    platform: str = Field(pattern="^(instagram|facebook|whatsapp)$")
    account_name: str = Field(min_length=1, max_length=160)
    external_id: str = Field(min_length=1, max_length=160)
    access_token: str | None = Field(default=None, max_length=2000)


class MediaAssetIn(BaseModel):
    vehicle_id: str | None = None
    platform: str = Field(default="upload", pattern="^(instagram|facebook|upload)$")
    media_type: str = Field(default="reel", pattern="^(image|video|reel|carousel|document)$")
    title: str = Field(min_length=1, max_length=255)
    caption: str | None = None
    source_url: str | None = None
    thumbnail_url: str | None = None
    permalink: str | None = None
    tags: list[str] = Field(default_factory=list)
    language: str = Field(default="all", max_length=16)


class MediaAssetPatch(BaseModel):
    vehicle_id: str | None = None
    title: str | None = None
    caption: str | None = None
    tags: list[str] | None = None
    language: str | None = None


class SendMediaRequest(BaseModel):
    to: str = Field(min_length=5, max_length=32)
    caption: str | None = None


def _account_out(a: SocialAccount) -> dict[str, Any]:
    return {
        "id": str(a.id),
        "platform": a.platform,
        "account_name": a.account_name,
        "external_id": a.external_id,
        "has_token": bool(a.access_token),
        "status": a.status,
        "last_synced_at": a.last_synced_at,
        "created_at": a.created_at,
    }


def _asset_out(a: SocialMediaAsset) -> dict[str, Any]:
    return {
        "id": str(a.id),
        "social_account_id": str(a.social_account_id) if a.social_account_id else None,
        "vehicle_id": str(a.vehicle_id) if a.vehicle_id else None,
        "platform": a.platform,
        "external_media_id": a.external_media_id,
        "media_type": a.media_type,
        "title": a.title,
        "caption": a.caption,
        "url": a.mirrored_url or a.source_url or a.permalink,
        "source_url": a.source_url,
        "mirrored_url": a.mirrored_url,
        "thumbnail_url": a.thumbnail_url,
        "permalink": a.permalink,
        "duration_sec": a.duration_sec,
        "size_bytes": a.size_bytes,
        "tags": a.tags or [],
        "language": a.language,
        "created_at": a.created_at,
    }


@router.get("/accounts")
def list_accounts(
    _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> list[dict[str, Any]]:
    rows = session.scalars(select(SocialAccount).order_by(SocialAccount.created_at.desc())).all()
    return [_account_out(a) for a in rows]


@router.post("/accounts", status_code=201)
def create_account(
    payload: SocialAccountIn,
    _user: dict[str, Any] = Depends(require_roles("admin", "sales_manager")),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> dict[str, Any]:
    acct = SocialAccount(**payload.model_dump(), status="connected")
    session.add(acct)
    session.commit()
    session.refresh(acct)
    return _account_out(acct)


@router.post("/accounts/{account_id}/sync")
async def trigger_sync(
    account_id: str,
    mirror_media: bool = Query(default=True),
    _user: dict[str, Any] = Depends(require_roles("admin", "sales_manager")),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
    storage=Depends(get_storage),  # noqa: B008
) -> dict[str, Any]:
    try:
        aid = uuid.UUID(account_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid account_id") from exc
    acct = session.get(SocialAccount, aid)
    if acct is None:
        raise HTTPException(status_code=404, detail="Social account not found")
    settings = get_settings()
    return await sync_social_account(
        session,
        acct,
        storage=storage,
        api_version=settings.meta_api_version,
        mirror_media=mirror_media,
        http_client=get_async_client(),
    )


@router.get("/media")
def list_media(
    media_type: str | None = None,
    platform: str | None = None,
    vehicle_id: str | None = None,
    limit: int = Query(default=60, ge=1, le=200),
    _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> list[dict[str, Any]]:
    stmt = select(SocialMediaAsset)
    if media_type:
        stmt = stmt.where(SocialMediaAsset.media_type == media_type)
    if platform:
        stmt = stmt.where(SocialMediaAsset.platform == platform)
    if vehicle_id:
        try:
            stmt = stmt.where(SocialMediaAsset.vehicle_id == uuid.UUID(vehicle_id))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid vehicle_id") from exc
    rows = session.scalars(stmt.order_by(SocialMediaAsset.created_at.desc()).limit(limit)).all()
    return [_asset_out(a) for a in rows]


@router.post("/media", status_code=201)
def add_media_asset(
    payload: MediaAssetIn,
    _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> dict[str, Any]:
    vid = None
    if payload.vehicle_id:
        try:
            vid = uuid.UUID(payload.vehicle_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid vehicle_id") from exc
    asset = SocialMediaAsset(
        vehicle_id=vid,
        platform=payload.platform,
        external_media_id=f"manual_{uuid.uuid4().hex[:12]}",
        media_type=payload.media_type,
        title=payload.title,
        caption=payload.caption,
        source_url=payload.source_url,
        thumbnail_url=payload.thumbnail_url,
        permalink=payload.permalink,
        tags=payload.tags,
        language=payload.language,
    )
    session.add(asset)
    session.commit()
    session.refresh(asset)
    return _asset_out(asset)


@router.patch("/media/{asset_id}")
def update_media_asset(
    asset_id: str,
    payload: MediaAssetPatch,
    _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> dict[str, Any]:
    try:
        aid = uuid.UUID(asset_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid asset_id") from exc
    asset = session.get(SocialMediaAsset, aid)
    if asset is None:
        raise HTTPException(status_code=404, detail="Media asset not found")
    data = payload.model_dump(exclude_unset=True)
    if "vehicle_id" in data:
        if data["vehicle_id"]:
            try:
                asset.vehicle_id = uuid.UUID(data["vehicle_id"])
            except ValueError as exc:
                raise HTTPException(status_code=422, detail="Invalid vehicle_id") from exc
        else:
            asset.vehicle_id = None
        data.pop("vehicle_id")
    for k, v in data.items():
        setattr(asset, k, v)
    session.commit()
    session.refresh(asset)
    return _asset_out(asset)


@router.post("/media/{asset_id}/send-whatsapp")
async def send_media_whatsapp(
    asset_id: str,
    payload: SendMediaRequest,
    _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> dict[str, Any]:
    try:
        aid = uuid.UUID(asset_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid asset_id") from exc
    asset = session.get(SocialMediaAsset, aid)
    if asset is None:
        raise HTTPException(status_code=404, detail="Media asset not found")
    settings = get_settings()
    wa = WhatsAppClient(
        settings.whatsapp_token,
        settings.whatsapp_phone_number_id,
        settings.whatsapp_graph_version,
    )
    result = await run_in_threadpool(send_asset_to_whatsapp, wa, payload.to, asset, payload.caption)
    conv = upsert_conversation(session, payload.to)
    create_outbound_event(
        session,
        conv,
        payload.caption or asset.title or f"Sent {asset.media_type}",
        channel="whatsapp",
        payload={"media_asset_id": str(asset.id), "media_type": asset.media_type, "mode": result["mode"]},
    )
    return {"ok": True, "mode": result["mode"], "dry_run": wa.dry_run}
