from __future__ import annotations

import asyncio
from datetime import date

import httpx
import pandas as pd
import pytest

from backend.app.market_data.archive_builder import ResumableArchiveBuilder
from backend.app.market_data.candle_archives import load_candle_archive
from backend.app.market_data.upstox_derivatives import (
    HistoricalMarketDataError,
    UpstoxDerivativesData,
)


def _strategy() -> dict:
    return {
        "schema_version": 2,
        "instrument": "NIFTY 50",
        "timeframe": "5m",
        "capital": 100_000,
        "strategy_type": "intraday",
        "trading_window": {
            "start_time": "09:15",
            "end_time": "15:14",
        },
        "risk_management": {
            "max_transactions_per_day": 1,
        },
        "cases": [{
            "case_id": 1,
            "entry_when": [{
                "lhs": "Current Candle Close",
                "op": ">=",
                "rhs_value": 1,
            }],
            "exit_when": [],
            "legs": [{
                "segment": "Equity",
                "action": "Buy",
                "lots": 1,
            }],
        }],
    }


class CandleResponseClient:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0

    async def get(self, *_args, **_kwargs):
        self.calls += 1
        if self.fail:
            raise AssertionError("A resumed chunk should not make a provider request.")
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "candles": [[
                        "2026-10-21T03:45:00Z",
                        100,
                        102,
                        99,
                        101,
                        10,
                        5,
                    ]],
                },
            },
        )


def _provider(client) -> UpstoxDerivativesData:
    return UpstoxDerivativesData(
        "test-token",
        "NIFTY 50",
        "2026-10-21",
        "2026-10-21",
        "5m",
        client=client,
    )


def test_archive_builder_resumes_verified_chunks_without_refetching(tmp_path):
    async def run():
        first_client = CandleResponseClient()
        first_provider = _provider(first_client)
        first_builder = ResumableArchiveBuilder(
            strategy=_strategy(),
            start_date="2026-10-21",
            end_date="2026-10-21",
            timeframe="5m",
            provider=first_provider,
            data_directory=tmp_path,
        )
        key = "NSE_INDEX%7CNifty%2050"
        first = await first_provider._get_candles(
            key, "1minute", date(2026, 10, 21), date(2026, 10, 21),
        )
        assert first_client.calls == 1
        await first_provider.close()

        resumed_client = CandleResponseClient(fail=True)
        resumed_provider = _provider(resumed_client)
        ResumableArchiveBuilder(
            strategy=_strategy(),
            start_date="2026-10-21",
            end_date="2026-10-21",
            timeframe="5m",
            provider=resumed_provider,
            data_directory=tmp_path,
        )
        resumed = await resumed_provider._get_candles(
            key, "1minute", date(2026, 10, 21), date(2026, 10, 21),
        )
        await resumed_provider.close()
        assert resumed_client.calls == 0
        assert pd.Timestamp(resumed[0][0]) == pd.Timestamp(first[0][0])
        assert resumed[0][1:] == first[0][1:]

    asyncio.run(run())


def test_failed_archive_chunk_is_reported_without_creating_prices(tmp_path):
    async def run():
        provider = _provider(CandleResponseClient())
        builder = ResumableArchiveBuilder(
            strategy=_strategy(),
            start_date="2026-10-21",
            end_date="2026-10-21",
            timeframe="5m",
            provider=provider,
            data_directory=tmp_path,
        )

        async def fail_request(*_args, **_kwargs):
            raise HistoricalMarketDataError("HTTP 429 after configured retries")

        provider._get = fail_request
        candles = await provider._get_candles(
            "NSE_INDEX%7CNifty%2050",
            "1minute",
            date(2026, 10, 21),
            date(2026, 10, 21),
        )
        assert candles == []
        assert not list((tmp_path / "candle_archives").glob("*.parquet"))
        records = list(builder._checkpoint["chunks"].values())
        assert len(records) == 1
        assert records[0]["status"] == "failed"
        assert records[0]["row_count"] == 0
        await provider.close()

    asyncio.run(run())


