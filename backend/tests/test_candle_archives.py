from __future__ import annotations

import asyncio
from datetime import date
from unittest.mock import AsyncMock

import pandas as pd
import pytest

from backend.app.core.config import settings
from backend.app.market_data.candle_archives import (
    CandleArchiveError,
    CandleArchiveFrameCache,
    load_candle_archive,
    save_candle_archive,
)
from backend.app.market_data.upstox_derivatives import (
    HistoricalMarketDataError,
    UpstoxDerivativesData,
)


def _candles() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "open": [100.0, 101.0],
            "high": [102.0, 103.0],
            "low": [99.0, 100.0],
            "close": [101.0, 102.0],
            "volume": [10, 12],
        },
        index=pd.date_range(
            "2026-10-21 09:20",
            periods=2,
            freq="5min",
            tz="Asia/Kolkata",
            name="timestamp",
        ),
    )


class NoNetworkClient:
    async def get(self, *_args, **_kwargs):
        raise AssertionError("archived candle replay must not contact Upstox")


def _metadata_snapshot() -> dict:
    return {
        "snapshot_schema_version": UpstoxDerivativesData.snapshot_schema_version,
        "resolver_version": UpstoxDerivativesData.resolver_version,
        "strategy_schema_version": 1,
        "provider": "upstox",
        "symbol": "NIFTY 50",
        "underlying_key": "NSE_INDEX|Nifty 50",
        "expiries": ["2026-10-27"],
        "contracts": {},
        "instrument_master": [],
    }


def test_candle_archive_round_trip_and_identity_validation(tmp_path):
    source = _candles()
    archive_hash = save_candle_archive(
        source,
        instrument_key="NSE_INDEX|Nifty 50",
        timeframe="5m",
        from_date="2026-10-21",
        to_date="2026-10-21",
        provider="upstox",
        directory=tmp_path,
    )

    replay, manifest = load_candle_archive(
        archive_hash,
        expected_instrument_key="NSE_INDEX|Nifty 50",
        expected_timeframe="5m",
        expected_from_date="2026-10-21",
        expected_to_date="2026-10-21",
        directory=tmp_path,
    )

    pd.testing.assert_frame_equal(replay, source, check_freq=False)
    assert manifest["provider"] == "upstox"
    assert manifest["row_count"] == 2


def test_archive_cache_shares_verified_frames_across_providers(tmp_path):
    instrument_key = "NSE_FO|87654321|27-10-2026"
    candles = _candles()
    candles["oi"] = [5, 6]
    archive_hash = save_candle_archive(
        candles,
        instrument_key=instrument_key,
        timeframe="5m",
        from_date="2026-10-21",
        to_date="2026-10-27",
        provider="upstox",
        directory=tmp_path,
    )
    reference = {
        "archive_hash": archive_hash,
        "instrument_key": instrument_key,
        "timeframe": "5m",
        "from_date": "2026-10-21",
        "to_date": "2026-10-27",
        "columns": ["timestamp", *candles.columns.tolist()],
    }
    cache = CandleArchiveFrameCache(
        max_memory_bytes=1024 * 1024,
        directory=tmp_path,
    )

    def make_provider():
        return UpstoxDerivativesData(
            "",
            "NIFTY 50",
            "2026-10-21",
            "2026-10-27",
            "5m",
            client=NoNetworkClient(),
            metadata_snapshot=_metadata_snapshot(),
            candle_archives=[reference],
            archive_cache=cache,
        )

    async def load_twice(provider):
        first = await provider._load_raw_candles(
            instrument_key,
            date(2026, 10, 21),
            date(2026, 10, 27),
            require_open_interest=True,
        )
        second = await provider._load_raw_candles(
            instrument_key,
            date(2026, 10, 21),
            date(2026, 10, 27),
            require_open_interest=True,
        )
        pd.testing.assert_frame_equal(first, second)

    first_provider = make_provider()
    asyncio.run(load_twice(first_provider))
    asyncio.run(first_provider.close())
    second_provider = make_provider()
    asyncio.run(load_twice(second_provider))
    asyncio.run(second_provider.close())

    assert cache.stats["loads"] == 1
    assert cache.stats["verifications"] == 1
    assert cache.stats["hits"] == 1
    assert cache.stats["memory_bytes"] <= cache.stats["max_memory_bytes"]


