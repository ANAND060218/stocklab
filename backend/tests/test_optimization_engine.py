import asyncio

import pandas as pd
import pytest

import algoverse_unified_engine as algoverse_engine_module
from algoverse_unified_engine import AlgoverseEngine
from backend.app.indicators.engine import calculate_indicator_series, indicator_column
from backend.app.optimization.caches import (
    IndicatorSeriesCache,
    SignalMaskCache,
    frame_fingerprint,
)
from backend.app.optimization.profiling import profile_standard_backtest
from backend.app.optimization.runner import replay_variants
from backend.app.optimization.variant_space import (
    VariantDimension,
    VariantSpace,
    generate_variants,
)


def _candles():
    index = pd.date_range(
        "2026-10-21 09:15",
        periods=9,
        freq="5min",
        tz="Asia/Kolkata",
        name="timestamp",
    )
    close = pd.Series(range(100, 109), index=index, dtype=float)
    return pd.DataFrame({
        "open": close,
        "high": close + 1,
        "low": close - 1,
        "close": close,
        "volume": 10,
    })


def _strategy():
    return {
        "schema_version": 2,
        "instrument": "RELIANCE",
        "timeframe": "5m",
        "capital": 100_000,
        "slippage": 0,
        "transaction_costs": {"exchange": "NSE"},
        "strategy_type": "intraday",
        "trading_window": {
            "start_time": "09:15",
            "end_time": "15:14",
        },
        "risk_management": {
            "max_transactions_per_day": 1,
            "transaction_sl_pct": None,
            "transaction_tp_pct": None,
        },
        "position_sizing": {"mode": "fixed_lots", "lots": 1, "direction": "BOTH"},
        "cases": [{
            "case_id": 1,
            "entry_when": [{
                "lhs": "Current Candle Close",
                "op": ">=",
                "rhs_value": 101,
            }],
            "exit_when": [{
                "lhs": "Current Candle Close",
                "op": ">=",
                "rhs_value": 103,
            }],
            "legs": [{
                "segment": "Equity",
                "action": "Buy",
                "lots": 1,
            }],
        }],
    }


def test_higher_timeframe_indicator_only_uses_completed_aggregate_bars():
    config = _strategy()
    config["indicator_config"] = [{
        "type": "SMA",
        "period": 1,
        "timeframe": "15m",
    }]
    prepared = AlgoverseEngine(config)._prepare_indicators(_candles())
    series = prepared[indicator_column("SMA 1 [15m]")]

    assert pd.isna(series.loc["2026-10-21 09:25"])
    assert series.loc["2026-10-21 09:30"] == 102
    assert series.loc["2026-10-21 09:45"] == 105


def test_finer_indicator_timeframe_is_rejected_without_finer_source_candles():
    config = _strategy()
    config["indicator_config"] = [{
        "type": "SMA",
        "period": 1,
        "timeframe": "1m",
    }]

    try:
        AlgoverseEngine(config)._prepare_indicators(_candles())
    except ValueError as exc:
        assert "finer than the available strategy candles" in str(exc)
    else:
        raise AssertionError("A finer indicator timeframe must not be inferred.")


def test_indicator_cache_invalidates_on_parameter_or_candle_change():
    frame = _candles()
    cache = IndicatorSeriesCache(max_bytes=1_000_000)

    def calculate(period):
        return cache.get_or_calculate(
            frame,
            "5m",
            {"period": period},
            lambda: calculate_indicator_series(
                frame,
                [{"type": "SMA", "period": period}],
                include_defaults=False,
            ),
        )["SMA " + str(period)]

    period_one = calculate(1)
    assert calculate(1).equals(period_one)
    period_two = calculate(2)
    assert not period_two.equals(period_one)

    changed = frame.copy()
    changed.loc[changed.index[-1], "close"] += 50
    changed_period_one = cache.get_or_calculate(
        changed,
        "5m",
        {"period": 1},
        lambda: calculate_indicator_series(
            changed,
            [{"type": "SMA", "period": 1}],
            include_defaults=False,
        ),
    )["SMA 1"]
    assert changed_period_one.iloc[-1] != period_one.iloc[-1]
    assert cache.hits == 1
    assert cache.misses == 3


