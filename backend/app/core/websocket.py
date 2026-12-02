"""
WebSocket Connection Manager

Manages real-time connections for market data, signals, and trade updates.
"""

import asyncio
import logging
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any, Dict, Set
from fastapi import WebSocket
from backend.app.core.performance import performance_metrics

logger = logging.getLogger(__name__)
CLIENT_QUEUE_CAPACITY = 256
COALESCIBLE_MESSAGE_TYPES = {"market_tick", "indicator_preview", "strategy_update"}


class ClientOutboundQueue:
    """Bounded client buffer that coalesces previews and reserves space for events."""

    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self._items: deque[dict[str, Any]] = deque()
        self._ready = asyncio.Event()
        self.max_depth = 0

    def qsize(self) -> int:
        return len(self._items)

    def _coalescible(self, message: dict[str, Any]) -> bool:
        return message.get("type") in COALESCIBLE_MESSAGE_TYPES

    def put_nowait(self, message: dict[str, Any]) -> bool:
        queued = {**message, "__stocklab_queued_at": time.monotonic()}
        if self._coalescible(queued):
            key = (queued.get("type"), queued.get("channel"))
            for index, existing in enumerate(self._items):
                if (existing.get("type"), existing.get("channel")) == key:
                    self._items[index] = queued
                    performance_metrics.increment("websocket.messages.coalesced")
                    return True

        if len(self._items) >= self.capacity:
            evict_index = next(
                (index for index, item in enumerate(self._items) if self._coalescible(item)),
                None,
            )
            if evict_index is not None:
                del self._items[evict_index]
                performance_metrics.increment("websocket.messages.coalesced")
            elif self._coalescible(queued):
                performance_metrics.increment("websocket.messages.preview_dropped")
                return True
            else:
                return False

        self._items.append(queued)
        self._ready.set()
        self.max_depth = max(self.max_depth, self.qsize())
        performance_metrics.set_gauge("websocket.max_queue_depth", self.max_depth)
        return True

    async def get(self) -> dict[str, Any]:
        while not self._items:
            self._ready.clear()
            await self._ready.wait()
        return self._items.popleft()