def test_archive_chunk_is_content_verified_on_resume(tmp_path):
    async def run():
        client = CandleResponseClient()
        provider = _provider(client)
        ResumableArchiveBuilder(
            strategy=_strategy(),
            start_date="2026-10-21",
            end_date="2026-10-21",
            timeframe="5m",
            provider=provider,
            data_directory=tmp_path,
        )
        candles = await provider._get_candles(
            "NSE_INDEX%7CNifty%2050",
            "1minute",
            date(2026, 10, 21),
            date(2026, 10, 21),
        )
        await provider.close()
        assert len(candles) == 1
        archive_path = next((tmp_path / "candle_archives").glob("*.json"))
        archive_hash = archive_path.stem
        frame, manifest = load_candle_archive(
            archive_hash,
            expected_instrument_key="NSE_INDEX|Nifty 50",
            expected_timeframe="5m",
            directory=tmp_path / "candle_archives",
        )
        assert manifest["row_count"] == 1
        assert frame.iloc[0]["close"] == 101

    asyncio.run(run())


def test_archive_job_completes_and_resumes_from_archived_underlying_chunk(tmp_path):
    class ResumableProvider:
        underlying_key = "NSE_INDEX|Nifty 50"
        timeframe = "5m"
        rule = "5min"

        def __init__(self) -> None:
            self._request_retry_attempts = 0
            self._request_retry_backoff_seconds = 0.0
            self._request_retry_max_seconds = 0.0
            self._candle_chunk_loader = None
            self._candle_chunk_saver = None
            self._contract_expiries = {}
            self.calls = 0

        async def _get_candles(self, key, interval, start, end):
            cached = await self._candle_chunk_loader(key, interval, start, end)
            if cached is not None:
                return cached
            self.calls += 1
            candles = [[
                "2026-10-21T03:45:00Z",
                100,
                102,
                99,
                101,
                10,
            ]]
            await self._candle_chunk_saver(
                key, interval, start, end, candles, None
            )
            return candles

        def candle_archive_records(self):
            return []

        def metadata_snapshot_payload(self):
            return {
                "snapshot_schema_version": 1,
                "resolver_version": "test",
                "symbol": "NIFTY 50",
            }

    async def run():
        first_provider = ResumableProvider()
        first_builder = ResumableArchiveBuilder(
            strategy=_strategy(),
            start_date="2026-10-21",
            end_date="2026-10-21",
            timeframe="5m",
            provider=first_provider,
            data_directory=tmp_path,
        )
        first_report = await first_builder.run()
        assert first_report["status"] == "complete"
        assert first_report["underlying"]["row_count"] == 1
        assert first_report["underlying"]["first_timestamp"].endswith("09:20:00+05:30")
        assert first_report["coverage"]["observed_session_count"] == 1
        assert first_report["coverage"]["observed_sessions"] == ["2026-10-21"]
        assert first_report["coverage"]["underlying_status"] == "available"
        assert first_provider.calls == 1

        resumed_provider = ResumableProvider()
        resumed_report = await ResumableArchiveBuilder(
            strategy=_strategy(),
            start_date="2026-10-21",
            end_date="2026-10-21",
            timeframe="5m",
            provider=resumed_provider,
            data_directory=tmp_path,
        ).run()
        assert resumed_report["status"] == "complete"
        assert resumed_provider.calls == 0
        assert resumed_report["underlying"]["archive_hash"] == (
            first_report["underlying"]["archive_hash"]
        )

    asyncio.run(run())


