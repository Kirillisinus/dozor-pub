"""Шина событий: рассылка событий подписчикам (потоку SSE и др.)."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

logger = logging.getLogger(__name__)


class EventBus:
    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self._queues: set[asyncio.Queue[dict | None]] = set()

    def publish(self, event: dict) -> None:
        for queue in tuple(self._queues):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                logger.warning("Очередь подписчика переполнена, поток закрыт")
                self._disconnect(queue)

    def _disconnect(self, queue: asyncio.Queue[dict | None]) -> None:
        self._queues.discard(queue)
        while not queue.empty():
            queue.get_nowait()
        queue.put_nowait(None)

    def disconnect(self) -> None:
        for queue in tuple(self._queues):
            self._disconnect(queue)

    @asynccontextmanager
    async def subscribe(self) -> AsyncIterator[asyncio.Queue[dict | None]]:
        queue: asyncio.Queue[dict | None] = asyncio.Queue(maxsize=1000)
        self._queues.add(queue)
        try:
            yield queue
        finally:
            self._queues.discard(queue)