class ConnectionManager:
    """WebSocket connection manager for real-time updates."""
    
    def __init__(self):
        self.active_connections: Dict[str, WebSocket] = {}
        self.subscriptions: Dict[str, Set[str]] = {}  # client_id -> set of channels
        self._outbound: Dict[str, ClientOutboundQueue] = {}
        self._sender_tasks: Dict[str, asyncio.Task] = {}
        self._slow_disconnect_tasks: set[asyncio.Task] = set()
        self._disconnecting_clients: set[str] = set()
        self._lock = asyncio.Lock()
    
    async def connect(self, websocket: WebSocket, client_id: str):
        """Accept new WebSocket connection."""
        await websocket.accept()
        async with self._lock:
            self.active_connections[client_id] = websocket
            self.subscriptions[client_id] = set()
            queue = ClientOutboundQueue(CLIENT_QUEUE_CAPACITY)
            self._outbound[client_id] = queue
            self._sender_tasks[client_id] = asyncio.create_task(
                self._send_loop(client_id, websocket, queue),
                name=f"stocklab-websocket-sender-{client_id}",
            )
        logger.info(f"WebSocket client connected: {client_id}")
    
    async def disconnect(self, client_id: str):
        """Remove WebSocket connection."""
        async with self._lock:
            self.active_connections.pop(client_id, None)
            self.subscriptions.pop(client_id, None)
            self._outbound.pop(client_id, None)
            sender = self._sender_tasks.pop(client_id, None)
        if sender and sender is not asyncio.current_task():
            sender.cancel()
        logger.info(f"WebSocket client disconnected: {client_id}")

    async def _send_loop(
        self,
        client_id: str,
        websocket: WebSocket,
        queue: asyncio.Queue[dict],
    ) -> None:
        try:
            while True:
                message = await queue.get()
                queued_at = message.pop("__stocklab_queued_at", None)
                if queued_at is not None:
                    performance_metrics.record_latency(
                        "websocket.queue_wait",
                        (time.monotonic() - queued_at) * 1000,
                    )
                await websocket.send_json(message)
                performance_metrics.increment("websocket.messages.sent")
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug("WebSocket sender failed for client %s", client_id, exc_info=True)
            await self.disconnect(client_id)

    def _enqueue(self, queue: ClientOutboundQueue, message: dict) -> bool:
        return queue.put_nowait(message)

    def _schedule_slow_client_disconnect(self, client_id: str) -> None:
        if client_id in self._disconnecting_clients:
            return
        self._disconnecting_clients.add(client_id)
        task = asyncio.create_task(
            self._disconnect_slow_client(client_id),
            name=f"stocklab-slow-websocket-disconnect-{client_id}",
        )
        self._slow_disconnect_tasks.add(task)
        def finish(completed: asyncio.Task) -> None:
            self._slow_disconnect_tasks.discard(completed)
            self._disconnecting_clients.discard(client_id)
        task.add_done_callback(finish)

    async def _disconnect_slow_client(self, client_id: str) -> None:
        async with self._lock:
            websocket = self.active_connections.get(client_id)
        if websocket is not None:
            logger.warning(
                "Disconnecting slow WebSocket client %s; reliable event queue is full.",
                client_id,
            )
            performance_metrics.increment("websocket.slow_client_disconnects")
            try:
                await asyncio.wait_for(
                    websocket.close(
                        code=1013,
                        reason="Client is too slow; reconnect to reload persisted events.",
                    ),
                    timeout=1.0,
                )
            except Exception:
                logger.debug("Could not close slow WebSocket client %s.", client_id, exc_info=True)
            await self.disconnect(client_id)
    
    async def subscribe(self, client_id: str, channels: list):
        """Subscribe client to specific channels."""
        async with self._lock:
            if client_id in self.subscriptions:
                self.subscriptions[client_id].update(channels)
        logger.info(f"Client {client_id} subscribed to: {channels}")
    
    async def unsubscribe(self, client_id: str, channels: list):
        """Unsubscribe client from channels."""
        async with self._lock:
            if client_id in self.subscriptions:
                for ch in channels:
                    self.subscriptions[client_id].discard(ch)
    
    async def broadcast(self, channel: str, message: dict):
        """Queue channel updates without waiting for client socket writes."""
        outgoing = {
            **message,
            "channel": channel,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        overflowed: list[str] = []
        async with self._lock:
            for client_id in self.active_connections:
                if channel in self.subscriptions.get(client_id, set()):
                    queue = self._outbound.get(client_id)
                    if queue is not None and not self._enqueue(queue, outgoing):
                        overflowed.append(client_id)
        for client_id in overflowed:
            self._schedule_slow_client_disconnect(client_id)
    
    async def broadcast_all(self, message: dict):
        """Queue a message for connected clients without blocking its producer."""
        outgoing = {**message, "timestamp": datetime.now(timezone.utc).isoformat()}
        overflowed: list[str] = []
        async with self._lock:
            for client_id in self.active_connections:
                queue = self._outbound.get(client_id)
                if queue is not None and not self._enqueue(queue, outgoing):
                    overflowed.append(client_id)
        for client_id in overflowed:
            self._schedule_slow_client_disconnect(client_id)
    
    async def send_to_client(self, client_id: str, message: dict):
        """Queue a direct message for one client."""
        overflowed = False
        async with self._lock:
            queue = self._outbound.get(client_id)
            if queue is not None:
                overflowed = not self._enqueue(
                    queue,
                    {**message, "timestamp": datetime.now(timezone.utc).isoformat()},
                )
        if overflowed:
            self._schedule_slow_client_disconnect(client_id)
    
    def get_client_count(self) -> int:
        """Get number of connected clients."""
        return len(self.active_connections)

    def get_metrics(self) -> dict[str, int]:
        depths = [queue.qsize() for queue in self._outbound.values()]
        metrics = performance_metrics.snapshot()["counters"]
        return {
            "connected_clients": len(self.active_connections),
            "total_queue_depth": sum(depths),
            "max_client_queue_depth": max(depths, default=0),
            "queue_capacity_per_client": CLIENT_QUEUE_CAPACITY,
            "messages_sent": metrics.get("websocket.messages.sent", 0),
            "messages_coalesced": metrics.get("websocket.messages.coalesced", 0),
            "slow_client_disconnects": metrics.get("websocket.slow_client_disconnects", 0),
            "preview_messages_dropped": metrics.get(
                "websocket.messages.preview_dropped", 0
            ),
        }


# Global instance
ws_manager = ConnectionManager()
