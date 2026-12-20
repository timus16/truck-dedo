"""Truck Dede studio/dashboard service - FastAPI application."""

import asyncio
import json
import mimetypes
import os
import uuid
from collections.abc import AsyncGenerator, Iterator
from pathlib import Path
from typing import Any

import httpx
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from fastapi.templating import Jinja2Templates
from prometheus_client import REGISTRY
from sqlalchemy import select
from sqlalchemy.orm import Session
from truckde_shared.config import get_settings
from truckde_shared.models import Conversation
from truckde_shared.observability import add_observability
from truckde_shared.tracking import track
from truckde_shared.whatsapp import WhatsAppClient

from app.bus import bus
from app.crm.routes.broadcast import router as broadcast_router
from app.crm.routes.contacts import router as contacts_router
from app.crm.routes.deals import router as deals_router
from app.crm.routes.notes import router as notes_router
from app.crm.routes.tasks import router as tasks_router
from app.deps import get_pitch_generator, get_publisher, get_session, get_storage
from app.repo import (
    add_photos,
    create_pitch,
    create_listing,
    create_outbound_event,
    get_distributions,
    get_listing,
    get_listings,
    get_messages,
    get_pitch,
    get_pitches,
    list_conversations,
    upsert_conversation,
)
from app.schemas import (
    ConversationOut,
    DistributionOut,
    DraftResponse,
    HealthResponse,
    ListingDetail,
    ListingOut,
    MessageOut,
    PitchListItem,
    PitchOut,
    PitchGenerateRequest,
    PublishRequest,
    SendRequest,
    SendResponse,
)

SERVICE_NAME = "studio"
BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "app" / "templates"))


def _reset_observability_metrics() -> None:
    unique: dict[int, object] = {}
    for name, collector in REGISTRY._names_to_collectors.items():
        if name.startswith("http_request"):
            unique[id(collector)] = collector
    for collector in unique.values():
        try:
            REGISTRY.unregister(collector)
        except ValueError:
            pass


