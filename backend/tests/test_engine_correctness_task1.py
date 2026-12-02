"""Task 1 Verification Tests: Correctness of Algoverse Unified Strategy Engine."""

import asyncio
import math
import numpy as np
import pandas as pd
import pytest

from algoverse_unified_engine import AlgoverseEngine
from backend.app.strategies.canonical_schema import validate_canonical_strategy


def make_candles(close, open_=None, high=None, low=None, volume=None, start="2026-01-05 09:15", freq="5min"):
    close = np.array(close, dtype=float)
    index = pd.date_range(start, periods=len(close), freq=freq, tz="Asia/Kolkata")
    return pd.DataFrame(
        {
            "open": open_ if open_ is not None else close,
            "high": high if high is not None else close + 1.0,
            "low": low if low is not None else close - 1.0,
            "close": close,
            "volume": volume if volume is not None else np.full(len(close), 1000.0),
        },
        index=index,
    )


# ==============================================================================
# 1. Indicator Evaluation Tests
# ==============================================================================

def test_unknown_indicator_raises_validation_error():
    engine = AlgoverseEngine({"cases": []})
    df = make_candles([100.0, 101.0, 102.0])
    prepared = engine._prepare_indicators(df)

    # Unknown indicator must raise ValueError instead of silently returning 0.0
    with pytest.raises(ValueError, match="Unknown indicator or candle field"):
        engine._resolve_indicator_val("NON_EXISTENT_INDICATOR_XYZ", 1, prepared)


def test_rsi_edge_cases_continuous_gains_losses_and_flat():
    engine = AlgoverseEngine({"cases": []})

    # Continuous gains: prices only go up
    gains_df = make_candles([100.0 + i * 2.0 for i in range(25)])
    prepared_gains = engine._prepare_indicators(gains_df)
    rsi_gains = engine._resolve_indicator_val("RSI", 20, prepared_gains)
    assert math.isclose(rsi_gains, 100.0, rel_tol=1e-3)

    # Continuous losses: prices only go down
    losses_df = make_candles([100.0 - i * 2.0 for i in range(25)])
    prepared_losses = engine._prepare_indicators(losses_df)
    rsi_losses = engine._resolve_indicator_val("RSI", 20, prepared_losses)
    assert math.isclose(rsi_losses, 0.0, abs_tol=1e-3)

    # Flat prices: no changes
    flat_df = make_candles([100.0] * 25)
    prepared_flat = engine._prepare_indicators(flat_df)
    rsi_flat = engine._resolve_indicator_val("RSI", 20, prepared_flat)
    assert math.isclose(rsi_flat, 50.0, rel_tol=1e-3)


def test_configurable_indicator_parameters_and_aliases():
    config = {
        "instrument": "RELIANCE",
        "cases": [],
        "indicator_config": [
            {"type": "EMA", "period": 50, "price_source": "CLOSE"},
            {"type": "RSI", "period": 21},
        ],
    }
    engine = AlgoverseEngine(config)
    df = make_candles(np.linspace(100, 200, 60))
    prepared = engine._prepare_indicators(df)

    val_ema_50 = engine._resolve_indicator_val("EMA 50", 55, prepared)
    assert math.isfinite(val_ema_50)

    val_rsi_21 = engine._resolve_indicator_val("RSI (21)", 55, prepared)
    assert math.isfinite(val_rsi_21)


def test_zero_volume_vwap_returns_nan_not_close():
    engine = AlgoverseEngine({"cases": []})
    df = make_candles([100.0, 105.0, 110.0], volume=[0.0, 0.0, 0.0])
    prepared = engine._prepare_indicators(df)
    vwap_val = engine._resolve_indicator_val("VWAP", 1, prepared)
    assert math.isnan(vwap_val)


# ==============================================================================
# 2. Condition Evaluation & Operator Tests
# ==============================================================================