def test_provider_raw_candles_can_be_exported_as_archive_records():
    instrument_key = "NSE_FO|8765432199"
    provider = UpstoxDerivativesData(
        "test-token",
        "NIFTY 50",
        "2026-10-21",
        "2026-10-21",
        "5m",
        client=NoNetworkClient(),
    )
    provider._get_candles = AsyncMock(return_value=[[
        "2026-10-21T03:50:00+00:00",
        100.0,
        102.0,
        99.0,
        101.0,
        10,
        5,
    ]])

    frame = asyncio.run(provider._load_raw_candles(
        instrument_key,
        date(2026, 10, 21),
        date(2026, 10, 21),
        require_open_interest=True,
    ))
    records = provider.candle_archive_records()

    assert len(records) == 1
    assert records[0]["instrument_key"] == instrument_key
    assert records[0]["from_date"] == date(2026, 10, 21)
    assert records[0]["to_date"] == date(2026, 10, 21)
    assert records[0]["includes_open_interest"] is True
    pd.testing.assert_frame_equal(records[0]["frame"], frame)


def test_archive_cache_lru_is_bounded_and_reports_evictions(tmp_path):
    hashes = []
    for token in ("87654321", "87654322", "87654323"):
        hashes.append(
            save_candle_archive(
                _candles(),
                instrument_key=f"NSE_FO|{token}|27-10-2026",
                timeframe="5m",
                from_date="2026-10-21",
                to_date="2026-10-27",
                provider="upstox",
                directory=tmp_path,
            )
        )
    cache = CandleArchiveFrameCache(
        max_memory_bytes=1024 * 1024,
        directory=tmp_path,
    )
    cache.load(hashes[0])
    one_frame_bytes = cache.stats["memory_bytes"]
    cache.set_max_memory_bytes(one_frame_bytes)
    cache.load(hashes[1])
    cache.load(hashes[0])
    cache.load(hashes[2])
    cache.load(hashes[1])

    assert cache.stats["loads"] == 5
    assert cache.stats["verifications"] == 5
    assert cache.stats["hits"] == 0
    assert cache.stats["evictions"] == 4
    assert cache.stats["memory_bytes"] <= one_frame_bytes


def test_archived_price_point_cache_reuses_values_and_stays_within_budget(
    monkeypatch,
):
    monkeypatch.setattr(settings, "OPTIMIZATION_PRICE_LOOKUP_CACHE_MB", 1)
    instrument_key = "NSE_FO|87654321|27-10-2026"
    timestamps = pd.date_range(
        "2026-10-21 09:20",
        periods=5000,
        freq="min",
        tz="Asia/Kolkata",
    )
    provider = UpstoxDerivativesData(
        "",
        "NIFTY 50",
        "2026-10-21",
        "2026-10-31",
        "5m",
        client=NoNetworkClient(),
        metadata_snapshot=_metadata_snapshot(),
        candle_archives=[],
    )
    provider._prices[instrument_key] = pd.Series(
        range(1, len(timestamps) + 1),
        index=timestamps,
        dtype=float,
    )

    async def look_up_all_prices():
        return [
            await provider.price_at(instrument_key, timestamp)
            for timestamp in timestamps
        ]

    try:
        prices = asyncio.run(look_up_all_prices())
        assert prices[0] == 1
        assert prices[-1] == len(timestamps)
        assert len(provider._price_at_cache) < len(timestamps)
        assert provider.price_lookup_cache_stats["memory_bytes"] <= 1024 * 1024
        assert asyncio.run(
            provider.price_at(instrument_key, timestamps[-1])
        ) == len(timestamps)
        assert provider.price_lookup_cache_stats["hits"] == 1
    finally:
        asyncio.run(provider.close())


def test_derivative_candle_replay_uses_archive_without_provider_access(
    tmp_path,
    monkeypatch,
):
    from backend.app.core.config import settings

    monkeypatch.setattr(settings, "PARQUET_DATA_DIR", str(tmp_path))
    instrument_key = "NSE_FO|51354|27-10-2026"
    provider_candles = _candles()
    provider_candles["oi"] = [5, 6]
    archive_hash = save_candle_archive(
        provider_candles,
        instrument_key=instrument_key,
        timeframe="5m",
        from_date="2026-10-21",
        to_date="2026-10-27",
        provider="upstox",
    )
    provider = UpstoxDerivativesData(
        "",
        "NIFTY 50",
        "2026-10-21",
        "2026-10-27",
        "5m",
        client=NoNetworkClient(),
        metadata_snapshot=_metadata_snapshot(),
        candle_archives=[{
            "archive_hash": archive_hash,
            "instrument_key": instrument_key,
            "timeframe": "5m",
            "from_date": "2026-10-21",
            "to_date": "2026-10-27",
            "columns": ["timestamp", *provider_candles.columns.tolist()],
        }],
    )

    try:
        prices = asyncio.run(
            provider._load_prices(instrument_key, date(2026, 10, 27), date(2026, 10, 21))
        )
    finally:
        asyncio.run(provider.close())

    assert prices.tolist() == [101.0, 102.0]


