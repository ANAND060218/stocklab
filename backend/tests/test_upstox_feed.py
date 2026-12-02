import asyncio
import struct

import pytest

from backend.app.market_data.upstox_feed import (
    INSTRUMENT_KEYS,
    UpstoxMarketDataFeed,
    decode_feed_payload,
)


def _varint(value: int) -> bytes:
    encoded = bytearray()
    while value > 0x7F:
        encoded.append((value & 0x7F) | 0x80)
        value >>= 7
    encoded.append(value)
    return bytes(encoded)


def _bytes_field(number: int, value: bytes) -> bytes:
    return _varint((number << 3) | 2) + _varint(len(value)) + value


def _double_field(number: int, value: float) -> bytes:
    return _varint((number << 3) | 1) + struct.pack("<d", value)


def _varint_field(number: int, value: int) -> bytes:
    return _varint(number << 3) + _varint(value)


def test_market_feed_decodes_quote_and_symbol_from_v3_payload():
    instrument_key = INSTRUMENT_KEYS["NIFTY 50"]
    ltpc = (
        _double_field(1, 23700.5)
        + _varint_field(2, 1_731_411_000_000)
        + _varint_field(3, 10)
        + _double_field(4, 23600.0)
    )
    feed_data = _bytes_field(1, ltpc)
    map_entry = _bytes_field(1, instrument_key.encode()) + _bytes_field(2, feed_data)
    payload = _bytes_field(2, map_entry)

    assert decode_feed_payload(payload) == [{
        "instrument_key": instrument_key,
        "symbol": "NIFTY",
        "ltp": 23700.5,
        "exchange_timestamp": 1_731_411_000_000,
        "last_trade_quantity": 10.0,
        "previous_close": 23600.0,
    }]


def test_market_feed_uses_current_index_ohlc_close_when_ltpc_is_missing():
    instrument_key = INSTRUMENT_KEYS["NIFTY 50"]
    current_bar = (
        _bytes_field(1, b"I1")
        + _double_field(2, 23700.0)
        + _double_field(3, 23725.0)
        + _double_field(4, 23695.0)
        + _double_field(5, 23712.5)
        + _varint_field(7, 1_731_411_000_000)
    )
    market_ohlc = _bytes_field(1, current_bar)
    index_full_feed = _bytes_field(2, market_ohlc)
    full_feed = _bytes_field(2, index_full_feed)
    feed_data = _bytes_field(2, full_feed)
    map_entry = _bytes_field(1, instrument_key.encode()) + _bytes_field(2, feed_data)
    payload = _bytes_field(2, map_entry)

    assert decode_feed_payload(payload) == [{
        "instrument_key": instrument_key,
        "symbol": "NIFTY",
        "ltp": 23712.5,
        "exchange_timestamp": 1_731_411_000_000,
        "last_trade_quantity": 0.0,
        "previous_close": None,
    }]


def test_market_feed_unions_strategy_and_client_subscriptions():
    async def verify():
        feed = UpstoxMarketDataFeed()
        await feed.set_symbols({"RELIANCE"})
        await feed.set_client_symbols("chart-client", {"NIFTY 50", "BANK NIFTY"})
        assert feed._symbols == {"RELIANCE", "NIFTY 50", "BANK NIFTY"}

        await feed.remove_client("chart-client")
        assert feed._symbols == {"RELIANCE"}

    asyncio.run(verify())


def test_market_feed_rejects_unknown_client_symbols():
    async def verify():
        feed = UpstoxMarketDataFeed()
        with pytest.raises(ValueError, match="Unknown market symbols"):
            await feed.set_client_symbols("chart-client", {"NOT_A_SYMBOL"})

    asyncio.run(verify())


def test_market_feed_caches_option_quotes_for_strategy_subscriptions():
    async def verify():
        feed = UpstoxMarketDataFeed()
        instrument_key = "NSE_FO|NIFTY26NOV25450CE"
        await feed.set_client_instrument_keys("strategy-paper:12", {instrument_key})

        tick, symbols = await feed._cache_quote_update({
            "instrument_key": instrument_key,
            "symbol": None,
            "ltp": 96.28,
            "exchange_timestamp": 1_794_899_000_000,
        })

        assert symbols == set()
        assert tick["ltp"] == 96.28
        assert (await feed.get_instrument_quote(instrument_key))["ltp"] == 96.28
        assert feed._client_instrument_keys["strategy-paper:12"] == {instrument_key}

    asyncio.run(verify())
