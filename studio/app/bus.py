"""In-memory pub/sub bus for the live SSE ops feed."""

import asyncio
from typing import Any


class EventBus:
    def __init__(self) -> None:
        self._queues: dict[str, asyncio.Queue] = {}

    def subscribe(self, client_id: str) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue()
        self._queues[client_id] = queue
        return queue

    def unsubscribe(self, client_id: str) -> None:
        self._queues.pop(client_id, None)

    def publish(self, event: dict[str, Any]) -> None:
        dead: list[str] = []
        for client_id, queue in self._queues.items():
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                dead.append(client_id)
        for client_id in dead:
            self.unsubscribe(client_id)


bus = EventBus()
