"""SQLAlchemy 2.0 ORM models for the studio service.

Pitches and distributions live alongside the shared ``truckde_shared`` models
on the same declarative ``Base``. ``Vehicle`` is reused from
``truckde_shared.models`` for the foreign key.
"""

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, JSON, Text, Uuid, func
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Mapped, mapped_column, relationship

from truckde_shared.models import Base, Vehicle

JsonType = JSON(none_as_null=True).with_variant(postgresql.JSONB, "postgresql")


class Pitch(Base):
    __tablename__ = "pitches"
    __table_args__ = (
        CheckConstraint("channel IN ('whatsapp', 'facebook', 'instagram', 'generic')", name="ck_pitches_channel"),
        CheckConstraint(
            "status IN ('draft', 'pending', 'published', 'failed', 'sent')", name="ck_pitches_status"
        ),
        Index("idx_pitches_vehicle_id", "vehicle_id"),
        Index("idx_pitches_channel_status", "channel", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    vehicle_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid, ForeignKey("vehicles.id", ondelete="CASCADE"), nullable=True
    )
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    images: Mapped[list] = mapped_column(JsonType, default=list)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="draft")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    error: Mapped[Optional[str]] = mapped_column(Text)
    event_metadata: Mapped[Optional[Any]] = mapped_column("metadata", JsonType)

    vehicle: Mapped[Optional["Vehicle"]] = relationship(foreign_keys=[vehicle_id])
    distributions: Mapped[list["Distribution"]] = relationship(
        back_populates="pitch", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Pitch id={self.id} channel={self.channel!r} status={self.status!r}>"


class Distribution(Base):
    __tablename__ = "distributions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'sent', 'delivered', 'failed', 'draft-only')",
            name="ck_distributions_status",
        ),
        Index("idx_distributions_pitch_id", "pitch_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    pitch_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("pitches.id", ondelete="CASCADE"), nullable=False
    )
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    target: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    provider_message_id: Mapped[Optional[str]] = mapped_column(Text)
    error: Mapped[Optional[str]] = mapped_column(Text)

    pitch: Mapped["Pitch"] = relationship(back_populates="distributions")

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Distribution id={self.id} channel={self.channel!r} status={self.status!r}>"