def test_derivative_replay_merges_partial_archives_and_fails_on_missing_timestamp(
    tmp_path,
    monkeypatch,
):
    from backend.app.core.config import settings

    monkeypatch.setattr(settings, "PARQUET_DATA_DIR", str(tmp_path))
    instrument_key = "NSE_FO|87654321|27-10-2026"
    first_chunk = _candles().iloc[:1].copy()
    first_chunk["oi"] = [5]
    second_chunk = first_chunk.copy()
    second_chunk.index = pd.DatetimeIndex(
        ["2026-10-23 09:20:00+05:30"],
        name="timestamp",
    )
    second_chunk["open"] = [104.0]
    second_chunk["high"] = [106.0]
    second_chunk["low"] = [103.0]
    second_chunk["close"] = [105.0]
    hashes = [
        save_candle_archive(
            first_chunk,
            instrument_key=instrument_key,
            timeframe="5m",
            from_date="2026-10-21",
            to_date="2026-10-22",
            provider="upstox",
        ),
        save_candle_archive(
            second_chunk,
            instrument_key=instrument_key,
            timeframe="5m",
            from_date="2026-10-23",
            to_date="2026-10-24",
            provider="upstox",
        ),
    ]
    references = [
        {
            "archive_hash": archive_hash,
            "instrument_key": instrument_key,
            "timeframe": "5m",
            "from_date": from_date,
            "to_date": to_date,
            "columns": ["timestamp", "open", "high", "low", "close", "volume", "oi"],
        }
        for archive_hash, from_date, to_date in zip(
            hashes,
            ("2026-10-21", "2026-10-23"),
            ("2026-10-22", "2026-10-24"),
        )
    ]
    provider = UpstoxDerivativesData(
        "",
        "NIFTY 50",
        "2026-10-21",
        "2026-10-24",
        "5m",
        client=NoNetworkClient(),
        metadata_snapshot=_metadata_snapshot(),
        candle_archives=references,
    )
    provider._contract_expiries[instrument_key] = date(2026, 10, 27)

    try:
        prices = asyncio.run(
            provider._load_prices(
                instrument_key,
                date(2026, 10, 27),
                date(2026, 10, 21),
            )
        )
        provider._prices[instrument_key] = prices
        assert prices.loc[pd.Timestamp("2026-10-23 09:25", tz="Asia/Kolkata")] == 105
        with pytest.raises(HistoricalMarketDataError, match="No Upstox candle exists"):
            asyncio.run(provider.price_at(
                instrument_key,
                pd.Timestamp("2026-10-22 09:25", tz="Asia/Kolkata"),
            ))
    finally:
        asyncio.run(provider.close())


def test_overlapping_archives_with_conflicting_candles_fail(tmp_path, monkeypatch):
    from backend.app.core.config import settings

    monkeypatch.setattr(settings, "PARQUET_DATA_DIR", str(tmp_path))
    instrument_key = "NSE_FO|87654321|27-10-2026"
    first_chunk = _candles().iloc[:1].copy()
    first_chunk["oi"] = [5]
    conflicting_chunk = first_chunk.copy()
    conflicting_chunk["high"] = [112.0]
    conflicting_chunk["close"] = [111.0]
    hashes = [
        save_candle_archive(
            frame,
            instrument_key=instrument_key,
            timeframe="5m",
            from_date="2026-10-21",
            to_date=archive_end,
            provider="upstox",
        )
        for frame, archive_end in (
            (first_chunk, "2026-10-22"),
            (conflicting_chunk, "2026-10-23"),
        )
    ]
    references = [
        {
            "archive_hash": archive_hash,
            "instrument_key": instrument_key,
            "timeframe": "5m",
            "from_date": "2026-10-21",
            "to_date": archive_end,
            "columns": ["timestamp", "open", "high", "low", "close", "volume", "oi"],
        }
        for archive_hash, archive_end in zip(hashes, ("2026-10-22", "2026-10-23"))
    ]
    provider = UpstoxDerivativesData(
        "",
        "NIFTY 50",
        "2026-10-21",
        "2026-10-23",
        "5m",
        client=NoNetworkClient(),
        metadata_snapshot=_metadata_snapshot(),
        candle_archives=references,
    )
    try:
        with pytest.raises(HistoricalMarketDataError, match="archives disagree"):
            asyncio.run(provider._load_raw_candles(
                instrument_key,
                date(2026, 10, 21),
                date(2026, 10, 23),
                require_open_interest=True,
            ))
    finally:
        asyncio.run(provider.close())


