"""Small httpx helper with an injectable transport for tests."""

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_transport: httpx.BaseTransport | None = None


def set_transport(transport: httpx.BaseTransport | None) -> None:
    global _transport
    _transport = transport


def post_json(url: str, payload: dict[str, Any], timeout: float = 10.0) -> Any:
    with httpx.Client(timeout=timeout, transport=_transport) as client:
        resp = client.post(url, json=payload)
        resp.raise_for_status()
        return resp.json()