def test_recursive_nested_and_or_groups():
    engine = AlgoverseEngine({"cases": []})
    df = make_candles([10.0, 20.0, 30.0, 40.0, 50.0])
    t = df.index[3].to_pydatetime()

    # Nested structure: (Close > 100 AND Close > 200) OR (Close > 20 AND Close < 50)
    # Candle 3 close is 40.0. Group 1 is False. Group 2 is True. Combined result should be True.
    nested_group = {
        "conditions": [
            {
                "join": "OR",
                "conditions": [
                    {"lhs": "Current Candle Close", "op": ">", "rhs_value": 100, "join": "AND"},
                    {"lhs": "Current Candle Close", "op": ">", "rhs_value": 200},
                ],
            },
            {
                "join": "AND",
                "conditions": [
                    {"lhs": "Current Candle Close", "op": ">", "rhs_value": 20, "join": "AND"},
                    {"lhs": "Current Candle Close", "op": "<", "rhs_value": 50},
                ],
            },
        ]
    }
    assert engine._eval_condition_group(nested_group, 3, df, t) is True

    # When both branches are false: (Close > 100) OR (Close < 10)
    false_nested = {
        "conditions": [
            {"lhs": "Current Candle Close", "op": ">", "rhs_value": 100, "join": "OR"},
            {"lhs": "Current Candle Close", "op": "<", "rhs_value": 10},
        ]
    }
    assert engine._eval_condition_group(false_nested, 3, df, t) is False


def test_all_canonical_condition_operators():
    engine = AlgoverseEngine({"cases": []})
    df = pd.DataFrame({
        "close": [10.0, 20.0, 30.0, 25.0, 35.0],
        "open": [10.0, 20.0, 30.0, 25.0, 35.0],
        "high": [11.0, 21.0, 31.0, 26.0, 36.0],
        "low": [9.0, 19.0, 29.0, 24.0, 34.0],
        "volume": [100.0] * 5,
        "sig": [15.0, 15.0, 15.0, 30.0, 30.0],
    })
    t = pd.Timestamp("2026-01-05 09:30", tz="Asia/Kolkata").to_pydatetime()

    # CROSSES_ABOVE: at bar 1, prev_close 10 <= 15 and curr_close 20 > 15
    assert engine._eval_condition({"lhs": "close", "op": "CROSSES_ABOVE", "rhs_type": "indicator", "rhs_indicator": "sig"}, 1, df, t) is True
    # At bar 2, both > 15, so crossover did not occur at bar 2
    assert engine._eval_condition({"lhs": "close", "op": "CROSSES_ABOVE", "rhs_type": "indicator", "rhs_indicator": "sig"}, 2, df, t) is False

    # CROSSES_BELOW: at bar 3, prev_close 30 >= 30 and curr_close 25 < 30
    assert engine._eval_condition({"lhs": "close", "op": "CROSSES_BELOW", "rhs_type": "indicator", "rhs_indicator": "sig"}, 3, df, t) is True

    # >, <, >=, <=, ==, !=
    assert engine._eval_condition({"lhs": "close", "op": ">", "rhs_value": 20}, 2, df, t) is True
    assert engine._eval_condition({"lhs": "close", "op": "<", "rhs_value": 40}, 2, df, t) is True
    assert engine._eval_condition({"lhs": "close", "op": ">=", "rhs_value": 30}, 2, df, t) is True
    assert engine._eval_condition({"lhs": "close", "op": "<=", "rhs_value": 30}, 2, df, t) is True
    assert engine._eval_condition({"lhs": "close", "op": "==", "rhs_value": 30}, 2, df, t) is True
    assert engine._eval_condition({"lhs": "close", "op": "!=", "rhs_value": 25}, 2, df, t) is True

    # BETWEEN and OUTSIDE
    assert engine._eval_condition({"lhs": "close", "op": "BETWEEN", "rhs_value": 20, "rhs_upper_value": 35}, 2, df, t) is True
    assert engine._eval_condition({"lhs": "close", "op": "OUTSIDE", "rhs_value": 0, "rhs_upper_value": 25}, 2, df, t) is True

    # RISING and FALLING
    assert engine._eval_condition({"lhs": "close", "op": "RISING", "lookback": 2}, 2, df, t) is True
    # At bar 3 close fell from 30 to 25
    assert engine._eval_condition({"lhs": "close", "op": "FALLING", "lookback": 1}, 3, df, t) is True


def test_unimplemented_operator_never_evaluates_true():
    engine = AlgoverseEngine({"cases": []})
    df = make_candles([10.0, 20.0, 30.0])
    t = df.index[1].to_pydatetime()
    # Any fake/unimplemented operator must evaluate to False
    assert engine._eval_condition({"lhs": "Current Candle Close", "op": "INVALID_OP_XYZ", "rhs_value": 20}, 1, df, t) is False


# ==============================================================================
# 3. Strategy Case Handling & Priority Tests
# ==============================================================================

