from __future__ import annotations

import asyncio

import pandas as pd
import pytest

from algoverse_unified_engine import AlgoverseEngine
from backend.app.market_data.upstox_derivatives import HistoricalMarketDataError
from backend.app.optimization.runner import replay_variants
from backend.app.optimization.variant_space import (
    VariantDimension,
    VariantSpace,
    capability_catalog,
    generate_variants,
)
from backend.app.strategies.canonical_schema import validate_canonical_strategy


def _candles() -> pd.DataFrame:
    index = pd.date_range(
        "2026-10-21 09:15",
        periods=6,
        freq="5min",
        tz="Asia/Kolkata",
        name="timestamp",
    )
    close = pd.Series([100, 101, 102, 103, 104, 105], index=index, dtype=float)
    return pd.DataFrame({
        "open": close,
        "high": close + 1,
        "low": close - 1,
        "close": close,
        "volume": 10,
    })


def _strategy() -> dict:
    return {
        "schema_version": 2,
        "instrument": "NIFTY 50",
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
        "exit_rules": {},
        "cases": [{
            "case_id": 1,
            "entry_when": [{
                "lhs": "Time",
                "op": ">=",
                "rhs_value": "09:20",
            }],
            "exit_when": [],
            "legs": [{
                "segment": "Equity",
                "action": "Buy",
                "lots": 1,
            }],
        }],
    }


def _first_trade(config: dict, frame: pd.DataFrame | None = None) -> dict:
    result = asyncio.run(
        AlgoverseEngine(config).run(frame if frame is not None else _candles())
    )
    assert result["total_trades"] == 1
    return result["trades"][0]


class HistoricalOptionFixture:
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

    async def ohlc_at(self, instrument_key, timestamp):
        return {"open": 100.0, "high": 103.0, "low": 97.0, "close": 100.0}


def test_point_stop_wins_when_actual_option_ohlc_hits_stop_and_target():
    config = _strategy()
    config["cases"][0]["legs"][0].update({
        "segment": "Option",
        "option_type": "CE",
        "expiry": "NEAREST_EXPIRY",
        "strike_selection": "ATM",
    })
    config["exit_rules"] = {
        "stop_loss_points": 1,
        "take_profit_points": 1,
    }
    result = asyncio.run(
        AlgoverseEngine(config).run(_candles(), HistoricalOptionFixture())
    )

    assert result["trades"][0]["exit_reason"] == "Point Stop Loss Hit"
    assert result["trades"][0]["legs"][0]["exit_market_price_provenance"] == (
        "ACTUAL_HISTORICAL"
    )
    assert result["trades"][0]["legs"][0]["exit_fill"]["market_price"] == 100


def test_reward_to_risk_derives_target_from_stop_points():
    config = _strategy()
    frame = _candles()
    frame.loc[frame.index[2], "low"] = 101
    config["exit_rules"] = {
        "stop_loss_points": 1,
        "reward_to_risk": 2,
    }
    trade = _first_trade(config, frame)

    assert trade["exit_reason"] == "Point Take Profit Hit"
    assert trade["exit_time"].endswith("09:25")


def test_fixed_step_trailing_uses_peak_close_and_never_moves_down():
    config = _strategy()
    frame = _candles()
    frame.loc[frame.index[2], ["close", "high", "low"]] = [103, 104, 102]
    frame.loc[frame.index[3], ["close", "high", "low"]] = [101, 102, 100]
    config["exit_rules"] = {
        "fixed_trailing_stop": {
            "activation_points": 2,
            "step_points": 1,
            "break_even_offset_points": 0,
        },
    }
    trade = _first_trade(config, frame)

    assert trade["exit_reason"] == "Fixed Step Trailing Stop Hit"
    assert trade["exit_time"].endswith("09:30")


def test_fixed_step_trailing_variants_match_standard_engine():
    config = _strategy()
    frame = _candles()
    frame.loc[frame.index[2], ["close", "high", "low"]] = [103, 104, 102]
    frame.loc[frame.index[3], ["close", "high", "low"]] = [101, 102, 100]
    config["exit_rules"] = {
        "fixed_trailing_stop": {
            "activation_points": 2,
            "step_points": 1,
            "break_even_offset_points": 0,
        },
    }
    space = VariantSpace(
        spec_version=1,
        base_strategy=config,
        dimensions=[VariantDimension(
            name="trailing_activation_points",
            path="/exit_rules/fixed_trailing_stop/activation_points",
            values=[2, 3],
        )],
    )
    variants = generate_variants(space)
    standard = [
        asyncio.run(AlgoverseEngine(item["strategy_config"]).run(frame))
        for item in variants
    ]
    replay = asyncio.run(replay_variants(space, frame))

    for expected, actual in zip(standard, replay["results"]):
        assert actual["result"]["trades"] == expected["trades"]


