"""Pydantic v2 request/response schemas for the studio service API."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class PhotoOut(BaseModel):
    url: str
    caption: str | None = None


class ListingOut(BaseModel):
    id: str
    make: str
    model: str
    year: int
    price_usd: float
    status: str
    location: str | None = None
    photos: list[PhotoOut] = []
    created_at: datetime | None = None


class ListingDetail(ListingOut):
    description: str | None = None
    pitches: list[dict[str, Any]] = []


class PitchGenerateRequest(BaseModel):
    vehicle_id: str
    channels: list[str] = Field(default=["whatsapp", "facebook", "instagram", "generic"])
    target_phone: str | None = None


class PitchOut(BaseModel):
    channel: str
    title: str
    body: str
    status: str
    pitch_id: str
    fallback: bool = False


class PitchListItem(BaseModel):
    id: str
    vehicle_id: str | None = None
    channel: str
    title: str
    body: str
    images: list[str] = []
    status: str
    created_at: datetime | None = None
    published_at: datetime | None = None
    error: str | None = None
    vehicle: dict[str, Any] | None = None
    distributions_count: int = 0


class PublishRequest(BaseModel):
    target_phone: str | None = None


class DistributionOut(BaseModel):
    id: str
    pitch_id: str
    channel: str
    target: str
    status: str
    sent_at: datetime | None = None
    provider_message_id: str | None = None
    error: str | None = None


class ConversationOut(BaseModel):
    id: str
    phone_whatsapp: str
    source_channel: str = "whatsapp"
    detected_language: str = "en"
    active_strategy: str | None = None
    ai_paused: bool = False
    latest_direction: str | None = None
    latest_text: str | None = None
    latest_created_at: datetime | None = None


class MessageOut(BaseModel):
    direction: str
    text: str | None = None
    created_at: datetime | None = None


class DraftResponse(BaseModel):
    draft: str


class SendRequest(BaseModel):
    text: str


class SendResponse(BaseModel):
    sent: bool
    dry_run: bool = False


class AiToggleRequest(BaseModel):
    paused: bool


class HealthResponse(BaseModel):
    status: str
    service: str
    storage: str
    whatsapp: bool
    social_meta: bool
    llm_backend: str