def test_signal_cache_hashes_once_per_engine_and_rechecks_mutated_frames(monkeypatch):
    frame = _candles()
    config = _strategy()
    cache = SignalMaskCache(max_bytes=1_000_000)
    original_fingerprint = algoverse_engine_module.frame_fingerprint
    fingerprint_calls = 0

    def count_fingerprint(candidate):
        nonlocal fingerprint_calls
        fingerprint_calls += 1
        return original_fingerprint(candidate)

    monkeypatch.setattr(
        algoverse_engine_module,
        "frame_fingerprint",
        count_fingerprint,
    )
    asyncio.run(
        AlgoverseEngine(config, signal_cache=cache).run(frame)
    )
    assert fingerprint_calls == 1

    direct_cache = SignalMaskCache(max_bytes=1_000_000)
    condition = [{"lhs": "Current Candle Close", "op": ">", "rhs_value": 100}]
    direct_cache.get_or_calculate(
        frame,
        condition,
        lambda: [True] * len(frame),
    )
    changed = frame.copy()
    changed.loc[changed.index[-1], "close"] += 1
    direct_cache.get_or_calculate(
        changed,
        condition,
        lambda: [False] * len(changed),
    )
    assert direct_cache.misses == 2
    assert direct_cache.hits == 0


def test_signal_cache_invalidates_when_volume_backtest_mode_changes():
    frame = _candles()
    condition = [{"lhs": "VWAP", "op": ">", "rhs_value": 100}]
    cache = SignalMaskCache(max_bytes=1_000_000)

    frame.attrs["backtest_ignore_missing_volume_conditions"] = True
    permissive = cache.get_or_calculate(
        frame,
        condition,
        lambda: [True] * len(frame),
    )
    permissive_fingerprint = frame_fingerprint(frame)

    frame.attrs["backtest_ignore_missing_volume_conditions"] = False
    strict = cache.get_or_calculate(
        frame,
        condition,
        lambda: [False] * len(frame),
    )

    assert frame_fingerprint(frame) != permissive_fingerprint
    assert permissive.all()
    assert not strict.any()
    assert cache.misses == 2


def test_shared_indicator_and_signal_caches_match_standard_engine_trades():
    frame = _candles()
    config = _strategy()
    standard = asyncio.run(AlgoverseEngine(config).run(frame))
    indicators = IndicatorSeriesCache(max_bytes=1_000_000)
    signals = SignalMaskCache(max_bytes=1_000_000)

    optimized_first = asyncio.run(
        AlgoverseEngine(
            config,
            indicator_cache=indicators,
            signal_cache=signals,
        ).run(frame)
    )
    optimized_second = asyncio.run(
        AlgoverseEngine(
            config,
            indicator_cache=indicators,
            signal_cache=signals,
        ).run(frame)
    )

    assert optimized_first["trades"] == standard["trades"]
    assert optimized_second["trades"] == standard["trades"]
    assert indicators.hits > 0
    assert signals.hits > 0


