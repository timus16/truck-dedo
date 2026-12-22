"""In-process bounded SSE event bus (with optional Redis Pub/Sub hook)."""

import asyncio
import json
import logging
import os
from collections.abc import AsyncIterator
from typing import Any

logger = logging.getLogger(__name__)


class EventBus:
    def __init__(self, max_queue_size: int = 100) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._max_queue_size = max_queue_size

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self._max_queue_size)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(queue)

    def publish(self, event: dict[str, Any]) -> None:
        dead: list[asyncio.Queue[dict[str, Any]]] = []
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                dead.append(queue)
        for queue in dead:
            self._subscribers.discard(queue)

        redis_url = os.environ.get("REDIS_URL", "")
        if redis_url:
            self._publish_redis_best_effort(redis_url, event)

    @staticmethod
    def _publish_redis_best_effort(redis_url: str, event: dict[str, Any]) -> None:
        try:
            import redis  # type: ignore[import-not-found]

            client = redis.from_url(redis_url, socket_connect_timeout=1, socket_timeout=1)
            client.publish("truckdedo:events", json.dumps(event, default=str))
        except Exception as exc:  # noqa: BLE001 - best-effort fan-out
            logger.debug("Redis SSE fan-out skipped: %s", exc)

    async def stream(self) -> AsyncIterator[dict[str, Any]]:
        queue = self.subscribe()
        try:
            while True:
                yield await queue.get()
        finally:
            self.unsubscribe(queue)


bus = EventBus()