def test_archive_strike_window_fetches_nearest_contracts_for_each_session(tmp_path):
    class StrikeWindowProvider:
        underlying_key = "NSE_INDEX|Nifty 50"
        timeframe = "5m"
        rule = "5min"

        def __init__(self) -> None:
            self._contract_expiries = {}
            self._first_needed_dates = {}
            self.loaded = []

        async def option_contracts_in_strike_window(
            self, timestamp, spot, expiry_selection, strike_count
        ):
            assert timestamp.date().isoformat() == "2026-10-21"
            assert spot == 100
            assert expiry_selection == "Current Week"
            assert strike_count == 2
            return [{
                "instrument_key": "NSE_FO|contract-100",
                "expiry": "2026-10-29",
                "strike": 100.0,
                "instrument_type": "CE",
            }]

        async def _load_prices(self, instrument_key, expiry, first_needed_date):
            self.loaded.append((instrument_key, expiry, first_needed_date))

    strategy = _strategy()
    strategy["cases"][0]["legs"] = [{
        "segment": "Option",
        "action": "Buy",
        "option_type": "CE",
        "strike_selection": "ATM",
        "lots": 1,
        "expiry": "Current Week",
    }]
    provider = StrikeWindowProvider()
    builder = ResumableArchiveBuilder(
        strategy=strategy,
        start_date="2026-10-21",
        end_date="2026-10-21",
        timeframe="5m",
        provider=provider,
        data_directory=tmp_path,
        strike_window=2,
    )
    underlying = pd.DataFrame(
        {"open": [100.0], "high": [102.0], "low": [99.0], "close": [101.0], "volume": [10]},
        index=pd.DatetimeIndex(
            ["2026-10-21T09:20:00+05:30"],
            name="timestamp",
        ),
    )

    asyncio.run(builder._fetch_strike_window(underlying))

    assert builder._strike_window_contract_count == 1
    assert provider.loaded == [(
        "NSE_FO|contract-100",
        date(2026, 10, 29),
        date(2026, 10, 21),
    )]
    assert builder._strike_window_failures == []


def test_provider_strike_window_selects_nearest_levels_and_both_option_types():
    async def run():
        provider = _provider(CandleResponseClient())
        contracts = []
        for strike in (90, 100, 110, 120):
            for option_type in ("CE", "PE"):
                contracts.append({
                    "instrument_key": f"NSE_FO|{strike}-{option_type}",
                    "instrument_type": option_type,
                    "strike_price": strike,
                })

        async def select_expiry(_selection, _trade_date):
            return date(2026, 10, 29), contracts, "fixture"

        provider._select_option_expiry = select_expiry
        selected = await provider.option_contracts_in_strike_window(
            pd.Timestamp("2026-10-21T09:20:00+05:30"),
            108,
            "Current Week",
            2,
        )
        await provider.close()
        return selected

    selected = asyncio.run(run())
    assert [item["instrument_key"] for item in selected] == [
        "NSE_FO|100-CE",
        "NSE_FO|100-PE",
        "NSE_FO|110-CE",
        "NSE_FO|110-PE",
    ]


def test_provider_strike_window_rejects_out_of_range_count():
    async def run():
        provider = _provider(CandleResponseClient())
        try:
            await provider.option_contracts_in_strike_window(
                pd.Timestamp("2026-10-21T09:20:00+05:30"),
                100,
                "Current Week",
                21,
            )
        finally:
            await provider.close()

    with pytest.raises(HistoricalMarketDataError, match="between 1 and 20"):
        asyncio.run(run())


def test_provider_uses_retry_after_for_archive_builder_requests(monkeypatch):
    class RateLimitedClient:
        def __init__(self) -> None:
            self.responses = [
                httpx.Response(
                    429,
                    json={"status": "error", "message": "rate limit"},
                    headers={"Retry-After": "2"},
                ),
                httpx.Response(
                    200,
                    json={"status": "success", "data": {"contracts": []}},
                ),
            ]

        async def get(self, *_args, **_kwargs):
            return self.responses.pop(0)

    delays = []

    async def record_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(
        "backend.app.market_data.upstox_derivatives.asyncio.sleep",
        record_sleep,
    )

    async def run():
        provider = _provider(RateLimitedClient())
        provider._request_retry_attempts = 1
        response = await provider._get("/test")
        await provider.close()
        return response

    assert asyncio.run(run()) == {"contracts": []}
    assert delays == [2.0]