def test_standard_backtest_profiler_reports_disjoint_stages():
    class ContractPrices:
        async def resolve_option_contracts(self, legs, timestamp, spot):
            return [{
                "entry_price": 100.0,
                "lot_size": 1,
                "strike": 100,
                "instrument_key": "NSE_FO|100|2026-10-27",
                "trading_symbol": "TEST-100-CE",
                "expiry": "2026-10-27",
            } for _ in legs]

        async def price_at(self, instrument_key, timestamp):
            return 100.0 if timestamp.minute <= 20 else 110.0

    frame = _candles()
    config = _strategy()
    config["cases"][0]["entry_when"] = [{
        "lhs": "Time",
        "op": ">=",
        "rhs_value": "09:20",
    }]
    config["cases"][0]["exit_when"] = [{
        "lhs": "Time",
        "op": ">=",
        "rhs_value": "09:30",
    }]
    config["cases"][0]["legs"][0]["segment"] = "Option"
    config["cases"][0]["legs"][0]["option_type"] = "CE"
    config["cases"][0]["legs"][0]["expiry"] = "NEAREST_EXPIRY"
    config["cases"][0]["legs"][0]["strike_selection"] = "ATM"
    profile = asyncio.run(profile_standard_backtest(
        AlgoverseEngine(config),
        frame,
        derivative_data=ContractPrices(),
        archive_setup_seconds=0.01,
    ))

    required = {
        "archive_loading",
        "indicator_calculation",
        "signal_evaluation",
        "contract_resolution",
        "price_lookup",
        "trade_simulation",
        "charges",
        "metrics",
        "serialization",
    }
    assert set(profile["components"]) == required
    assert profile["trade_count"] == 1
    assert profile["serialized_bytes"] > 0
    assert all(
        component["seconds"] >= 0
        for component in profile["components"].values()
    )
    assert sum(
        component["seconds"]
        for component in profile["components"].values()
    ) == pytest.approx(profile["total_seconds"], abs=1e-6)


def test_weekday_and_direction_filters_gate_entries():
    frame = _candles()
    config = _strategy()
    config["trading_window"]["days_of_week"] = [0]
    no_matching_weekday = asyncio.run(AlgoverseEngine(config).run(frame))
    assert no_matching_weekday["total_trades"] == 0

    config["trading_window"]["days_of_week"] = [2]
    config["position_sizing"] = {"direction": "LONG_ONLY"}
    long_only = asyncio.run(AlgoverseEngine(config).run(frame))
    assert long_only["total_trades"] == 1

    config["position_sizing"] = {"direction": "SHORT_ONLY"}
    short_only = asyncio.run(AlgoverseEngine(config).run(frame))
    assert short_only["total_trades"] == 0


def test_excluding_tuesday_removes_only_tuesday_entries():
    times = pd.DatetimeIndex([
        "2026-10-20 09:15",
        "2026-10-20 09:20",
        "2026-10-20 09:25",
        "2026-10-21 09:15",
        "2026-10-21 09:20",
        "2026-10-21 09:25",
    ], tz="Asia/Kolkata", name="timestamp")
    close = pd.Series([100, 101, 103, 100, 101, 103], index=times, dtype=float)
    frame = pd.DataFrame({
        "open": close,
        "high": close + 1,
        "low": close - 1,
        "close": close,
        "volume": 10,
    })
    config = _strategy()

    config["trading_window"]["days_of_week"] = [0, 2, 3, 4]
    without_tuesday = asyncio.run(AlgoverseEngine(config).run(frame))
    config["trading_window"]["days_of_week"] = [0, 1, 2, 3, 4]
    with_tuesday = asyncio.run(AlgoverseEngine(config).run(frame))

    assert without_tuesday["total_trades"] == 1
    assert [trade["day_of_week"] for trade in without_tuesday["trades"]] == ["Wednesday"]
    assert with_tuesday["total_trades"] == 2
    assert {trade["day_of_week"] for trade in with_tuesday["trades"]} == {
        "Tuesday",
        "Wednesday",
    }


