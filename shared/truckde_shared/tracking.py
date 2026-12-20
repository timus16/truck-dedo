"""KPI event tracking: DB insert + optional PostHog capture, never raises."""

import logging
from typing import Any
from uuid import UUID

from sqlalchemy import Engine

from truckde_shared.models import KpiEvent

logger = logging.getLogger(__name__)

KPI_EVENT_TO_POSTHOG = {
    "reply": "reply_received",
    "photo_sent": "photo_sent",
    "seller_request": "seller_request_submitted",
    "group_join": "group_joined",
    "followup_sent": "followup_sent",
}


def track(
    engine: Engine,
    event_type: str,
    phone_whatsapp: str | None = None,
    conversation_id: UUID | None = None,
    metadata: dict[str, Any] | None = None,
    posthog_enabled: bool = True,
) -> None:
    """Insert a KpiEvent row and optionally fire a PostHog event.

    Never raises: all failures are logged and swallowed.
    """
    try:
        with engine.begin() as conn:
            conn.execute(
                KpiEvent.__table__.insert().values(
                    event_type=event_type,
                    phone_whatsapp=phone_whatsapp,
                    conversation_id=conversation_id,
                    metadata=metadata,
                )
            )
    except Exception:
        logger.exception("Failed to insert KpiEvent event_type=%s", event_type)
        return

    if not posthog_enabled:
        return

    posthog_event = KPI_EVENT_TO_POSTHOG.get(event_type)
    if posthog_event is None:
        return
    if not phone_whatsapp:
        return

    try:
        from truckde_shared import posthog_client

        posthog_client.capture(
            posthog_event, distinct_id=phone_whatsapp, properties=metadata
        )
    except Exception:
        logger.exception("PostHog capture failed for event_type=%s", event_type)