def _sse(event_type: str, payload: Any) -> str:
    return f"data: {json.dumps({'type': event_type, 'payload': payload})}\n\n"


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Truck Dede studio", version="1.0.0")

    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        llm_backend = settings.llm_backend
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                resp = await client.get(f"{settings.llm_service_url.rstrip('/')}/health")
                if resp.status_code == 200:
                    llm_backend = resp.json().get("backend", llm_backend)
        except Exception:
            pass
        token = os.environ.get("META_ACCESS_TOKEN", "")
        page_id = os.environ.get("META_PAGE_ID", "")
        ig_user_id = os.environ.get("META_IG_USER_ID", "")
        return HealthResponse(
            status="ok",
            service=SERVICE_NAME,
            storage=os.environ.get("STORAGE_BACKEND", "local"),
            whatsapp=bool(settings.whatsapp_token),
            social_meta=bool(token and (page_id or ig_user_id)),
            llm_backend=llm_backend,
        )

    _reset_observability_metrics()
    add_observability(app, SERVICE_NAME)

    # ------------------------------------------------------------------
    # Listings
    # ------------------------------------------------------------------
    @app.post("/listings", response_model=ListingOut)
    async def create_listing_route(
        files: list[UploadFile] | None = File(None),
        make: str = Form(...),
        model: str = Form(...),
        year: int = Form(...),
        price_usd: float = Form(...),
        mileage_km: int | None = Form(None),
        condition: str = Form("used"),
        transmission: str | None = Form(None),
        fuel: str | None = Form(None),
        location: str | None = Form(None),
        description: str | None = Form(None),
        seller_name: str | None = Form(None),
        seller_phone: str | None = Form(None),
        status: str = Form("available"),
        session: Session = Depends(get_session),
        storage = Depends(get_storage),
    ) -> ListingOut:
        vehicle = create_listing(
            session,
            make=make,
            model=model,
            year=year,
            price_usd=price_usd,
            mileage_km=mileage_km,
            condition=condition,
            transmission=transmission,
            fuel=fuel,
            location=location,
            description=description,
            seller_name=seller_name,
            seller_phone=seller_phone,
            status=status,
        )
        photo_items: list[tuple[str, str | None]] = []
        for upload_file in files or []:
            _key, url = await storage.upload_file(upload_file)
            photo_items.append((url, upload_file.filename or "photo"))
        if photo_items:
            add_photos(session, vehicle, photo_items)
        session.refresh(vehicle)
        return ListingOut(
            id=str(vehicle.id),
            make=vehicle.make,
            model=vehicle.model,
            year=vehicle.year,
            price_usd=float(vehicle.price_usd),
            status=vehicle.status,
            location=vehicle.location,
            photos=[{"url": p.url, "caption": p.caption} for p in vehicle.photos],
            created_at=vehicle.created_at,
        )

    @app.get("/listings", response_model=list[ListingOut])
    def list_listings_route(
        status: str | None = None,
        limit: int = 50,
        session: Session = Depends(get_session),
    ) -> list[ListingOut]:
        limit = max(1, min(500, limit))
        vehicles = get_listings(session, status=status, limit=limit)
        return [
            ListingOut(
                id=str(v.id),
                make=v.make,
                model=v.model,
                year=v.year,
                price_usd=float(v.price_usd),
                status=v.status,
                location=v.location,
                photos=[{"url": p.url, "caption": p.caption} for p in v.photos],
                created_at=v.created_at,
            )
            for v in vehicles
        ]

    @app.get("/listings/{listing_id}", response_model=ListingDetail)
    def get_listing_route(listing_id: uuid.UUID, session: Session = Depends(get_session)) -> ListingDetail:
        vehicle = get_listing(session, listing_id)
        if vehicle is None:
            raise HTTPException(status_code=404, detail="listing not found")
        pitches = get_pitches(session, vehicle_id=vehicle.id)
        pitch_items: list[dict] = []
        for p in pitches:
            pitch_items.append(
                {
                    "id": str(p.id),
                    "channel": p.channel,
                    "title": p.title,
                    "body": p.body,
                    "status": p.status,
                    "images": p.images or [],
                    "distributions": [
                        {
                            "id": str(d.id),
                            "channel": d.channel,
                            "target": d.target,
                            "status": d.status,
                            "sent_at": d.sent_at.isoformat() if d.sent_at else None,
                            "provider_message_id": d.provider_message_id,
                            "error": d.error,
                        }
                        for d in (p.distributions or [])
                    ],
                }
            )
        return ListingDetail(
            id=str(vehicle.id),
            make=vehicle.make,
            model=vehicle.model,
            year=vehicle.year,
            price_usd=float(vehicle.price_usd),
            status=vehicle.status,
            location=vehicle.location,
            description=vehicle.description,
            photos=[{"url": p.url, "caption": p.caption} for p in vehicle.photos],
            created_at=vehicle.created_at,
            pitches=pitch_items,
        )

    @app.post("/listings/{listing_id}/photos", response_model=ListingOut)
    async def add_listing_photos(
        listing_id: uuid.UUID,
        files: list[UploadFile] = File([]),
        session: Session = Depends(get_session),
        storage = Depends(get_storage),
    ) -> ListingOut:
        vehicle = get_listing(session, listing_id)
        if vehicle is None:
            raise HTTPException(status_code=404, detail="listing not found")
        photo_items: list[tuple[str, str | None]] = []
        for upload_file in files:
            _key, url = await storage.upload_file(upload_file)
            photo_items.append((url, upload_file.filename or "photo"))
        if photo_items:
            add_photos(session, vehicle, photo_items)
        session.refresh(vehicle)
        return ListingOut(
            id=str(vehicle.id),
            make=vehicle.make,
            model=vehicle.model,
            year=vehicle.year,
            price_usd=float(vehicle.price_usd),
            status=vehicle.status,
            location=vehicle.location,
            photos=[{"url": p.url, "caption": p.caption} for p in vehicle.photos],
            created_at=vehicle.created_at,
        )

    @app.get("/uploads/{key}")
    def get_upload(key: str, storage = Depends(get_storage)) -> Response:
        try:
            data = storage.get_bytes(key)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="upload not found")
        content_type = mimetypes.guess_type(key)[0] or "application/octet-stream"
        return Response(content=data, media_type=content_type)

    # ------------------------------------------------------------------
    # Pitches
    # ------------------------------------------------------------------
    @app.post("/pitches/generate", response_model=list[PitchOut])
    async def generate_pitches(
        payload: PitchGenerateRequest,
        session: Session = Depends(get_session),
        generator: PitchGenerator = Depends(get_pitch_generator),
    ) -> list[PitchOut]:
        vehicle = get_listing(session, uuid.UUID(payload.vehicle_id))
        if vehicle is None:
            raise HTTPException(status_code=404, detail="vehicle not found")
        photos = [{"url": p.url, "caption": p.caption} for p in vehicle.photos]
        results = await generator.generate_for_channels(vehicle, photos, payload.channels, payload.target_phone)
        created: list[PitchOut] = []
        for r in results:
            pitch = create_pitch(
                session,
                vehicle.id,
                r["channel"],
                r["title"],
                r["body"],
                images=[p.url for p in vehicle.photos],
            )
            bus.publish(
                {"type": "pitch", "payload": {"pitch_id": str(pitch.id), "channel": r["channel"], "status": "draft"}}
            )
            created.append(
                PitchOut(
                    channel=r["channel"],
                    title=r["title"],
                    body=r["body"],
                    status="draft",
                    pitch_id=str(pitch.id),
                    fallback=bool(r["fallback"]),
                )
            )
        return created

    @app.get("/pitches", response_model=list[PitchListItem])
    def list_pitches_route(
        channel: str | None = None,
        status: str | None = None,
        session: Session = Depends(get_session),
    ) -> list[PitchListItem]:
        pitches = get_pitches(session, channel=channel, status=status)
        items: list[PitchListItem] = []
        for p in pitches:
            vehicle = p.vehicle
            items.append(
                PitchListItem(
                    id=str(p.id),
                    vehicle_id=str(p.vehicle_id) if p.vehicle_id else None,
                    channel=p.channel,
                    title=p.title,
                    body=p.body,
                    images=p.images or [],
                    status=p.status,
                    created_at=p.created_at,
                    published_at=p.published_at,
                    error=p.error,
                    vehicle=(
                        {
                            "id": str(vehicle.id),
                            "make": vehicle.make,
                            "model": vehicle.model,
                            "year": vehicle.year,
                            "price_usd": float(vehicle.price_usd),
                        }
                        if vehicle
                        else None
                    ),
                    distributions_count=len(p.distributions or []),
                )
            )
        return items

    # ------------------------------------------------------------------
    # Publishing
    # ------------------------------------------------------------------
    @app.post("/publish/{pitch_id}", response_model=list[DistributionOut])
    async def publish_pitch(
        pitch_id: uuid.UUID,
        payload: PublishRequest | None = None,
        session: Session = Depends(get_session),
        publisher = Depends(get_publisher),
    ) -> list[DistributionOut]:
        pitch = get_pitch(session, pitch_id)
        if pitch is None:
            raise HTTPException(status_code=404, detail="pitch not found")
        target_phone = payload.target_phone if payload else None
        dist = await publisher.publish(session, pitch, target_phone)
        return [dist]

    @app.get("/distributions", response_model=list[DistributionOut])
    def list_distributions_route(session: Session = Depends(get_session)) -> list[DistributionOut]:
        rows = get_distributions(session)
        return [
            DistributionOut(
                id=str(r.id),
                pitch_id=str(r.pitch_id),
                channel=r.channel,
                target=r.target,
                status=r.status,
                sent_at=r.sent_at,
                provider_message_id=r.provider_message_id,
                error=r.error,
            )
            for r in rows
        ]

    # ------------------------------------------------------------------
    # SSE ops feed
    # ------------------------------------------------------------------
    @app.get("/stream")
    async def stream(request: Request) -> StreamingResponse:
        client_id = str(uuid.uuid4())
        queue = bus.subscribe(client_id)

        async def event_generator() -> AsyncGenerator[str, None]:
            yield _sse("hello", {"client_id": client_id})
            try:
                while True:
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=25.0)
                        yield _sse(event.get("type", "event"), event.get("payload", {}))
                    except asyncio.TimeoutError:
                        yield ": heartbeat\n\n"
                    if await request.is_disconnected():
                        break
            except asyncio.CancelledError:
                pass
            finally:
                bus.unsubscribe(client_id)

        return StreamingResponse(event_generator(), media_type="text/event-stream")

    # ------------------------------------------------------------------
    # Dashboard
    # ------------------------------------------------------------------
    @app.get("/dashboard", response_class=HTMLResponse)
    def dashboard(request: Request) -> HTMLResponse:
        return templates.TemplateResponse("dashboard.html", {"request": request})

    # ------------------------------------------------------------------
    # Conversations
    # ------------------------------------------------------------------
    @app.get("/conversations", response_model=list[ConversationOut])
    def list_conversations_route(session: Session = Depends(get_session)) -> list[ConversationOut]:
        rows = list_conversations(session)
        return [
            ConversationOut(
                id=str(conv.id),
                phone_whatsapp=conv.phone_whatsapp,
                latest_direction=latest.direction if latest else None,
                latest_text=latest.text if latest else None,
                latest_created_at=latest.created_at if latest else None,
            )
            for conv, latest in rows
        ]

    @app.get("/conversations/{phone}", response_model=list[MessageOut])
    def get_conversation_route(phone: str, session: Session = Depends(get_session)) -> list[MessageOut]:
        conv = session.execute(
            select(Conversation).where(Conversation.phone_whatsapp == phone)
        ).scalar_one_or_none()
        if conv is None:
            return []
        messages = get_messages(session, conv.id)
        return [
            MessageOut(direction=m.direction, text=m.text, created_at=m.created_at)
            for m in messages
        ]

    @app.post("/conversations/{phone}/draft", response_model=DraftResponse)
    async def draft_reply(phone: str, session: Session = Depends(get_session)) -> DraftResponse:
        conv = upsert_conversation(session, str(phone))
        messages = get_messages(session, conv.id)
        transcript_lines: list[str] = []
        for m in reversed(messages):
            transcript_lines.append(f"{m.direction}: {m.text or ''}")
        transcript = "\n".join(transcript_lines)
        system = (
            "you are a courteous truck sales rep replying on WhatsApp; "
            "be concise, mention price/availability, end with a question"
        )
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                resp = await client.post(
                    f"{settings.llm_service_url.rstrip('/')}/generate",
                    json={"system": system, "prompt": transcript, "max_tokens": 300},
                )
                resp.raise_for_status()
                text = resp.json().get("text", "") or ""
        except Exception:
            text = "Thanks for your interest! This truck is available and ready for a test drive. Would you like more details?"
        return DraftResponse(draft=text)

    @app.post("/conversations/{phone}/send", response_model=SendResponse)
    def send_reply(
        phone: str, payload: SendRequest, session: Session = Depends(get_session)
    ) -> SendResponse:
        client = WhatsAppClient(
            settings.whatsapp_token,
            settings.whatsapp_phone_number_id,
            settings.whatsapp_graph_version,
        )
        client.send_text(str(phone), payload.text)
        conv = upsert_conversation(session, str(phone))
        create_outbound_event(session, conv, payload.text, channel="whatsapp")
        track(session.get_bind(), "reply", phone_whatsapp=str(phone))
        return SendResponse(sent=True)

    # ------------------------------------------------------------------
    # CRM routers
    # ------------------------------------------------------------------
    app.include_router(contacts_router)
    app.include_router(deals_router)
    app.include_router(tasks_router)
    app.include_router(notes_router)
    app.include_router(broadcast_router)

    # ------------------------------------------------------------------
    # CRM dashboard
    # ------------------------------------------------------------------
    @app.get("/crm", response_class=HTMLResponse)
    def crm_dashboard(request: Request) -> HTMLResponse:
        return templates.TemplateResponse("crm_dashboard.html", {"request": request})
    return app


app = create_app()
