"""Upstox Market Data Feed V3 client for low-latency live prices."""

from __future__ import annotations

import asyncio
import json
import logging
import struct
import time
from datetime import datetime, timezone
from typing import Any

import httpx
import websockets

from backend.app.core.config import settings
from backend.app.core.events import EventType, event_bus
from backend.app.core.performance import performance_metrics
from backend.app.core.websocket import ws_manager
from backend.app.market_data.live_candles import LiveCandleBuilder
from backend.app.market_data.upstox_history import INSTRUMENT_KEYS

logger = logging.getLogger(__name__)
UPSTOX_BASE_URL = "https://api.upstox.com"

SYMBOLS_BY_KEY: dict[str, set[str]] = {}
SYMBOL_BY_KEY: dict[str, str] = {}
for symbol, instrument_key in INSTRUMENT_KEYS.items():
    SYMBOLS_BY_KEY.setdefault(instrument_key, set()).add(symbol)
    SYMBOL_BY_KEY.setdefault(instrument_key, symbol)


def _read_varint(data: bytes, offset: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while offset < len(data):
        byte = data[offset]
        offset += 1
        value |= (byte & 0x7F) << shift
        if byte < 0x80:
            return value, offset
        shift += 7
        if shift >= 70:
            break
    raise ValueError("Malformed protobuf varint.")


def _fields(data: bytes):
    offset = 0
    while offset < len(data):
        tag, offset = _read_varint(data, offset)
        field_number, wire_type = tag >> 3, tag & 7
        if field_number == 0:
            raise ValueError("Malformed protobuf field number.")
        if wire_type == 0:
            value, offset = _read_varint(data, offset)
        elif wire_type == 1:
            end = offset + 8
            if end > len(data):
                raise ValueError("Truncated protobuf fixed64 value.")
            value = data[offset:end]
            offset = end
        elif wire_type == 2:
            length, offset = _read_varint(data, offset)
            end = offset + length
            if end > len(data):
                raise ValueError("Truncated protobuf message.")
            value = data[offset:end]
            offset = end
        elif wire_type == 5:
            end = offset + 4
            if end > len(data):
                raise ValueError("Truncated protobuf fixed32 value.")
            value = data[offset:end]
            offset = end
        else:
            raise ValueError(f"Unsupported protobuf wire type {wire_type}.")
        yield field_number, wire_type, value


def _double_message(data: bytes, field_number: int) -> float | None:
    import struct

    for number, wire_type, value in _fields(data):
        if number == field_number and wire_type == 1:
            return struct.unpack("<d", value)[0]
    return None


def _parse_quote(quote_bytes: bytes) -> dict[str, float | int]:
    bid_qty = 0
    bid_price = 0.0
    ask_qty = 0
    ask_price = 0.0
    for num, wire, val in _fields(quote_bytes):
        if num == 1 and wire == 0:
            bid_qty = int(val)
        elif num == 2 and wire == 1:
            bid_price = struct.unpack("<d", val)[0]
        elif num == 3 and wire == 0:
            ask_qty = int(val)
        elif num == 4 and wire == 1:
            ask_price = struct.unpack("<d", val)[0]
    return {
        "bid_quantity": bid_qty,
        "bid_price": bid_price,
        "ask_quantity": ask_qty,
        "ask_price": ask_price,
    }


def decode_feed_payload(payload: bytes) -> list[dict[str, Any]]:
    """Decode only quote fields from Upstox's documented V3 protobuf envelope."""
    updates = []
    feed_timestamp = next(
        (
            value
            for number, wire_type, value in _fields(payload)
            if number == 3 and wire_type == 0
        ),
        None,
    )
    for field_number, wire_type, map_entry in _fields(payload):
        if field_number != 2 or wire_type != 2:
            continue
        instrument_key = None
        feed_data = None
        for entry_number, entry_wire, entry_value in _fields(map_entry):
            if entry_number == 1 and entry_wire == 2:
                instrument_key = entry_value.decode("utf-8")
            elif entry_number == 2 and entry_wire == 2:
                feed_data = entry_value
        if not instrument_key or feed_data is None:
            continue

        ltpc_data = None
        market_level_data = None
        market_ohlc = None
        first_depth_data = None
        for feed_field, feed_wire, feed_value in _fields(feed_data):
            if feed_wire != 2:
                continue
            if feed_field == 1:
                ltpc_data = feed_value
                break
            if feed_field == 3:
                for sub_number, sub_wire, sub_value in _fields(feed_value):
                    if sub_wire != 2:
                        continue
                    if sub_number == 1:
                        ltpc_data = sub_value
                    elif sub_number == 2:
                        first_depth_data = sub_value
                break
            if feed_field == 2:
                for full_field, full_wire, full_value in _fields(feed_value):
                    if full_wire != 2 or full_field not in (1, 2):
                        continue
                    ohlc_field = 4 if full_field == 1 else 2
                    for full_feed_field, full_feed_wire, full_feed_value in _fields(full_value):
                        if full_feed_wire != 2:
                            continue
                        if full_feed_field == 1:
                            ltpc_data = full_feed_value
                        elif full_feed_field == 2 and full_field == 1:
                            market_level_data = full_feed_value
                        elif full_feed_field == ohlc_field:
                            market_ohlc = full_feed_value
                    if ltpc_data is not None or market_ohlc is not None or market_level_data is not None:
                        break

        ltp = _double_message(ltpc_data, 1) if ltpc_data is not None else None
        ltt = None
        current_bar_timestamp = None
        last_trade_quantity = None
        previous_close = None
        if ltpc_data is not None:
            ltt = next(
                (
                    value
                    for number, wire_type, value in _fields(ltpc_data)
                    if number == 2 and wire_type == 0
                ),
                None,
            )
            last_trade_quantity = next(
                (
                    value
                    for number, wire_type, value in _fields(ltpc_data)
                    if number == 3 and wire_type == 0
                ),
                None,
            )
            previous_close = _double_message(ltpc_data, 4)
        if (ltp is None or ltp <= 0) and market_ohlc is not None:
            current_bars = []
            for bar in _fields(market_ohlc):
                number, wire_type, value = bar
                if number != 1 or wire_type != 2:
                    continue
                interval = next(
                    (
                        field_value.decode("utf-8")
                        for field_number, field_wire, field_value in _fields(value)
                        if field_number == 1
                        and field_wire == 2
                        and field_value.startswith(b"I")
                    ),
                    None,
                )
                close = _double_message(value, 5)
                timestamp = next(
                    (
                        field_value
                        for field_number, field_wire, field_value in _fields(value)
                        if field_number == 7 and field_wire == 0
                    ),
                    None,
                )
                if interval == "I1" and close is not None and close > 0:
                    current_bars.append((timestamp or 0, close))
            if current_bars:
                current_bar_timestamp, ltp = max(current_bars)
        if ltp is None or ltp <= 0:
            continue

        depth_levels: list[dict[str, Any]] = []
        if market_level_data is not None:
            for ml_num, ml_wire, ml_val in _fields(market_level_data):
                if ml_num == 1 and ml_wire == 2:
                    depth_levels.append(_parse_quote(ml_val))
        elif first_depth_data is not None:
            depth_levels.append(_parse_quote(first_depth_data))

        depth_bids = [
            {"price": float(q["bid_price"]), "quantity": int(q["bid_quantity"])}
            for q in depth_levels
            if float(q.get("bid_price", 0)) > 0 and int(q.get("bid_quantity", 0)) > 0
        ]
        depth_asks = [
            {"price": float(q["ask_price"]), "quantity": int(q["ask_quantity"])}
            for q in depth_levels
            if float(q.get("ask_price", 0)) > 0 and int(q.get("ask_quantity", 0)) > 0
        ]
        best_bid = depth_bids[0]["price"] if depth_bids else None
        best_ask = depth_asks[0]["price"] if depth_asks else None
        best_bid_qty = depth_bids[0]["quantity"] if depth_bids else None
        best_ask_qty = depth_asks[0]["quantity"] if depth_asks else None

        record = {
            "instrument_key": instrument_key,
            "symbol": SYMBOL_BY_KEY.get(instrument_key),
            "ltp": ltp,
            "exchange_timestamp": ltt or feed_timestamp or current_bar_timestamp,
            "last_trade_quantity": float(last_trade_quantity or 0),
            "previous_close": previous_close,
        }
        if depth_levels:
            record.update({
                "bid": best_bid,
                "ask": best_ask,
                "bid_qty": best_bid_qty,
                "ask_qty": best_ask_qty,
                "depth_bids": depth_bids,
                "depth_asks": depth_asks,
                "depth_levels": depth_levels,
            })
        updates.append(record)
    return updates


class UpstoxMarketDataFeed:
    """Maintains a shared V3 feed and caches the latest tick by symbol."""

    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._symbols: set[str] = set()
        self._strategy_symbols: set[str] = set()
        self._client_symbols: dict[str, set[str]] = {}
        self._client_instrument_keys: dict[str, set[str]] = {}
        self._quotes: dict[str, dict[str, Any]] = {}
        self._instrument_quotes: dict[str, dict[str, Any]] = {}
        self._candle_builder = LiveCandleBuilder()
        self._lock = asyncio.Lock()
        self._stopping = False
        self._connected = False
        self._last_error: str | None = None

    async def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stopping = False
        self._task = asyncio.create_task(self._run(), name="upstox-market-data-v3")

    async def stop(self) -> None:
        self._stopping = True
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def set_symbols(self, symbols: set[str]) -> None:
        normalized = {symbol.strip().upper() for symbol in symbols}
        async with self._lock:
            self._strategy_symbols = normalized
            client_symbols = set().union(*self._client_symbols.values()) if self._client_symbols else set()
            self._symbols = normalized | client_symbols

    async def set_client_symbols(self, client_id: str, symbols: set[str]) -> None:
        normalized = {symbol.strip().upper() for symbol in symbols}
        unknown = normalized - set(INSTRUMENT_KEYS)
        if unknown:
            raise ValueError(f"Unknown market symbols: {', '.join(sorted(unknown))}")
        async with self._lock:
            if normalized:
                self._client_symbols[client_id] = normalized
            else:
                self._client_symbols.pop(client_id, None)
            client_symbols = set().union(*self._client_symbols.values()) if self._client_symbols else set()
            self._symbols = self._strategy_symbols | client_symbols

    async def remove_client(self, client_id: str) -> None:
        async with self._lock:
            self._client_symbols.pop(client_id, None)
            self._client_instrument_keys.pop(client_id, None)
            client_symbols = set().union(*self._client_symbols.values()) if self._client_symbols else set()
            self._symbols = self._strategy_symbols | client_symbols

    async def set_client_instrument_keys(self, client_id: str, instrument_keys: set[str]) -> None:
        normalized = {key.strip() for key in instrument_keys}
        if len(normalized) > 500:
            raise ValueError("A client may subscribe to at most 500 option instruments.")
        if any(
            not key.startswith(("NSE_FO|", "BSE_FO|"))
            or len(key) > 128
            or any(ord(char) < 32 for char in key)
            for key in normalized
        ):
            raise ValueError("Invalid option instrument key.")
        async with self._lock:
            if normalized:
                self._client_instrument_keys[client_id] = normalized
            else:
                self._client_instrument_keys.pop(client_id, None)

    async def get_quote(self, symbol: str) -> dict[str, Any] | None:
        async with self._lock:
            quote = self._quotes.get(symbol.strip().upper())
            return dict(quote) if quote else None

    async def get_instrument_quote(self, instrument_key: str) -> dict[str, Any] | None:
        async with self._lock:
            quote = self._instrument_quotes.get(instrument_key)
            return dict(quote) if quote else None

    def get_quote_by_key(self, instrument_key: str) -> dict[str, Any] | None:
        quote = self._instrument_quotes.get(instrument_key)
        return dict(quote) if quote else None

    async def _cache_quote_update(
        self,
        update: dict[str, Any],
        received_at: datetime | None = None,
    ) -> tuple[dict[str, Any], set[str]]:
        symbols = SYMBOLS_BY_KEY.get(update["instrument_key"], set())
        received_at = received_at or datetime.now(timezone.utc)
        tick = {
            **update,
            "received_at": received_at.isoformat(),
            "source": "Upstox Market Data Feed V3",
        }
        async with self._lock:
            self._instrument_quotes[update["instrument_key"]] = tick
            for symbol in symbols:
                self._quotes[symbol] = tick
        return tick, symbols

    def get_live_candle(
        self, symbol: str, timeframe: str, now: datetime | None = None
    ) -> dict[str, Any] | None:
        return self._candle_builder.get_candle(symbol, timeframe, now)

    def get_status(self) -> dict[str, Any]:
        latest_tick = max(
            (quote["received_at"] for quote in self._quotes.values()),
            default=None,
        )
        return {
            "connected": self._connected,
            "last_error": self._last_error,
            "last_tick_at": latest_tick,
        }

    async def _authorize(self) -> str:
        if not settings.UPSTOX_ACCESS_TOKEN:
            raise RuntimeError("UPSTOX_ACCESS_TOKEN is not configured.")
        try:
            async with httpx.AsyncClient(
                base_url=UPSTOX_BASE_URL,
                timeout=15.0,
                headers={
                    "Authorization": f"Bearer {settings.UPSTOX_ACCESS_TOKEN}",
                    "Accept": "application/json",
                },
            ) as client:
                response = await client.get("/v3/feed/market-data-feed/authorize")
        except httpx.HTTPError as exc:
            raise RuntimeError("Could not authorize the Upstox Market Data Feed V3.") from exc
        try:
            data = response.json()
        except ValueError as exc:
            raise RuntimeError(
                f"Upstox returned a non-JSON feed authorization response (HTTP {response.status_code})."
            ) from exc
        if response.status_code >= 400 or data.get("status") != "success":
            detail = data.get("errors") or data.get("message") or data.get("error")
            raise RuntimeError(
                f"Upstox feed authorization failed (HTTP {response.status_code}): "
                f"{detail or 'unknown error'}"
            )
        uri = (data.get("data") or {}).get("authorized_redirect_uri")
        if not isinstance(uri, str) or not uri.startswith("wss://"):
            raise RuntimeError("Upstox did not return a secure WebSocket feed URL.")
        return uri

    async def _run(self) -> None:
        retry_delay = 1
        while not self._stopping:
            try:
                async with self._lock:
                    has_symbols = bool(self._symbols)
                    requested_keys = {
                        INSTRUMENT_KEYS[symbol]
                        for symbol in self._symbols
                        if symbol in INSTRUMENT_KEYS
                    }
                    if self._client_instrument_keys:
                        requested_keys.update(
                            set().union(*self._client_instrument_keys.values())
                        )
                    has_symbols = has_symbols or bool(requested_keys)
                if not has_symbols:
                    await asyncio.sleep(2)
                    continue
                if not settings.UPSTOX_ACCESS_TOKEN:
                    self._connected = False
                    self._last_error = "UPSTOX_ACCESS_TOKEN is not configured."
                    await asyncio.sleep(30)
                    continue
                uri = await self._authorize()
                async with websockets.connect(
                    uri,
                    open_timeout=15,
                    ping_interval=20,
                    ping_timeout=20,
                    max_size=4 * 1024 * 1024,
                ) as socket:
                    self._connected = True
                    self._last_error = None
                    retry_delay = 1
                    subscribed_keys: set[str] = set()
                    while not self._stopping:
                        async with self._lock:
                            requested_keys = {
                                INSTRUMENT_KEYS[symbol]
                                for symbol in self._symbols
                                if symbol in INSTRUMENT_KEYS
                            }
                            if self._client_instrument_keys:
                                requested_keys.update(
                                    set().union(*self._client_instrument_keys.values())
                                )
                        if requested_keys != subscribed_keys:
                            added_keys = sorted(requested_keys - subscribed_keys)
                            removed_keys = sorted(subscribed_keys - requested_keys)
                            if added_keys:
                                await socket.send(json.dumps({
                                    "guid": "stocklab-market-data-v3",
                                    "method": "sub",
                                    "data": {
                                        "mode": "full",
                                        "instrumentKeys": added_keys,
                                    },
                                }).encode("utf-8"))
                            if removed_keys:
                                await socket.send(json.dumps({
                                    "guid": "stocklab-market-data-v3",
                                    "method": "unsub",
                                    "data": {
                                        "instrumentKeys": removed_keys,
                                    },
                                }).encode("utf-8"))
                            subscribed_keys = requested_keys
                        try:
                            message = await asyncio.wait_for(socket.recv(), timeout=1.0)
                        except asyncio.TimeoutError:
                            continue
                        if not isinstance(message, bytes):
                            raise RuntimeError("Upstox Market Data Feed V3 sent an unexpected text frame.")
                        for update in decode_feed_payload(message):
                            tick, symbols = await self._cache_quote_update(update)
                            received_at = datetime.fromisoformat(tick["received_at"])
                            exchange_timestamp = update.get("exchange_timestamp")
                            event_time = (
                                datetime.fromtimestamp(exchange_timestamp / 1000, timezone.utc)
                                if isinstance(exchange_timestamp, (int, float))
                                and exchange_timestamp > 0
                                else received_at
                            )
                            processing_started = time.perf_counter()
                            for symbol in symbols:
                                candle_updates = self._candle_builder.update(
                                    symbol,
                                    float(tick["ltp"]),
                                    event_time,
                                    float(tick.get("last_trade_quantity") or 0),
                                    int(exchange_timestamp) if exchange_timestamp else None,
                                )
                                await event_bus.publish(
                                    EventType.TICK,
                                    {
                                        "symbol": symbol,
                                        "tick": tick,
                                        "candles": candle_updates,
                                    },
                                )
                                for timeframe, candle_update in candle_updates.items():
                                    completed_candle = candle_update.get("completed_candle")
                                    if completed_candle is not None:
                                        await event_bus.publish(
                                            EventType.CANDLE,
                                            {
                                                "symbol": symbol,
                                                "timeframe": timeframe,
                                                "candle": completed_candle,
                                                "received_at": tick["received_at"],
                                            },
                                        )
                                await ws_manager.broadcast(
                                    f"market:{symbol}",
                                    {
                                        "type": "market_tick",
                                        "symbol": symbol,
                                        "price": tick["ltp"],
                                        "candles": candle_updates,
                                        "change": (
                                            tick["ltp"] - tick["previous_close"]
                                            if tick.get("previous_close") is not None
                                            else None
                                        ),
                                        "change_pct": (
                                            (tick["ltp"] - tick["previous_close"])
                                            / tick["previous_close"] * 100
                                            if tick.get("previous_close")
                                            else None
                                        ),
                                        "quote_timestamp": tick["received_at"],
                                        "exchange_timestamp": tick.get("exchange_timestamp"),
                                        "source": tick["source"],
                                    },
                                )
                            if not symbols:
                                await event_bus.publish(
                                    EventType.TICK,
                                    {
                                        "instrument_key": update["instrument_key"],
                                        "tick": tick,
                                    },
                                )
                            await ws_manager.broadcast(
                                f"instrument:{update['instrument_key']}",
                                {
                                    "type": "market_tick",
                                    "instrument_key": update["instrument_key"],
                                    "price": tick["ltp"],
                                    "quote_timestamp": tick["received_at"],
                                    "source": tick["source"],
                                },
                            )
                            performance_metrics.record_latency(
                                "market.tick_processing",
                                (time.perf_counter() - processing_started) * 1000,
                            )
                            performance_metrics.increment("market.ticks.processed")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._connected = False
                self._last_error = str(exc)
                logger.warning("Upstox Market Data Feed V3 disconnected: %s", exc)
                await asyncio.sleep(retry_delay)
                retry_delay = min(retry_delay * 2, 30)
            finally:
                self._connected = False


upstox_market_feed = UpstoxMarketDataFeed()
