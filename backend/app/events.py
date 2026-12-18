"""In-process event bus feeding WebSocket clients.

Background threads (OCR, EPUB builds, the KDP browser) publish events with
``publish``; it is thread-safe and hands the event to the asyncio loop.
"""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

log = logging.getLogger("bookpilot.events")

GLOBAL = "*"


class EventBus:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._subs: dict[str, set[asyncio.Queue]] = defaultdict(set)

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self, channel: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        self._subs[channel].add(q)
        return q

    def unsubscribe(self, channel: str, q: asyncio.Queue) -> None:
        self._subs[channel].discard(q)

    def _deliver(self, channel: str, event: dict) -> None:
        for ch in (channel, GLOBAL):
            for q in list(self._subs.get(ch, ())):
                try:
                    q.put_nowait(event)
                except asyncio.QueueFull:
                    log.warning("dropping event for slow websocket client")

    def publish(self, project_id: str | None, type_: str, data: dict[str, Any] | None = None) -> None:
        event = {
            "type": type_,
            "project_id": project_id,
            "at": datetime.now(timezone.utc).isoformat(),
            "data": data or {},
        }
        channel = project_id or GLOBAL
        if self._loop is None or self._loop.is_closed():
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self._loop:
            self._deliver(channel, event)
        else:
            self._loop.call_soon_threadsafe(self._deliver, channel, event)


bus = EventBus()