def test_explicit_case_priority_execution():
    # Two cases that both trigger at candle 1. Priority 0 must execute, Priority 1 must not.
    config = {
        "instrument": "RELIANCE",
        "strategy_type": "intraday",
        "capital": 100000,
        "slippage": 0,
        "transaction_costs": {"exchange": "NSE"},
        "trading_window": {"start_time": "09:15", "end_time": "15:14"},
        "risk_management": {"max_transactions_per_day": 10},
        "cases": [
            {
                "case_id": 2,
                "priority": 1,
                "name": "Low Priority Case",
                "entry_when": [{"indicator": "Time", "operator": ">=", "value": "09:20"}],
                "exit_when": [{"indicator": "Time", "operator": ">=", "value": "09:30"}],
                "legs": [{"segment": "Equity", "action": "Buy", "lots": 1}],
            },
            {
                "case_id": 1,
                "priority": 0,
                "name": "High Priority Case",
                "entry_when": [{"indicator": "Time", "operator": ">=", "value": "09:20"}],
                "exit_when": [{"indicator": "Time", "operator": ">=", "value": "09:30"}],
                "legs": [{"segment": "Equity", "action": "Buy", "lots": 1}],
            },
        ],
    }
    engine = AlgoverseEngine(config)
    df = make_candles([100.0, 101.0, 102.0, 103.0, 104.0])
    res = asyncio.run(engine.run(df))

    # The high priority case (case_id 1) must have executed first
    assert len(res["trades"]) > 0
    assert res["trades"][0]["case_id"] == 1
    assert res["trades"][0]["case_name"] == "High Priority Case"


def test_iron_condor_expiry_validation():
    engine = AlgoverseEngine({"cases": []})
    case = {"name": "Iron Condor"}

    # Mixed expiries must raise ValueError
    with pytest.raises(ValueError, match="one common listed expiry"):
        engine._validate_iron_condor_expiry(
            case,
            [{"expiry": "2026-10-27"}, {"expiry": "2026-11-03"}],
        )

    # Identical expiries must succeed without raising
    engine._validate_iron_condor_expiry(
        case,
        [{"expiry": "2026-10-27"}, {"expiry": "2026-10-27"}],
    )


# ==============================================================================
# 4. Risk Calculations & Execution Consistency Tests
# ==============================================================================

def test_equity_and_option_leg_handling_without_option_type_crash():
    config = {
        "instrument": "RELIANCE",
        "strategy_type": "intraday",
        "capital": 100000,
        "slippage": 0,
        "transaction_costs": {"exchange": "NSE"},
        "trading_window": {"start_time": "09:15", "end_time": "15:14"},
        "cases": [{
            "case_id": 1,
            "entry_when": [{"indicator": "Time", "operator": ">=", "value": "09:20"}],
            "exit_when": [{"indicator": "Time", "operator": ">=", "value": "09:25"}],
            "legs": [
                {"segment": "Equity", "action": "Buy", "option_type": None, "lots": 2},
            ],
        }],
    }
    engine = AlgoverseEngine(config)
    df = make_candles([100.0, 101.0, 102.0, 103.0])
    res = asyncio.run(engine.run(df))
    assert res["total_trades"] == 1
    trade = res["trades"][0]
    assert trade["legs"][0]["segment"] == "Equity"
    assert trade["legs"][0]["qty"] == 2


def test_percentage_stop_loss_and_take_profit():
    # Test that a 10% stop loss triggers when trade drops by 10% of entry cost
    config = {
        "instrument": "RELIANCE",
        "strategy_type": "intraday",
        "capital": 100000,
        "slippage": 0,
        "transaction_costs": {"exchange": "NSE"},
        "trading_window": {"start_time": "09:15", "end_time": "15:14"},
        "cases": [{
            "case_id": 1,
            "stop_loss_pct": 10.0,
            "take_profit_pct": 20.0,
            "entry_when": [{"indicator": "Time", "operator": ">=", "value": "09:20"}],
            "exit_when": [],
            "legs": [{"segment": "Equity", "action": "Buy", "lots": 1}],
        }],
    }
    engine = AlgoverseEngine(config)
    # Candle 0: 100, Candle 1 (09:20): enters at 100, Candle 2 (09:25): drops to 85 (losing 15% > 10% SL)
    df = make_candles([100.0, 100.0, 85.0, 80.0])
    res = asyncio.run(engine.run(df))
    assert res["total_trades"] == 1
    assert "Stop Loss Hit" in res["trades"][0]["exit_reason"]
