"""Async Server-Sent Events broadcaster with keep-alive heartbeats."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import AsyncIterator
from typing import Any

from app.core.time_utils import now_iso

DEFAULT_HEARTBEAT_SEC = 25.0
CLIENT_QUEUE_SIZE = 256
HEARTBEAT_FRAME = ": ping\n\n"
SSE_EVENTS = frozenset(
    {"connected", "sync_started", "sync_completed", "sync_error", "reconciliation_updated"}
)


def format_sse(event: str, data: dict[str, Any]) -> str:
    """Serialize a named SSE frame with a camelCase JSON payload."""
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event}\ndata: {payload}\n\n"


class _Subscriber:
    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop
        self.queue: asyncio.Queue[str] = asyncio.Queue(maxsize=CLIENT_QUEUE_SIZE)

    def offer(self, frame: str) -> None:
        try:
            self.queue.put_nowait(frame)
        except asyncio.QueueFull:
            # Slow consumer: drop its oldest frame so it always sees the freshest state.
            try:
                self.queue.get_nowait()
                self.queue.put_nowait(frame)
            except (asyncio.QueueEmpty, asyncio.QueueFull):
                pass


class SSEHub:
    """Fan-out hub; ``publish`` is safe to call from the event loop or worker threads."""

    def __init__(self, heartbeat_sec: float = DEFAULT_HEARTBEAT_SEC) -> None:
        self.heartbeat_sec = heartbeat_sec
        self._subscribers: set[_Subscriber] = set()
        self._lock = threading.Lock()

    @property
    def client_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    def subscribe(self) -> _Subscriber:
        sub = _Subscriber(asyncio.get_running_loop())
        with self._lock:
            self._subscribers.add(sub)
        return sub

    def unsubscribe(self, sub: _Subscriber) -> None:
        with self._lock:
            self._subscribers.discard(sub)

    def publish(self, event: str, data: dict[str, Any] | None = None) -> int:
        """Broadcast an event to every connected client; returns the recipient count."""
        if event not in SSE_EVENTS:
            raise ValueError(f"Unknown SSE event: {event}")
        frame = format_sse(event, data or {})
        with self._lock:
            targets = list(self._subscribers)
        for sub in targets:
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is sub.loop:
                sub.offer(frame)
            else:
                try:
                    sub.loop.call_soon_threadsafe(sub.offer, frame)
                except RuntimeError:  # loop closed
                    self.unsubscribe(sub)
        return len(targets)

    async def stream(
        self,
        connected_data: dict[str, Any] | None = None,
        heartbeat_sec: float | None = None,
    ) -> AsyncIterator[str]:
        """Yield SSE frames for one client: ``connected`` first, then events + heartbeats."""
        interval = self.heartbeat_sec if heartbeat_sec is None else heartbeat_sec
        sub = self.subscribe()
        try:
            data = {"serverTime": now_iso(), "lastSyncAt": None}
            data.update(connected_data or {})
            yield format_sse("connected", data)
            while True:
                try:
                    frame = await asyncio.wait_for(sub.queue.get(), timeout=interval)
                except TimeoutError:
                    yield HEARTBEAT_FRAME
                    continue
                yield frame
        finally:
            self.unsubscribe(sub)
