"""PostHog client: analytics capture that never breaks the caller."""

import logging
from typing import Any

from truckde_shared.config import get_settings

logger = logging.getLogger(__name__)

_client = None


def get_posthog():
    """Return a Posthog client, or None when no API key is configured."""
    global _client
    if _client is not None:
        return _client
    settings = get_settings()
    if not settings.posthog_api_key:
        return None
    import posthog

    _client = posthog.Posthog(
        api_key=settings.posthog_api_key,
        host=settings.posthog_host,
    )
    return _client


def capture(event: str, distinct_id: str, properties: dict[str, Any] | None = None) -> None:
    """Send an event to PostHog; never raise, just log failures."""
    try:
        client = get_posthog()
        if client is None:
            return
        client.capture(event=event, distinct_id=distinct_id, properties=properties or {})
    except Exception:
        logger.exception("PostHog capture failed for event=%s", event)
