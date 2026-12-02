"""
In-process event bus for market data fan-out and internal signaling.

Supports both sync and async callbacks.  Thread-safe subscribe / unsubscribe.
"""

from __future__ import annotations

import asyncio
import enum
import threading
from collections import defaultdict
from typing import Any, Callable, Coroutine, Union

from loguru import logger

# ── Event types ──────────────────────────────────────────────────────────

class EventType(str, enum.Enum):
    """All event types recognised by the event bus."""

    TICK = "TICK"
    CANDLE = "CANDLE"
    CANDLE_1M = "CANDLE_1M"
    CANDLE_5M = "CANDLE_5M"
    CANDLE_15M = "CANDLE_15M"
    CANDLE_1H = "CANDLE_1H"
    CANDLE_1D = "CANDLE_1D"
    OPTION_CHAIN = "OPTION_CHAIN"
    SIGNAL = "SIGNAL"
    ORDER = "ORDER"
    FILL = "FILL"
    POSITION = "POSITION"


# Type alias for subscriber callbacks
SyncCallback = Callable[..., Any]
AsyncCallback = Callable[..., Coroutine[Any, Any, Any]]
Callback = Union[SyncCallback, AsyncCallback]


# ── EventBus ─────────────────────────────────────────────────────────────

class EventBus:
    """Simple publish / subscribe event bus.

    * Subscribers receive ``(event_type, data)`` when :meth:`publish` is called.
    * Both sync and async callbacks are supported.
    * ``subscribe`` returns a unique subscription id that can be passed to
      ``unsubscribe``.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: dict[EventType, dict[int, Callback]] = defaultdict(dict)
        self._next_id: int = 0

    # ── Subscribe / Unsubscribe ──────────────────────────────────────────

    def subscribe(self, event_type: EventType, callback: Callback) -> int:
        """Register *callback* for *event_type*.  Returns a subscription id."""
        with self._lock:
            sub_id = self._next_id
            self._next_id += 1
            self._subscribers[event_type][sub_id] = callback
        logger.debug("EventBus: subscribed {} → sub_id={}", event_type.value, sub_id)
        return sub_id

    def unsubscribe(self, event_type: EventType, sub_id: int) -> bool:
        """Remove a previously registered subscription.  Returns ``True`` on success."""
        with self._lock:
            removed = self._subscribers[event_type].pop(sub_id, None) is not None
        if removed:
            logger.debug("EventBus: unsubscribed sub_id={} from {}", sub_id, event_type.value)
        return removed

    # ── Publish ──────────────────────────────────────────────────────────

    async def publish(self, event_type: EventType, data: Any = None) -> None:
        """Fan-out *data* to every subscriber of *event_type*.

        Async callbacks are awaited; sync callbacks are called directly.
        Errors in individual callbacks are logged but never propagate.
        """
        with self._lock:
            callbacks = list(self._subscribers[event_type].values())

        for cb in callbacks:
            try:
                if asyncio.iscoroutinefunction(cb):
                    await cb(event_type, data)
                else:
                    cb(event_type, data)
            except Exception:
                logger.opt(exception=True).warning(
                    "EventBus: error in callback for {}", event_type.value
                )

    def publish_sync(self, event_type: EventType, data: Any = None) -> None:
        """Fire-and-forget publish from synchronous code.

        If an event loop is already running the coroutines are scheduled on it;
        otherwise they are skipped and only sync callbacks are invoked.
        """
        with self._lock:
            callbacks = list(self._subscribers[event_type].values())

        for cb in callbacks:
            try:
                if asyncio.iscoroutinefunction(cb):
                    try:
                        loop = asyncio.get_running_loop()
                        loop.create_task(cb(event_type, data))
                    except RuntimeError:
                        pass  # no running loop – skip async callbacks
                else:
                    cb(event_type, data)
            except Exception:
                logger.opt(exception=True).warning(
                    "EventBus: error in sync callback for {}", event_type.value
                )

    # ── Introspection ────────────────────────────────────────────────────

    def subscriber_count(self, event_type: EventType) -> int:
        """Return the number of active subscribers for *event_type*."""
        with self._lock:
            return len(self._subscribers[event_type])

    def clear(self) -> None:
        """Remove **all** subscriptions (useful for testing)."""
        with self._lock:
            self._subscribers.clear()
            self._next_id = 0


# ── Module-level singleton ───────────────────────────────────────────────
event_bus = EventBus()