def test_archived_option_ohlc_lookup_uses_real_minute_rows_for_strategy_bar(
    tmp_path,
    monkeypatch,
):
    from backend.app.core.config import settings

    monkeypatch.setattr(settings, "PARQUET_DATA_DIR", str(tmp_path))
    instrument_key = "NSE_FO|87654321|27-10-2026"
    raw = pd.DataFrame(
        {
            "open": [100.0, 101.0, 102.0, 103.0, 104.0],
            "high": [102.0, 103.0, 104.0, 105.0, 106.0],
            "low": [98.0, 99.0, 100.0, 101.0, 102.0],
            "close": [101.0, 102.0, 103.0, 104.0, 105.0],
            "volume": [10, 11, 12, 13, 14],
            "oi": [5, 6, 7, 8, 9],
        },
        index=pd.date_range(
            "2026-10-21 09:15",
            periods=5,
            freq="1min",
            tz="Asia/Kolkata",
            name="timestamp",
        ),
    )
    archive_hash = save_candle_archive(
        raw,
        instrument_key=instrument_key,
        timeframe="5m",
        from_date="2026-10-21",
        to_date="2026-10-27",
        provider="upstox",
    )
    provider = UpstoxDerivativesData(
        "",
        "NIFTY 50",
        "2026-10-21",
        "2026-10-27",
        "5m",
        client=NoNetworkClient(),
        metadata_snapshot=_metadata_snapshot(),
        candle_archives=[{
            "archive_hash": archive_hash,
            "instrument_key": instrument_key,
            "timeframe": "5m",
            "from_date": "2026-10-21",
            "to_date": "2026-10-27",
            "columns": ["timestamp", *raw.columns.tolist()],
        }],
    )
    provider._contract_expiries[instrument_key] = date(2026, 10, 27)
    provider._first_needed_dates[instrument_key] = date(2026, 10, 21)

    try:
        ohlc = asyncio.run(provider.ohlc_at(
            instrument_key,
            pd.Timestamp("2026-10-21 09:20", tz="Asia/Kolkata"),
        ))
    finally:
        asyncio.run(provider.close())

    assert ohlc == {"open": 100.0, "high": 106.0, "low": 98.0, "close": 105.0}


def test_five_minute_backtest_requests_supported_minute_data_from_first_entry():
    provider = UpstoxDerivativesData(
        "test-token",
        "NIFTY 50",
        "2026-10-15",
        "2026-10-27",
        "5m",
        client=NoNetworkClient(),
    )
    contract_key = "NSE_FO|87654321|27-10-2026"
    candles = [
        ["2026-10-21T03:45:00Z", 100, 101, 99, 100, 10, 5],
        ["2026-10-21T03:50:00Z", 100, 102, 99, 101, 12, 6],
    ]
    get_candles = AsyncMock(return_value=candles)
    provider._get_candles = get_candles

    try:
        prices = asyncio.run(
            provider._load_prices(
                contract_key,
                date(2026, 10, 27),
                date(2026, 10, 21),
            )
        )
    finally:
        asyncio.run(provider.close())

    assert get_candles.await_args.args[1] == "1minute"
    assert get_candles.await_args.args[2] == date(2026, 10, 21)
    assert get_candles.await_args.args[3] == date(2026, 10, 27)
    assert prices.tolist() == [100.0, 101.0]


def test_candle_archive_rejects_modified_parquet_content(tmp_path):
    archive_hash = save_candle_archive(
        _candles(),
        instrument_key="NSE_INDEX|Nifty 50",
        timeframe="5m",
        from_date="2026-10-21",
        to_date="2026-10-21",
        provider="upstox",
        directory=tmp_path,
    )
    parquet_path = tmp_path / f"{archive_hash}.parquet"
    modified = pd.read_parquet(parquet_path)
    modified.loc[0, "close"] = 999.0
    modified.to_parquet(parquet_path, index=False)

    with pytest.raises(CandleArchiveError, match="fingerprint mismatch"):
        load_candle_archive(archive_hash, directory=tmp_path)


def test_candle_archive_fails_clearly_when_missing(tmp_path):
    with pytest.raises(CandleArchiveError, match="is missing"):
        load_candle_archive("0" * 64, directory=tmp_path)