def test_excluding_tuesday_removes_tuesday_option_backtest_entries():
    times = pd.DatetimeIndex([
        "2026-10-20 09:15",
        "2026-10-20 09:20",
        "2026-10-20 09:25",
        "2026-10-21 09:15",
        "2026-10-21 09:20",
        "2026-10-21 09:25",
    ], tz="Asia/Kolkata", name="timestamp")
    close = pd.Series([100, 101, 103, 100, 101, 103], index=times, dtype=float)
    frame = pd.DataFrame({
        "open": close,
        "high": close + 1,
        "low": close - 1,
        "close": close,
        "volume": 10,
    })

    class HistoricalOptionPrices:
        async def resolve_option_contracts(self, legs, timestamp, spot):
            return [{
                "entry_price": 100.0,
                "lot_size": 1,
                "strike": 100.0,
                "instrument_key": f"NSE_FO|{index}|27-10-2026",
                "trading_symbol": f"TEST-{index}",
                "expiry": "2026-10-27",
            } for index, _ in enumerate(legs, start=1)]

        async def price_at(self, instrument_key, timestamp):
            return 100.0

    config = _strategy()
    config["cases"][0]["legs"][0].update({
        "segment": "Option",
        "option_type": "CE",
        "expiry": "NEAREST_EXPIRY",
        "strike_selection": "ATM",
    })
    config["trading_window"]["days_of_week"] = [0, 2, 3, 4]
    without_tuesday = asyncio.run(
        AlgoverseEngine(config).run(frame, HistoricalOptionPrices())
    )
    config["trading_window"]["days_of_week"] = [0, 1, 2, 3, 4]
    with_tuesday = asyncio.run(
        AlgoverseEngine(config).run(frame, HistoricalOptionPrices())
    )

    assert without_tuesday["total_trades"] == 1
    assert [trade["day_of_week"] for trade in without_tuesday["trades"]] == ["Wednesday"]
    assert with_tuesday["total_trades"] == 2
    assert {trade["day_of_week"] for trade in with_tuesday["trades"]} == {
        "Tuesday",
        "Wednesday",
    }


def test_variant_batch_matches_standard_engine_trade_for_trade():
    frame = _candles()
    base = _strategy()
    base["cases"][0]["entry_when"].append({
        "lhs": "Current Candle Close",
        "op": ">",
        "rhs_value": 99,
    })
    base["risk_management"]["transaction_sl_pct"] = None
    space = VariantSpace(
        spec_version=1,
        base_strategy=base,
        dimensions=[
            VariantDimension(
                name="condition_threshold",
                path="/cases/0/entry_when/0/rhs_value",
                values=[101, 103],
            ),
            VariantDimension(
                name="condition_include",
                path="/cases/0/entry_when/1",
                values=[True, False],
            ),
            VariantDimension(
                name="fixed_lots",
                path="/cases/0/legs/0/lots",
                values=[1, 2],
            ),
            VariantDimension(
                name="stop_loss_percent",
                path="/risk_management/transaction_sl_pct",
                values=[None, 5],
            ),
            VariantDimension(
                name="take_profit_percent",
                path="/risk_management/transaction_tp_pct",
                values=[None, 5],
            ),
        ],
    )
    expected_variants = generate_variants(space)
    standard = [
        asyncio.run(
            AlgoverseEngine(item["strategy_config"]).run(frame)
        )
        for item in expected_variants
    ]
    fast = asyncio.run(replay_variants(space, frame))

    assert len(fast["results"]) == len(standard) == 32
    assert fast["cache"]["indicator_hits"] > 0
    assert fast["cache"]["signal_hits"] > 0
    for expected, actual in zip(standard, fast["results"]):
        result = actual["result"]
        assert result["trades"] == expected["trades"]
        for metric in (
            "total_trades",
            "net_profit",
            "final_equity",
            "max_drawdown",
            "cost_basis",
            "price_provenance",
            "fill_price_provenance",
            "transaction_costs_provenance",
            "slippage_provenance",
            "gross_pnl",
            "slippage_cost",
            "transaction_costs_total",
        ):
            assert result[metric] == expected[metric]
    assert any(item["result"]["total_trades"] == 1 for item in fast["results"])


