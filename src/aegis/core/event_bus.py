"""In-process asynchronous event bus with pattern subscriptions.

Topic model
-----------
An :class:`~aegis.contracts.Envelope` does not carry a separate topic field,
so the bus derives topics from its ``source`` and ``type``:

``SCOUT_01.TELEMETRY`` · ``SCOUT_01.telemetry`` · ``drone.SCOUT_01.telemetry``

Patterns are segment-wise: ``drone.*.telemetry`` matches the third form,
``SCOUT_01.*`` matches the first two, and the special pattern ``*`` matches
every event.

Delivery policy
---------------
Each subscriber owns a bounded :class:`asyncio.Queue`.

- ``lossy=True`` (telemetry/detections): when the queue is full, the oldest
  queued event is discarded and ``dropped_count`` is incremented.
- ``lossy=False`` (commands/incidents): the publisher applies backpressure
  and waits for space.  No event is ever dropped.

Every subscriber runs in its own worker task; a handler exception is logged
and counted in ``handler_errors`` without affecting other subscribers or
killing the worker.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from aegis.contracts import Envelope, EventType

logger = logging.getLogger(__name__)

EventHandler = Callable[[Envelope], Awaitable[None]]
"""Async callback invoked for every matching event."""

__all__ = [
    "EventBus",
    "EventHandler",
    "InProcBus",
    "Subscription",
    "event_topics",
    "topic_matches",
]


def event_topics(ev: Envelope) -> tuple[str, ...]:
    """Return every topic form that can match this event."""
    event_name = ev.type.value
    return (
        f"{ev.source}.{event_name}",
        f"{ev.source}.{event_name.lower()}",
        f"drone.{ev.source}.{event_name.lower()}",
    )


def topic_matches(pattern: str, topic: str) -> bool:
    """Match a dot-separated pattern against a topic.

    ``*`` matches any single segment, and the bare pattern ``*`` matches every
    topic regardless of its number of segments.
    """
    if pattern == "*":
        return True

    pattern_parts = pattern.split(".")
    topic_parts = topic.split(".")
    if len(pattern_parts) != len(topic_parts):
        return False

    return all(
        pattern_part == "*" or pattern_part == topic_part
        for pattern_part, topic_part in zip(pattern_parts, topic_parts, strict=True)
    )


@dataclass
class Subscription:
    """A live subscription with its queue, worker task and counters."""

    pattern: str
    handler: EventHandler
    queue: asyncio.Queue[Envelope]
    lossy: bool
    dropped_count: int = 0
    handler_errors: int = 0
    backpressure_count: int = 0
    _task: asyncio.Task[None] | None = field(default=None, repr=False)
    _closed: bool = field(default=False, repr=False)

    @property
    def closed(self) -> bool:
        """Whether this subscription has been closed."""
        return self._closed

    def start(self) -> None:
        """Start the delivery worker (idempotent)."""
        if self._task is None and not self._closed:
            self._task = asyncio.create_task(
                self._run(), name=f"aegis-eventbus-{self.pattern}"
            )

    async def close(self) -> None:
        """Stop the worker and discard any queued events (idempotent)."""
        if self._closed:
            return
        self._closed = True
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        while not self.queue.empty():
            self.queue.get_nowait()
            self.queue.task_done()

    async def _run(self) -> None:
        while True:
            event = await self.queue.get()
            try:
                await self.handler(event)
            except Exception:
                self.handler_errors += 1
                logger.exception(
                    "event handler failed (pattern=%s, event_id=%s)",
                    self.pattern,
                    event.event_id,
                )
            finally:
                self.queue.task_done()


@runtime_checkable
class EventBus(Protocol):
    """Pub/Sub interface used by every layer."""

    async def publish(self, ev: Envelope) -> None:
        """Publish one event to every matching subscription."""
        ...

    def subscribe(
        self,
        pattern: str,
        handler: EventHandler,
        *,
        qsize: int = 1000,
        lossy: bool = False,
    ) -> Subscription:
        """Register a handler and return its subscription handle."""
        ...


class InProcBus:
    """Single-process asyncio event bus (the default backend)."""

    def __init__(self) -> None:
        self._subscriptions: list[Subscription] = []

    @property
    def dropped_count(self) -> int:
        """Total number of events dropped across all lossy subscriptions."""
        return sum(subscription.dropped_count for subscription in self._subscriptions)

    def subscribe(
        self,
        pattern: str,
        handler: EventHandler,
        *,
        qsize: int = 1000,
        lossy: bool = False,
    ) -> Subscription:
        if not pattern.strip():
            raise ValueError("pattern cannot be empty")
        if qsize <= 0:
            raise ValueError("qsize must be positive")

        queue: asyncio.Queue[Envelope] = asyncio.Queue(maxsize=qsize)
        subscription = Subscription(
            pattern=pattern,
            handler=handler,
            queue=queue,
            lossy=lossy,
        )
        subscription.start()
        self._subscriptions.append(subscription)
        return subscription

    async def publish(self, ev: Envelope) -> None:
        topics = event_topics(ev)
        matching = [
            subscription
            for subscription in tuple(self._subscriptions)
            if not subscription.closed
            and any(
                topic_matches(subscription.pattern, topic) for topic in topics
            )
        ]
        if matching:
            await asyncio.gather(
                *(self._enqueue(subscription, ev) for subscription in matching)
            )

    async def _enqueue(self, subscription: Subscription, ev: Envelope) -> None:
        if not subscription.queue.full():
            subscription.queue.put_nowait(ev)
            return

        if subscription.lossy or ev.type is EventType.TELEMETRY:
            try:
                subscription.queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            else:
                subscription.dropped_count += 1
                subscription.queue.task_done()
            subscription.queue.put_nowait(ev)
            return

        # lossy=False: never drop; block the publisher until the subscriber
        # drains a slot.  This is deliberate backpressure for commands and
        # incidents.
        subscription.backpressure_count += 1
        logger.warning(
            "event bus backpressure on %s; blocking publisher", subscription.pattern
        )
        await subscription.queue.put(ev)

    async def close(self) -> None:
        """Close every subscription and stop all worker tasks."""
        subscriptions, self._subscriptions = self._subscriptions, []
        await asyncio.gather(
            *(subscription.close() for subscription in subscriptions)
        )
