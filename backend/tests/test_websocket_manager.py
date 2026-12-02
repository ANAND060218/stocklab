import asyncio

from backend.app.core.websocket import (
    CLIENT_QUEUE_CAPACITY,
    ClientOutboundQueue,
    ConnectionManager,
)


class SlowSocket:
    def __init__(self):
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def accept(self):
        return None

    async def send_json(self, _message):
        self.started.set()
        await self.release.wait()


def test_slow_websocket_client_does_not_block_broadcasts():
    async def verify():
        manager = ConnectionManager()
        socket = SlowSocket()
        await manager.connect(socket, "slow-client")
        await manager.subscribe("slow-client", ["market:NIFTY 50"])

        await manager.broadcast("market:NIFTY 50", {"type": "market_tick", "price": 1})
        await socket.started.wait()
        for price in range(CLIENT_QUEUE_CAPACITY + 10):
            await asyncio.wait_for(
                manager.broadcast(
                    "market:NIFTY 50",
                    {"type": "market_tick", "price": price},
                ),
                timeout=0.1,
            )

        assert manager._outbound["slow-client"].qsize() == 1
        assert manager._outbound["slow-client"]._items[0]["price"] == (
            CLIENT_QUEUE_CAPACITY + 9
        )
        await manager.disconnect("slow-client")

    asyncio.run(verify())


def test_reliable_websocket_events_evict_previews_before_rejecting():
    queue = ClientOutboundQueue(capacity=2)
    assert queue.put_nowait({"type": "market_tick", "channel": "market:NIFTY"})
    assert queue.put_nowait({"type": "order_event", "channel": "orders", "id": 1})
    assert queue.put_nowait({"type": "fill", "channel": "orders", "id": 2})

    messages = list(queue._items)
    assert [message["type"] for message in messages] == ["order_event", "fill"]
    assert not queue.put_nowait(
        {"type": "confirmed_signal", "channel": "strategy:1", "id": 3}
    )
    assert [message["id"] for message in queue._items] == [1, 2]