def test_replay_can_persist_each_variant_without_retaining_batch_results():
    frame = _candles()
    space = VariantSpace(
        spec_version=1,
        base_strategy=_strategy(),
        dimensions=[
            VariantDimension(
                name="condition_threshold",
                path="/cases/0/entry_when/0/rhs_value",
                values=[101, 103],
            ),
        ],
    )
    persisted = []

    async def persist(item):
        persisted.append(item)

    replay = asyncio.run(
        replay_variants(
            space,
            frame,
            result_callback=persist,
            retain_results=False,
        )
    )

    assert replay["results"] == []
    assert replay["completed_variant_count"] == 2
    assert [item["status"] for item in persisted] == ["completed", "completed"]
    assert len({item["variant_id"] for item in persisted}) == 2
    assert all(
        item["result"]["price_provenance"] == "ACTUAL_HISTORICAL"
        for item in persisted
    )


def test_replay_reports_shared_archive_cache_counters():
    class ArchiveCache:
        stats = {
            "loads": 2,
            "verifications": 2,
            "hits": 3,
            "evictions": 0,
            "memory_bytes": 64,
            "max_memory_bytes": 128,
        }

    frame = _candles()
    space = VariantSpace(
        spec_version=1,
        base_strategy=_strategy(),
        dimensions=[],
    )
    provider = type(
        "ProviderWithArchiveCache",
        (),
        {
            "price_lookup_cache_stats": {"memory_bytes": 0},
            "archive_frame_cache": ArchiveCache(),
        },
    )()

    replay = asyncio.run(
        replay_variants(space, frame, derivative_data=provider)
    )

    assert replay["cache"]["candle_archives"] == ArchiveCache.stats


def test_condition_join_and_inclusion_variants_match_standard_engine():
    frame = _candles()
    base = _strategy()
    base["cases"][0]["entry_when"] = [
        {
            "lhs": "Current Candle Close",
            "op": ">=",
            "rhs_value": 102,
            "join": "AND",
        },
        {
            "lhs": "Current Candle Close",
            "op": "<",
            "rhs_value": 105,
        },
    ]
    space = VariantSpace(
        spec_version=1,
        base_strategy=base,
        dimensions=[
            VariantDimension(
                name="condition_join",
                path="/cases/0/entry_when/0/join",
                values=["AND", "OR"],
            ),
            VariantDimension(
                name="condition_include",
                path="/cases/0/entry_when/1",
                values=[True, False],
            ),
        ],
    )
    expected_variants = generate_variants(space)
    standard = [
        asyncio.run(AlgoverseEngine(item["strategy_config"]).run(frame))
        for item in expected_variants
    ]
    fast = asyncio.run(replay_variants(space, frame))

    assert len(standard) == len(fast["results"]) == 4
    for expected, actual in zip(standard, fast["results"]):
        assert actual["result"]["trades"] == expected["trades"]
        assert actual["result"]["net_profit"] == expected["net_profit"]


def test_indicator_parameter_and_timeframe_variants_match_standard_engine():
    frame = _candles()
    base = _strategy()
    base["indicator_config"] = [{
        "type": "SMA",
        "period": 1,
        "timeframe": "5m",
    }]
    base["cases"][0]["entry_when"] = [{
        "lhs": "SMA 1",
        "op": ">=",
        "rhs_value": 103,
    }]
    space = VariantSpace(
        spec_version=1,
        base_strategy=base,
        dimensions=[
            VariantDimension(
                name="indicator_parameter",
                path="/indicator_config/0/period",
                values=[1, 2],
            ),
            VariantDimension(
                name="indicator_timeframe",
                path="/indicator_config/0/timeframe",
                values=["5m", "15m"],
            ),
        ],
    )
    expected_variants = generate_variants(space)
    standard = [
        asyncio.run(AlgoverseEngine(item["strategy_config"]).run(frame))
        for item in expected_variants
    ]
    fast = asyncio.run(replay_variants(space, frame))

    assert len(standard) == len(fast["results"]) == 4
    for expected, actual in zip(standard, fast["results"]):
        assert actual["result"]["trades"] == expected["trades"]
        assert actual["result"]["net_profit"] == expected["net_profit"]