@pytest.mark.parametrize(
    ("exit_rules", "expected_reason"),
    [
        ({"max_holding_candles": 1}, "Maximum Holding Candles Reached"),
        ({"square_off_time": "09:25"}, "09:25 Square-Off"),
    ],
)
def test_time_exit_and_square_off_close_on_first_available_candle(
    exit_rules,
    expected_reason,
):
    config = _strategy()
    config["exit_rules"] = exit_rules
    trade = _first_trade(config)

    assert trade["exit_reason"] == expected_reason
    assert trade["exit_time"].endswith("09:25")


def test_square_off_fails_when_actual_option_close_is_unavailable():
    class MissingOptionPrice(HistoricalOptionFixture):
        async def price_at(self, instrument_key, timestamp):
            raise HistoricalMarketDataError(
                f"No Upstox candle exists for contract {instrument_key}."
            )

    config = _strategy()
    config["cases"][0]["legs"][0].update({
        "segment": "Option",
        "option_type": "CE",
        "expiry": "NEAREST_EXPIRY",
        "strike_selection": "ATM",
    })
    config["exit_rules"] = {"square_off_time": "09:25"}
    with pytest.raises(HistoricalMarketDataError, match="No Upstox candle exists"):
        asyncio.run(
            AlgoverseEngine(config).run(_candles(), MissingOptionPrice())
        )


def test_reward_to_risk_schema_requires_a_stop_without_explicit_target():
    config = _strategy()
    config["exit_rules"] = {"reward_to_risk": 2}
    validation = validate_canonical_strategy(config)

    assert validation["execution_ready"] is False
    assert any(
        "reward_to_risk requires stop_loss_points" in issue["description"]
        for issue in validation["issues"]
    )


def test_priority_exit_variants_match_standard_engine_trade_for_trade():
    config = _strategy()
    config["exit_rules"] = {
        "stop_loss_points": 1,
        "take_profit_points": 2,
    }
    space = VariantSpace(
        spec_version=1,
        base_strategy=config,
        dimensions=[
            VariantDimension(
                name="stop_loss_points",
                path="/exit_rules/stop_loss_points",
                values=[1, 2],
            ),
            VariantDimension(
                name="take_profit_points",
                path="/exit_rules/take_profit_points",
                values=[1, 2],
            ),
        ],
    )
    variants = generate_variants(space)
    standard = [
        asyncio.run(
            AlgoverseEngine(variant["strategy_config"]).run(_candles())
        )
        for variant in variants
    ]
    replay = asyncio.run(replay_variants(space, _candles()))

    for expected, actual in zip(standard, replay["results"]):
        assert actual["result"]["trades"] == expected["trades"]
        assert actual["result"]["financial_metrics"] == expected["financial_metrics"]
    assert replay["signal_configuration_count"] == 1

    time_config = _strategy()
    time_space = VariantSpace(
        spec_version=1,
        base_strategy=time_config,
        dimensions=[
            VariantDimension(
                name="max_holding_candles",
                path="/exit_rules/max_holding_candles",
                values=[1, 2],
            ),
            VariantDimension(
                name="square_off_time",
                path="/exit_rules/square_off_time",
                values=["09:25", "09:30"],
            ),
        ],
    )
    time_variants = generate_variants(time_space)
    standard_time = [
        asyncio.run(AlgoverseEngine(item["strategy_config"]).run(_candles()))
        for item in time_variants
    ]
    replay_time = asyncio.run(replay_variants(time_space, _candles()))
    for expected, actual in zip(standard_time, replay_time["results"]):
        assert actual["result"]["trades"] == expected["trades"]

    rr_config = _strategy()
    rr_config["exit_rules"] = {
        "stop_loss_points": 1,
        "reward_to_risk": 1,
    }
    rr_frame = _candles()
    rr_frame.loc[rr_frame.index[2], "high"] = 102
    rr_frame.loc[rr_frame.index[3], "high"] = 103
    rr_space = VariantSpace(
        spec_version=1,
        base_strategy=rr_config,
        dimensions=[VariantDimension(
            name="reward_to_risk",
            path="/exit_rules/reward_to_risk",
            values=[1, 2],
        )],
    )
    rr_variants = generate_variants(rr_space)
    standard_rr = [
        asyncio.run(AlgoverseEngine(item["strategy_config"]).run(rr_frame))
        for item in rr_variants
    ]
    replay_rr = asyncio.run(replay_variants(rr_space, rr_frame))
    for expected, actual in zip(standard_rr, replay_rr["results"]):
        assert actual["result"]["trades"] == expected["trades"]

    catalog = {item["name"]: item for item in capability_catalog()}
    assert catalog["exits.stop_loss_points"]["status"] == "SUPPORTED"
    assert catalog["exits.trailing_fixed"]["status"] == "SUPPORTED"
    assert catalog["exits.time_based_and_square_off"]["status"] == "SUPPORTED"
