"""SQLAlchemy 2.0 ORM models matching db/init.sql exactly."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

JsonType = JSON(none_as_null=True).with_variant(postgresql.JSONB, "postgresql")


class Base(DeclarativeBase):
    pass


class Seller(Base):
    __tablename__ = "sellers"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="ck_sellers_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    phone_whatsapp: Mapped[str | None] = mapped_column(Text, unique=True)
    location: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    vehicles: Mapped[list["Vehicle"]] = relationship(back_populates="seller")

    def __repr__(self) -> str:
        return f"<Seller id={self.id} name={self.name!r} status={self.status!r}>"


class Vehicle(Base):
    __tablename__ = "vehicles"
    __table_args__ = (
        CheckConstraint("condition IN ('new', 'used')", name="ck_vehicles_condition"),
        CheckConstraint("status IN ('available', 'reserved', 'sold')", name="ck_vehicles_status"),
        Index("idx_vehicles_seller_id", "seller_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    make: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    price_usd: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    mileage_km: Mapped[int | None] = mapped_column(Integer)
    condition: Mapped[str] = mapped_column(Text, nullable=False, default="used")
    transmission: Mapped[str | None] = mapped_column(Text)
    fuel: Mapped[str | None] = mapped_column(Text)
    location: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="available")
    seller_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("sellers.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    seller: Mapped[Optional["Seller"]] = relationship(back_populates="vehicles")
    photos: Mapped[list["VehiclePhoto"]] = relationship(
        back_populates="vehicle", cascade="all, delete-orphan"
    )
    user_locations: Mapped[list["UserLocation"]] = relationship(back_populates="vehicle")

    def __repr__(self) -> str:
        return f"<Vehicle id={self.id} {self.make} {self.model} {self.year}>"


class VehiclePhoto(Base):
    __tablename__ = "vehicle_photos"
    __table_args__ = (Index("idx_vehicle_photos_vehicle_id", "vehicle_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    vehicle_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("vehicles.id", ondelete="CASCADE"), nullable=False
    )
    url: Mapped[str] = mapped_column(Text, nullable=False)
    caption: Mapped[str | None] = mapped_column(Text)
    price_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    sort_order: Mapped[int | None] = mapped_column(Integer, default=0)
    is_primary: Mapped[bool | None] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    vehicle: Mapped["Vehicle"] = relationship(back_populates="photos")

    def __repr__(self) -> str:
        return f"<VehiclePhoto id={self.id} vehicle_id={self.vehicle_id} url={self.url!r}>"


class SellerRequest(Base):
    __tablename__ = "seller_requests"
    __table_args__ = (
        CheckConstraint("status IN ('new', 'contacted', 'closed')", name="ck_seller_requests_status"),
        Index("idx_seller_requests_phone", "phone_whatsapp"),
        Index("idx_seller_requests_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    phone_whatsapp: Mapped[str | None] = mapped_column(Text)
    seller_name: Mapped[str | None] = mapped_column(Text)
    vehicle_make: Mapped[str | None] = mapped_column(Text)
    vehicle_model: Mapped[str | None] = mapped_column(Text)
    vehicle_year: Mapped[int | None] = mapped_column(Integer)
    price_expectation: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    photos: Mapped[Any | None] = mapped_column(JsonType)
    location: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="new")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    def __repr__(self) -> str:
        return f"<SellerRequest id={self.id} phone={self.phone_whatsapp!r} status={self.status!r}>"


class TransportGroupMember(Base):
    __tablename__ = "transport_group_members"
    __table_args__ = (Index("idx_tgm_phone", "phone_whatsapp"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    phone_whatsapp: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    name: Mapped[str | None] = mapped_column(Text)
    location: Mapped[str | None] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    joined_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    def __repr__(self) -> str:
        return f"<TransportGroupMember id={self.id} phone={self.phone_whatsapp!r}>"


class UserLocation(Base):
    __tablename__ = "user_locations"
    __table_args__ = (
        Index("idx_user_locations_vehicle_id", "vehicle_id"),
        Index("idx_user_locations_phone", "phone_whatsapp"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    phone_whatsapp: Mapped[str | None] = mapped_column(Text)
    vehicle_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("vehicles.id"))
    lat: Mapped[float | None] = mapped_column()
    lng: Mapped[float | None] = mapped_column()
    address: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(Text, default="whatsapp")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    vehicle: Mapped[Optional["Vehicle"]] = relationship(back_populates="user_locations")

    def __repr__(self) -> str:
        return f"<UserLocation id={self.id} vehicle_id={self.vehicle_id} address={self.address!r}>"


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    phone_whatsapp: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    state: Mapped[Any] = mapped_column(JsonType, nullable=False, default=dict)
    last_intent: Mapped[str | None] = mapped_column(Text)
    ai_paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    detected_language: Mapped[str] = mapped_column(String(16), nullable=False, default="en")
    active_strategy: Mapped[str | None] = mapped_column(String(80))
    source_channel: Mapped[str] = mapped_column(String(32), nullable=False, default="whatsapp")
    last_inbound_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    message_events: Mapped[list["MessageEvent"]] = relationship(back_populates="conversation")
    follow_ups: Mapped[list["FollowUp"]] = relationship(back_populates="conversation")

    def __repr__(self) -> str:
        return f"<Conversation id={self.id} phone={self.phone_whatsapp!r}>"


class MessageEvent(Base):
    __tablename__ = "message_events"
    __table_args__ = (
        CheckConstraint("direction IN ('in', 'out')", name="ck_message_events_direction"),
        Index("idx_message_events_conversation_id", "conversation_id"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("conversations.id"))
    direction: Mapped[str | None] = mapped_column(Text)
    channel: Mapped[str | None] = mapped_column(Text, default="whatsapp")
    intent: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[Any | None] = mapped_column(JsonType)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    conversation: Mapped[Optional["Conversation"]] = relationship(back_populates="message_events")

    def __repr__(self) -> str:
        return f"<MessageEvent id={self.id} direction={self.direction!r}>"


class FollowUp(Base):
    __tablename__ = "follow_ups"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'sent', 'cancelled', 'done')",
            name="ck_follow_ups_status",
        ),
        Index("idx_follow_ups_conversation_id", "conversation_id"),
        Index("idx_follow_ups_phone", "phone_whatsapp"),
        Index("idx_follow_ups_status", "status"),
        Index("idx_follow_ups_scheduled_at", "scheduled_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("conversations.id"))
    phone_whatsapp: Mapped[str | None] = mapped_column(Text)
    template: Mapped[str | None] = mapped_column(Text)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    conversation: Mapped[Optional["Conversation"]] = relationship(back_populates="follow_ups")

    def __repr__(self) -> str:
        return f"<FollowUp id={self.id} status={self.status!r} template={self.template!r}>"


class KpiEvent(Base):
    __tablename__ = "kpi_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('reply', 'photo_sent', 'seller_request', 'group_join', 'followup_sent')",
            name="ck_kpi_events_event_type",
        ),
        Index("idx_kpi_events_created_at", "created_at"),
        Index("idx_kpi_events_created_event_type", "created_at", "event_type"),
        Index("idx_kpi_events_event_type", "event_type"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    event_type: Mapped[str | None] = mapped_column(Text)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    phone_whatsapp: Mapped[str | None] = mapped_column(Text)
    event_metadata: Mapped[Any | None] = mapped_column("metadata", JsonType)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    def __repr__(self) -> str:
        return f"<KpiEvent id={self.id} event_type={self.event_type!r}>"


class Contact(Base):
    __tablename__ = "contacts"
    __table_args__ = (
        CheckConstraint(
            "lead_status IN ('lead', 'prospect', 'customer', 'archived')",
            name="ck_contacts_lead_status",
        ),
        Index("idx_contacts_phone_whatsapp", "phone_whatsapp"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    phone_whatsapp: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str | None] = mapped_column(String(160))
    email: Mapped[str | None] = mapped_column(String(255))
    company: Mapped[str | None] = mapped_column(String(160))
    tags: Mapped[list[Any]] = mapped_column(JsonType, nullable=False, default=list)
    owner_id: Mapped[str] = mapped_column(String(80), nullable=False, default="sales")
    lead_status: Mapped[str] = mapped_column(String(40), nullable=False, default="lead")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    def __repr__(self) -> str:
        return f"<Contact id={self.id} phone={self.phone_whatsapp!r} lead_status={self.lead_status!r}>"


class DealStage(Base):
    __tablename__ = "deal_stages"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    color: Mapped[str] = mapped_column(String(20), nullable=False, default="#6366f1")
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    def __repr__(self) -> str:
        return f"<DealStage id={self.id} name={self.name!r} sort_order={self.sort_order}>"


class Deal(Base):
    __tablename__ = "deals"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'won', 'lost')", name="ck_deals_status"),
        Index("idx_deals_contact_id", "contact_id"),
        Index("idx_deals_stage", "stage"),
        Index("idx_deals_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    contact_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("contacts.id"))
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    value_usd: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    stage: Mapped[str] = mapped_column(String(80), nullable=False, default="New Lead")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="open")
    expected_close: Mapped[date | None] = mapped_column(Date)
    owner_id: Mapped[str] = mapped_column(String(80), nullable=False, default="sales")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    contact: Mapped[Optional["Contact"]] = relationship()

    def __repr__(self) -> str:
        return f"<Deal id={self.id} title={self.title!r} stage={self.stage!r}>"


class Task(Base):
    __tablename__ = "tasks"
    __table_args__ = (
        CheckConstraint(
            "type IN ('call', 'meeting', 'whatsapp', 'followup', 'other')",
            name="ck_tasks_type",
        ),
        CheckConstraint(
            "status IN ('open', 'done', 'overdue')", name="ck_tasks_status"
        ),
        Index("idx_tasks_contact_id", "contact_id"),
        Index("idx_tasks_deal_id", "deal_id"),
        Index("idx_tasks_due_at", "due_at"),
        Index("idx_tasks_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    contact_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("contacts.id"))
    deal_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("deals.id"))
    type: Mapped[str] = mapped_column(String(40), nullable=False, default="followup")
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="open")
    owner_id: Mapped[str] = mapped_column(String(80), nullable=False, default="sales")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    contact: Mapped[Optional["Contact"]] = relationship()
    deal: Mapped[Optional["Deal"]] = relationship()

    def __repr__(self) -> str:
        return f"<Task id={self.id} title={self.title!r} status={self.status!r}>"


class Note(Base):
    __tablename__ = "notes"
    __table_args__ = (Index("idx_notes_contact_id", "contact_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    contact_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("contacts.id"), nullable=False
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    author: Mapped[str] = mapped_column(String(160), nullable=False, default="sales")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    contact: Mapped["Contact"] = relationship()

    def __repr__(self) -> str:
        return f"<Note id={self.id} contact_id={self.contact_id} author={self.author!r}>"


class Broadcast(Base):
    __tablename__ = "broadcasts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    sent_by: Mapped[str] = mapped_column(String(160), nullable=False, default="sales")
    total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sent_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    def __repr__(self) -> str:
        return f"<Broadcast id={self.id} total={self.total} sent={self.sent_count}>"


class BroadcastRecipient(Base):
    __tablename__ = "broadcast_recipients"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'sent', 'failed')",
            name="ck_broadcast_recipients_status",
        ),
        Index("idx_broadcast_recipients_contact_id", "contact_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    broadcast_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("broadcasts.id"), nullable=False
    )
    contact_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("contacts.id"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    provider_message_id: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    broadcast: Mapped["Broadcast"] = relationship()
    contact: Mapped["Contact"] = relationship()

    def __repr__(self) -> str:
        return (
            f"<BroadcastRecipient id={self.id} broadcast_id={self.broadcast_id} "
            f"status={self.status!r}>"
        )

def create_all(engine) -> None:
    """Create all tables registered on Base that do not yet exist."""
    Base.metadata.create_all(engine)