def test_lookback_variants_match_standard_engine():
    frame = _candles()
    base = _strategy()
    base["cases"][0]["entry_when"] = [{
        "lhs": "Current Candle Close",
        "op": "CROSSES_ABOVE",
        "rhs_value": 104,
        "lookback": 1,
    }]
    space = VariantSpace(
        spec_version=1,
        base_strategy=base,
        dimensions=[VariantDimension(
            name="condition_lookback",
            path="/cases/0/entry_when/0/lookback",
            values=[1, 2],
        )],
    )
    expected_variants = generate_variants(space)
    standard = [
        asyncio.run(AlgoverseEngine(item["strategy_config"]).run(frame))
        for item in expected_variants
    ]
    fast = asyncio.run(replay_variants(space, frame))

    assert len(standard) == len(fast["results"]) == 2
    for expected, actual in zip(standard, fast["results"]):
        assert actual["result"]["trades"] == expected["trades"]
        assert actual["result"]["net_profit"] == expected["net_profit"]


def test_trade_count_and_reentry_variants_match_standard_engine():
    frame = _candles()
    base = _strategy()
    base["reentry_policy"] = {
        "enabled": True,
        "max_reentries": 1,
        "cooldown_candles": 0,
    }
    space = VariantSpace(
        spec_version=1,
        base_strategy=base,
        dimensions=[
            VariantDimension(
                name="max_entries_per_day",
                path="/risk_management/max_transactions_per_day",
                values=[1, 2],
            ),
            VariantDimension(
                name="reentry_limit",
                path="/reentry_policy/max_reentries",
                values=[0, 1],
            ),
            VariantDimension(
                name="cooldown",
                path="/reentry_policy/cooldown_candles",
                values=[0, 1],
            ),
        ],
    )
    expected_variants = generate_variants(space)
    standard = [
        asyncio.run(AlgoverseEngine(item["strategy_config"]).run(frame))
        for item in expected_variants
    ]
    fast = asyncio.run(replay_variants(space, frame))

    assert len(standard) == len(fast["results"]) == 8
    assert any(item["total_trades"] == 2 for item in standard)
    for expected, actual in zip(standard, fast["results"]):
        assert actual["result"]["trades"] == expected["trades"]
        assert actual["result"]["net_profit"] == expected["net_profit"]


def test_slippage_variants_match_standard_engine():
    frame = _candles()
    base = _strategy()
    space = VariantSpace(
        spec_version=1,
        base_strategy=base,
        dimensions=[VariantDimension(
            name="slippage_percent",
            path="/slippage",
            values=[0, 0.1],
        )],
    )
    expected_variants = generate_variants(space)
    standard = [
        asyncio.run(AlgoverseEngine(item["strategy_config"]).run(frame))
        for item in expected_variants
    ]
    fast = asyncio.run(replay_variants(space, frame))

    assert len(standard) == len(fast["results"]) == 2
    for expected, actual in zip(standard, fast["results"]):
        assert actual["result"]["trades"] == expected["trades"]
        assert actual["result"]["net_profit"] == expected["net_profit"]
        assert actual["result"]["slippage_cost"] == expected["slippage_cost"]
        assert actual["result"]["fill_price_provenance"] == (
            expected["fill_price_provenance"]
        )


def test_weekday_and_direction_variants_match_standard_engine():
    frame = _candles()
    base = _strategy()
    space = VariantSpace(
        spec_version=1,
        base_strategy=base,
        dimensions=[
            VariantDimension(
                name="days_of_week",
                path="/trading_window/days_of_week",
                values=[[0], [2]],
            ),
            VariantDimension(
                name="direction",
                path="/position_sizing/direction",
                values=["BOTH", "LONG_ONLY", "SHORT_ONLY"],
            ),
            VariantDimension(
                name="entry_window_start",
                path="/trading_window/start_time",
                values=["09:15", "09:25"],
            ),
            VariantDimension(
                name="entry_window_end",
                path="/trading_window/end_time",
                values=["09:25", "09:30"],
            ),
        ],
    )
    expected_variants = generate_variants(space)
    standard = [
        asyncio.run(AlgoverseEngine(item["strategy_config"]).run(frame))
        for item in expected_variants
    ]
    fast = asyncio.run(replay_variants(space, frame))

    assert len(fast["results"]) == len(standard) == 24
    assert any(item["result"]["total_trades"] == 0 for item in fast["results"])
    for expected, actual in zip(standard, fast["results"]):
        assert actual["result"]["trades"] == expected["trades"]
        assert actual["result"]["total_trades"] == expected["total_trades"]
        assert actual["result"]["net_profit"] == expected["net_profit"]


