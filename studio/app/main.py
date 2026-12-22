"""Truck Dede unified cloud API: AI sales agent, policy box, WhatsApp/social media, CRM, after-sales & dashboard."""

import asyncio
import json
import logging
import mimetypes
import os
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import (
    HTMLResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.templating import Jinja2Templates
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    REGISTRY,
    Counter,
    Histogram,
    generate_latest,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from truckde_shared.config import get_settings
from truckde_shared.db import session_factory
from truckde_shared.models import Contact, Conversation, Deal, Task
from truckde_shared.tracking import track
from truckde_shared.whatsapp import WhatsAppClient

from app.agents.pitch_generator import PitchGenerator
from app.agents.publisher import Publisher
from app.auth import (
    bootstrap_admin_user,
    get_current_user,
    get_optional_user,
)
from app.auth import router as auth_router
from app.bus import bus
from app.crm.routes.broadcast import router as crm_broadcast_router
from app.crm.routes.contacts import router as crm_contacts_router
from app.crm.routes.deals import router as crm_deals_router
from app.crm.routes.notes import router as crm_notes_router
from app.crm.routes.tasks import router as crm_tasks_router
from app.deps import (
    get_engine,
    get_pitch_generator,
    get_publisher,
    get_session,
    get_storage,
)
from app.mcp.gateway import router as mcp_router
from app.models import (
    ChatPolicy,
    PolicyAuditLog,
    SocialAccount,
    SocialMediaAsset,
    SupportTicket,
)
from app.policy.engine import seed_defaults
from app.policy.routes import router as policy_router
from app.repo import (
    add_photos,
    create_listing,
    create_outbound_event,
    create_pitch,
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
    AiToggleRequest,
    ConversationOut,
    DistributionOut,
    DraftResponse,
    HealthResponse,
    ListingDetail,
    ListingOut,
    MessageOut,
    PhotoOut,
    PitchGenerateRequest,
    PitchListItem,
    PitchOut,
    PublishRequest,
    SendRequest,
    SendResponse,
)
from app.social.chatwoot import router as chatwoot_router
from app.social.routes import router as social_router
from app.social.webhooks import router as webhooks_router
from app.support.routes import router as support_router

logger = logging.getLogger(__name__)
TEMPLATES_DIR = Path(__file__).parent / "templates"


def _get_or_register_metric(name: str, factory):
    collectors = getattr(REGISTRY, "_names_to_collectors", None)
    if collectors is not None and name in collectors:
        return collectors[name]
    return factory()


def _parse_uuid(raw: str, label: str = "id") -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid {label}") from exc


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            from truckde_shared.models import create_all

            engine = get_engine()
            create_all(engine)
            with session_factory(engine)() as session:
                seed_defaults(session, brand_name=get_settings().brand_name)
                bootstrap_admin_user(session)
        except Exception as exc:  # noqa: BLE001 - allow startup even when DB boots later
            logger.warning("Startup seed skipped: %s", exc)
        yield

    app = FastAPI(title="Truck Dede Studio & Sales Platform", lifespan=lifespan)
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

    req_counter = _get_or_register_metric(
        "http_requests_total",
        lambda: Counter(
            "http_requests_total",
            "Total HTTP requests",
            ["service", "method", "endpoint", "status"],
        ),
    )
    req_latency = _get_or_register_metric(
        "http_request_latency_seconds",
        lambda: Histogram(
            "http_request_latency_seconds",
            "HTTP request latency seconds",
            ["service", "endpoint"],
        ),
    )

    @app.middleware("http")
    async def _metrics_and_security_headers(request: Request, call_next):
        import time

        start = time.perf_counter()
        status_code = "500"
        try:
            response = await call_next(request)
            status_code = str(response.status_code)
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
            response.headers.setdefault("X-Frame-Options", "DENY")
            response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
            return response
        finally:
            elapsed = time.perf_counter() - start
            route = request.scope.get("route")
            endpoint = getattr(route, "path", None) if route is not None else "unmatched"
            req_counter.labels(
                service="studio",
                method=request.method,
                endpoint=endpoint or "unmatched",
                status=status_code,
            ).inc()
            req_latency.labels(service="studio", endpoint=endpoint or "unmatched").observe(elapsed)

    # ------------------------------------------------------------------
    # Health & metrics
    # ------------------------------------------------------------------
    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        settings = get_settings()
        llm_backend = "stub"
        if settings.llm_api_key and settings.llm_backend.lower() != "stub":
            llm_backend = f"nvidia_nim:{settings.llm_model}"
        elif settings.llm_service_url:
            try:
                async with httpx.AsyncClient(timeout=2) as client:
                    resp = await client.get(f"{settings.llm_service_url.rstrip('/')}/health")
                    if resp.status_code == 200:
                        data = resp.json()
                        llm_backend = data.get("backend") or data.get("llm_backend") or "remote"
            except Exception as exc:  # noqa: BLE001
                logger.debug("LLM health probe skipped: %s", exc)
        return HealthResponse(
            status="ok",
            service="studio",
            storage=os.environ.get("STORAGE_BACKEND", settings.storage_backend or "local"),
            whatsapp=bool(settings.whatsapp_token and settings.whatsapp_phone_number_id),
            social_meta=bool(
                (os.environ.get("META_ACCESS_TOKEN") or settings.meta_access_token)
                and (
                    os.environ.get("META_PAGE_ID")
                    or os.environ.get("META_IG_USER_ID")
                    or settings.meta_page_id
                    or settings.meta_ig_user_id
                )
            ),
            llm_backend=llm_backend,
        )

    @app.get("/metrics")
    def metrics() -> Response:
        return Response(content=generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)

    # ------------------------------------------------------------------
    # Overview KPIs
    # ------------------------------------------------------------------
    @app.get("/overview/kpis")
    def overview_kpis(
        _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
        session: Session = Depends(get_session),  # noqa: B008
    ) -> dict[str, Any]:
        contacts_count = session.execute(select(func.count(Contact.id))).scalar() or 0
        deals = session.scalars(select(Deal)).all()
        open_pipeline = sum(float(d.value_usd or 0) for d in deals if d.status == "open")
        won_revenue = sum(float(d.value_usd or 0) for d in deals if d.status == "won")
        open_tasks = session.execute(
            select(func.count(Task.id)).where(Task.status.in_(("open", "overdue")))
        ).scalar() or 0

        convs = session.scalars(select(Conversation)).all()
        lang_breakdown: dict[str, int] = {}
        paused_count = 0
        for c in convs:
            lang = c.detected_language or "en"
            lang_breakdown[lang] = lang_breakdown.get(lang, 0) + 1
            if c.ai_paused:
                paused_count += 1

        tickets = session.scalars(select(SupportTicket)).all()
        open_tickets = sum(1 for t in tickets if t.status not in ("resolved", "closed"))
        csat_scores = [t.csat_score for t in tickets if t.csat_score is not None]
        avg_csat = round(sum(csat_scores) / len(csat_scores), 2) if csat_scores else None

        blocked = session.execute(
            select(func.count(PolicyAuditLog.id)).where(PolicyAuditLog.action == "block")
        ).scalar() or 0
        escalated = session.execute(
            select(func.count(PolicyAuditLog.id)).where(PolicyAuditLog.action == "escalate")
        ).scalar() or 0
        media_count = session.execute(select(func.count(SocialMediaAsset.id))).scalar() or 0
        reel_count = session.execute(
            select(func.count(SocialMediaAsset.id)).where(SocialMediaAsset.media_type == "reel")
        ).scalar() or 0
        active_policy = session.execute(
            select(ChatPolicy.name, ChatPolicy.version).where(ChatPolicy.is_active.is_(True))
        ).first()
        connected_accounts = session.execute(
            select(func.count(SocialAccount.id)).where(SocialAccount.status == "connected")
        ).scalar() or 0

        return {
            "contacts": contacts_count,
            "deals_total": len(deals),
            "open_pipeline": open_pipeline,
            "won_revenue": won_revenue,
            "open_tasks": open_tasks,
            "conversations": len(convs),
            "ai_paused_conversations": paused_count,
            "languages": lang_breakdown,
            "open_tickets": open_tickets,
            "avg_csat": avg_csat,
            "guardrail_blocks": blocked,
            "escalations": escalated,
            "social_media_assets": media_count,
            "social_reels": reel_count,
            "connected_social_accounts": connected_accounts,
            "active_policy": (
                f"{active_policy[0]} (v{active_policy[1]})" if active_policy else "None"
            ),
        }

    # ------------------------------------------------------------------
    # Listings
    # ------------------------------------------------------------------
    @app.post("/listings", response_model=ListingOut)
    async def create_listing_endpoint(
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
        photos: list[UploadFile] = File(default=[]),  # noqa: B008
        _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
        session: Session = Depends(get_session),  # noqa: B008
        storage=Depends(get_storage),  # noqa: B008
    ) -> ListingOut:
        uploaded: list[tuple[str, str | None]] = []
        for f in photos:
            if f and f.filename:
                _key, url = await storage.upload_file(f)
                uploaded.append((url, f.filename))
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
        )
        added = add_photos(session, vehicle, uploaded) if uploaded else []
        return ListingOut(
            id=str(vehicle.id),
            make=vehicle.make,
            model=vehicle.model,
            year=vehicle.year,
            price_usd=float(vehicle.price_usd),
            status=vehicle.status,
            location=vehicle.location,
            photos=[PhotoOut(url=p.url, caption=p.caption) for p in added],
            created_at=vehicle.created_at,
        )

    @app.get("/listings", response_model=list[ListingOut])
    def list_listings_endpoint(
        status: str | None = Query(None),
        limit: int = Query(50, ge=1, le=500),
        _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
        session: Session = Depends(get_session),  # noqa: B008
    ) -> list[ListingOut]:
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
                photos=[PhotoOut(url=p.url, caption=p.caption) for p in (v.photos or [])],
                created_at=v.created_at,
            )
            for v in vehicles
        ]

    @app.get("/listings/{listing_id}", response_model=ListingDetail)
    def get_listing_endpoint(
        listing_id: str,
        _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
        session: Session = Depends(get_session),  # noqa: B008
    ) -> ListingDetail:
        vehicle = get_listing(session, _parse_uuid(listing_id, "listing_id"))
        if vehicle is None:
            raise HTTPException(status_code=404, detail="listing not found")
        pitches = get_pitches(session, vehicle_id=vehicle.id)
        return ListingDetail(
            id=str(vehicle.id),
            make=vehicle.make,
            model=vehicle.model,
            year=vehicle.year,
            price_usd=float(vehicle.price_usd),
            status=vehicle.status,
            location=vehicle.location,
            description=vehicle.description,
            photos=[PhotoOut(url=p.url, caption=p.caption) for p in (vehicle.photos or [])],
            created_at=vehicle.created_at,
            pitches=[
                {
                    "id": str(p.id),
                    "channel": p.channel,
                    "title": p.title,
                    "body": p.body,
                    "images": p.images or [],
                    "status": p.status,
                    "created_at": p.created_at,
                    "published_at": p.published_at,
                    "error": p.error,
                    "distributions_count": len(p.distributions or []),
                }
                for p in pitches
            ],
        )

    @app.post("/listings/{listing_id}/photos", response_model=list[PhotoOut])
    async def add_photos_endpoint(
        listing_id: str,
        photos: list[UploadFile] = File(...),  # noqa: B008
        _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
        session: Session = Depends(get_session),  # noqa: B008
        storage=Depends(get_storage),  # noqa: B008
    ) -> list[PhotoOut]:
        vehicle = get_listing(session, _parse_uuid(listing_id, "listing_id"))
        if vehicle is None:
            raise HTTPException(status_code=404, detail="listing not found")
        items: list[tuple[str, str | None]] = []
        for f in photos:
            if f and f.filename:
                _key, url = await storage.upload_file(f)
                items.append((url, f.filename))
        added = add_photos(session, vehicle, items)
        return [PhotoOut(url=p.url, caption=p.caption) for p in added]

    # ------------------------------------------------------------------
    # Hardened local uploads serving
    # ------------------------------------------------------------------
    @app.get("/uploads/{key:path}")
    def get_upload(key: str, storage=Depends(get_storage)):  # noqa: B008
        try:
            data = storage.get_bytes(key)
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=404, detail="upload not found") from exc
        content_type = mimetypes.guess_type(key)[0] or "application/octet-stream"
        headers = {"X-Content-Type-Options": "nosniff"}
        if content_type.startswith(("text/html", "image/svg")):
            headers["Content-Disposition"] = "attachment"
            content_type = "application/octet-stream"
        return Response(content=data, media_type=content_type, headers=headers)

    # ------------------------------------------------------------------
    # Pitches & distributions
    # ------------------------------------------------------------------
    @app.post("/pitches/generate", response_model=list[PitchOut])
    async def generate_pitches(
        payload: PitchGenerateRequest,
        _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
        session: Session = Depends(get_session),  # noqa: B008
        generator: PitchGenerator = Depends(get_pitch_generator),  # noqa: B008
    ) -> list[PitchOut]:
        vehicle = get_listing(session, _parse_uuid(payload.vehicle_id, "vehicle_id"))
        if vehicle is None:
            raise HTTPException(status_code=404, detail="vehicle not found")
        photos = [{"url": p.url, "caption": p.caption} for p in (vehicle.photos or [])]
        results = await generator.generate_for_channels(
            vehicle, photos, payload.channels, payload.target_phone
        )
        created: list[PitchOut] = []
        for r in results:
            pitch = create_pitch(
                session,
                vehicle_id=vehicle.id,
                channel=r["channel"],
                title=r["title"],
                body=r["body"],
                images=[p.url for p in (vehicle.photos or [])],
                status="draft",
                metadata={"fallback": bool(r.get("fallback"))},
            )
            bus.publish(
                {
                    "type": "pitch",
                    "payload": {
                        "pitch_id": str(pitch.id),
                        "channel": pitch.channel,
                        "title": pitch.title,
                        "body": pitch.body,
                        "fallback": bool(r.get("fallback")),
                    },
                }
            )
            created.append(
                PitchOut(
                    channel=pitch.channel,
                    title=pitch.title,
                    body=pitch.body,
                    status=pitch.status,
                    pitch_id=str(pitch.id),
                    fallback=bool(r.get("fallback")),
                )
            )
        return created

    @app.get("/pitches", response_model=list[PitchListItem])
    def list_pitches_endpoint(
        channel: str | None = Query(None),
        status: str | None = Query(None),
        _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
        session: Session = Depends(get_session),  # noqa: B008
    ) -> list[PitchListItem]:
        pitches = get_pitches(session, channel=channel, status=status)
        out: list[PitchListItem] = []
        for p in pitches:
            vehicle_info = None
            if p.vehicle is not None:
                vehicle_info = {
                    "id": str(p.vehicle.id),
                    "make": p.vehicle.make,
                    "model": p.vehicle.model,
                    "year": p.vehicle.year,
                    "price_usd": float(p.vehicle.price_usd),
                }
            out.append(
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
                    vehicle=vehicle_info,
                    distributions_count=len(p.distributions or []),
                )
            )
        return out

    @app.post("/publish/{pitch_id}", response_model=DistributionOut)
    async def publish_pitch(
        pitch_id: str,
        payload: PublishRequest,
        _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
        session: Session = Depends(get_session),  # noqa: B008
        publisher: Publisher = Depends(get_publisher),  # noqa: B008
    ) -> DistributionOut:
        pitch = get_pitch(session, _parse_uuid(pitch_id, "pitch_id"))
        if pitch is None:
            raise HTTPException(status_code=404, detail="pitch not found")
        result = await publisher.publish(session, pitch, payload.target_phone)
        return DistributionOut(**result)

    @app.get("/distributions", response_model=list[DistributionOut])
    def list_distributions_endpoint(
        _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
        session: Session = Depends(get_session),  # noqa: B008
    ) -> list[DistributionOut]:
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
    # SSE live feed
    # ------------------------------------------------------------------
    @app.get("/stream")
    async def stream(
        request: Request,
        _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
    ) -> StreamingResponse:
        async def event_gen():
            queue = bus.subscribe()
            try:
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=25)
                        yield f"data: {json.dumps(event, default=str)}\n\n"
                    except TimeoutError:
                        yield ": keep-alive\n\n"
            finally:
                bus.unsubscribe(queue)

        return StreamingResponse(
            event_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # ------------------------------------------------------------------
    # Unified Inbox / Conversations
    # ------------------------------------------------------------------
    @app.get("/conversations", response_model=list[ConversationOut])
    def list_conversations_endpoint(
        _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
        session: Session = Depends(get_session),  # noqa: B008
    ) -> list[ConversationOut]:
        items = list_conversations(session)
        return [
            ConversationOut(
                id=str(conv.id),
                phone_whatsapp=conv.phone_whatsapp,
                source_channel=conv.source_channel or "whatsapp",
                detected_language=conv.detected_language or "en",
                active_strategy=conv.active_strategy,
                ai_paused=bool(conv.ai_paused),
                latest_direction=latest.direction if latest else None,
                latest_text=latest.text if latest else None,
                latest_created_at=latest.created_at if latest else None,
            )
            for conv, latest in items
        ]

    @app.get("/conversations/{phone}/messages", response_model=list[MessageOut])
    def list_messages_endpoint(
        phone: str,
        limit: int = Query(50, ge=1, le=200),
        _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
        session: Session = Depends(get_session),  # noqa: B008
    ) -> list[MessageOut]:
        conv = session.execute(
            select(Conversation).where(Conversation.phone_whatsapp == phone)
        ).scalar_one_or_none()
        if conv is None:
            return []
        rows = get_messages(session, conv.id, limit=limit)
        return [
            MessageOut(direction=m.direction or "in", text=m.text, created_at=m.created_at)
            for m in reversed(rows)
        ]

    @app.post("/conversations/{phone}/ai-toggle")
    def toggle_ai_for_conversation(
        phone: str,
        payload: AiToggleRequest,
        _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
        session: Session = Depends(get_session),  # noqa: B008
    ) -> dict[str, Any]:
        conv = upsert_conversation(session, phone)
        conv.ai_paused = payload.paused
        session.commit()
        return {"phone": phone, "ai_paused": conv.ai_paused}

    @app.post("/conversations/{phone}/draft", response_model=DraftResponse)
    async def draft_reply(
        phone: str,
        _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
        session: Session = Depends(get_session),  # noqa: B008
    ) -> DraftResponse:
        from app.agent.orchestrator import SalesAgentOrchestrator
        from app.deps import get_async_client

        conv = session.execute(
            select(Conversation).where(Conversation.phone_whatsapp == phone)
        ).scalar_one_or_none()
        if conv is None:
            return DraftResponse(
                draft="Hi! Thanks for contacting Truck Dede. How can I help with trucks, photos, or pricing today?"
            )
        rows = get_messages(session, conv.id, limit=10)
        latest_in = next((m.text for m in rows if m.direction == "in" and m.text), "")
        history = [
            {"role": "user" if m.direction == "in" else "assistant", "content": m.text or ""}
            for m in reversed(rows)
            if m.text
        ]
        orchestrator = SalesAgentOrchestrator(get_settings(), get_async_client())
        result = await orchestrator.run_turn(
            session=session,
            user_text=latest_in or "Hello, share truck details",
            phone_whatsapp=phone,
            channel=conv.source_channel or "whatsapp",
            history=history,
            conversation=conv,
            sandbox=True,
        )
        return DraftResponse(draft=result["reply"])

    @app.post("/conversations/{phone}/send", response_model=SendResponse)
    async def send_reply(
        phone: str,
        payload: SendRequest,
        _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
        session: Session = Depends(get_session),  # noqa: B008
    ) -> SendResponse:
        settings = get_settings()
        client = WhatsAppClient(
            settings.whatsapp_token,
            settings.whatsapp_phone_number_id,
            settings.whatsapp_graph_version,
        )
        await run_in_threadpool(client.send_text, phone, payload.text)
        conv = upsert_conversation(session, phone)
        create_outbound_event(session, conv, payload.text, channel="whatsapp")
        track(
            session.get_bind(),
            "reply",
            phone_whatsapp=phone,
            conversation_id=conv.id,
            metadata={"channel": "whatsapp", "source": "studio"},
        )
        bus.publish({"type": "message_out", "payload": {"phone": phone, "text": payload.text[:200]}})
        return SendResponse(sent=True, dry_run=client.dry_run)

    # ------------------------------------------------------------------
    # Routers: Auth, Policy Box, Social, Webhooks, CRM, After-Sales
    # ------------------------------------------------------------------
    app.include_router(auth_router)
    app.include_router(mcp_router)
    app.include_router(policy_router)
    app.include_router(social_router)
    app.include_router(chatwoot_router)
    app.include_router(webhooks_router)
    app.include_router(support_router)

    crm_deps = [Depends(get_current_user)]
    app.include_router(crm_contacts_router, dependencies=crm_deps)
    app.include_router(crm_deals_router, dependencies=crm_deps)
    app.include_router(crm_tasks_router, dependencies=crm_deps)
    app.include_router(crm_notes_router, dependencies=crm_deps)
    app.include_router(crm_broadcast_router, dependencies=crm_deps)

    # ------------------------------------------------------------------
    # Dashboard UI Pages
    # ------------------------------------------------------------------
    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request):
        return templates.TemplateResponse(request, "login.html", {"brand": get_settings().brand_name})

    @app.get("/", response_class=HTMLResponse)
    @app.get("/dashboard", response_class=HTMLResponse)
    @app.get("/crm", response_class=HTMLResponse)
    def app_page(
        request: Request,
        user: dict[str, Any] | None = Depends(get_optional_user),  # noqa: B008
    ):
        if user is None:
            return RedirectResponse(url="/login", status_code=302)
        return templates.TemplateResponse(
            request,
            "app.html",
            {"user": user, "brand": get_settings().brand_name},
        )

    return app


app = create_app()