def test_contract_selector_variants_match_standard_engine_with_fixed_contract_data():
    class ContractPriceFixture:
        async def resolve_option_contracts(self, legs, timestamp, spot):
            resolved = []
            for leg in legs:
                strike = 100 if leg["strike_selection"] == "ATM" else 110
                expiry = (
                    "2026-10-27"
                    if leg["expiry"] == "NEAREST_EXPIRY"
                    else "2026-11-03"
                )
                resolved.append({
                    "entry_price": 100.0,
                    "lot_size": 1,
                    "strike": strike,
                    "instrument_key": f"NSE_FO|{strike}|{expiry}",
                    "trading_symbol": f"TEST-{strike}-CE",
                    "expiry": expiry,
                })
            return resolved

        async def price_at(self, instrument_key, timestamp):
            return 100.0 if timestamp.minute <= 20 else 110.0

    frame = _candles()
    base = {
        "schema_version": 2,
        "instrument": "NIFTY 50",
        "timeframe": "5m",
        "capital": 100_000,
        "slippage": 0,
        "trading_window": {"start_time": "09:15", "end_time": "15:14"},
        "risk_management": {"max_transactions_per_day": 1},
        "cases": [{
            "case_id": 1,
            "entry_when": [{
                "lhs": "Time",
                "op": ">=",
                "rhs_value": "09:20",
            }],
            "exit_when": [{
                "lhs": "Time",
                "op": ">=",
                "rhs_value": "09:30",
            }],
            "legs": [
                {
                    "segment": "Option",
                    "action": "Buy",
                    "option_type": "CE",
                    "expiry": "NEAREST_EXPIRY",
                    "strike_selection": "ATM",
                    "lots": 1,
                },
                {
                    "segment": "Option",
                    "action": "Sell",
                    "option_type": "PE",
                    "expiry": "NEXT_WEEK",
                    "strike_selection": "ATM",
                    "lots": 1,
                },
            ],
        }],
    }
    space = VariantSpace(
        spec_version=1,
        base_strategy=base,
        dimensions=[
            VariantDimension(
                name="contract_selector",
                path="/cases/0/legs/0/strike_selection",
                values=["ATM", "OTM 1"],
            ),
            VariantDimension(
                name="expiry_selector",
                path="/cases/0/legs/0/expiry",
                values=["NEAREST_EXPIRY", "NEXT_WEEK"],
            ),
            VariantDimension(
                name="option_action",
                path="/cases/0/legs/0/action",
                values=["Buy", "Sell"],
            ),
        ],
    )
    fixture = ContractPriceFixture()
    expected_variants = generate_variants(space)
    standard = [
        asyncio.run(
            AlgoverseEngine(item["strategy_config"]).run(
                frame,
                derivative_data=fixture,
            )
        )
        for item in expected_variants
    ]
    fast = asyncio.run(
        replay_variants(space, frame, derivative_data=fixture)
    )

    assert len(standard) == len(fast["results"]) == 8
    for expected, actual in zip(standard, fast["results"]):
        result = actual["result"]
        assert result["trades"] == expected["trades"]
        assert result["total_trades"] == expected["total_trades"]
        assert result["net_profit"] == expected["net_profit"]
        if result["trades"]:
            legs = result["trades"][0]["legs"]
            assert len(legs) == 2
            assert legs[0]["expiry"] != legs[1]["expiry"] or (
                actual["strategy_config"]["cases"][0]["legs"][0]["expiry"]
                == "NEXT_WEEK"
            )


def test_missing_archived_contract_price_fails_fast_replay():
    class MissingContractPrice:
        async def resolve_option_contracts(self, legs, timestamp, spot):
            return [{
                "entry_price": 100.0,
                "lot_size": 1,
                "strike": 100,
                "instrument_key": "NSE_FO|100|27-10-2026",
                "trading_symbol": "TEST-100-CE",
                "expiry": "2026-10-27",
            } for _ in legs]

        async def price_at(self, instrument_key, timestamp):
            raise ValueError("archived contract candle is missing")

    frame = _candles()
    base = {
        "schema_version": 2,
        "instrument": "NIFTY 50",
        "timeframe": "5m",
        "capital": 100_000,
        "slippage": 0,
        "trading_window": {"start_time": "09:15", "end_time": "15:14"},
        "risk_management": {"max_transactions_per_day": 1},
        "cases": [{
            "case_id": 1,
            "entry_when": [{
                "lhs": "Time",
                "op": ">=",
                "rhs_value": "09:20",
            }],
            "exit_when": [],
            "legs": [{
                "segment": "Option",
                "action": "Buy",
                "option_type": "CE",
                "expiry": "NEAREST_EXPIRY",
                "strike_selection": "ATM",
                "lots": 1,
            }],
        }],
    }
    with pytest.raises(ValueError, match="archived contract candle is missing"):
        asyncio.run(
            replay_variants(
                VariantSpace(
                    spec_version=1,
                    base_strategy=base,
                    dimensions=[],
                ),
                frame,
                derivative_data=MissingContractPrice(),
            )
        )


def test_entry_candle_leg_stop_matches_standard_engine():
    class EntryCandleStopFixture:
        async def resolve_contract(self, leg, timestamp, spot):
            option_type = str(leg.get("option_type")).upper()
            return {
                "entry_price": 100.0,
                "lot_size": 1,
                "strike": 100.0,
                "instrument_key": option_type,
                "trading_symbol": f"TEST-{option_type}",
                "expiry": "2026-10-27",
            }

        async def price_at(self, instrument_key, timestamp):
            return 50.0 if instrument_key == "CE" else 100.0

    frame = _candles().iloc[:3].copy()
    base = {
        "schema_version": 2,
        "instrument": "NIFTY 50",
        "timeframe": "5m",
        "capital": 100_000,
        "slippage": 0,
        "trading_window": {"start_time": "09:15", "end_time": "15:14"},
        "risk_management": {"max_transactions_per_day": 1},
        "cases": [{
            "case_id": 1,
            "entry_when": [{
                "lhs": "Time",
                "op": ">=",
                "rhs_value": "09:20",
            }],
            "exit_when": [],
            "legs": [
                {
                    "segment": "Option",
                    "action": "Buy",
                    "option_type": "CE",
                    "strike_selection": "ATM",
                    "lots": 1,
                    "stop_loss_pct": 25,
                },
                {
                    "segment": "Option",
                    "action": "Buy",
                    "option_type": "PE",
                    "strike_selection": "ATM",
                    "lots": 1,
                    "stop_loss_pct": 90,
                    "take_profit_pct": 1000,
                },
            ],
        }],
    }
    fixture = EntryCandleStopFixture()
    space = VariantSpace(spec_version=1, base_strategy=base, dimensions=[])
    normalized = generate_variants(space)[0]["strategy_config"]
    expected = asyncio.run(
        AlgoverseEngine(normalized).run(frame, derivative_data=fixture)
    )
    actual = asyncio.run(
        replay_variants(space, frame, derivative_data=fixture)
    )["results"][0]["result"]

    assert actual["trades"] == expected["trades"]
    assert actual["trades"][0]["partial_exits"][0]["reason"] == (
        "Leg Stop Loss Hit"
    )
