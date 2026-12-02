import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace

import pandas as pd
from datetime import date
import pytest

from algoverse_unified_engine import AlgoverseEngine
from backend.app.execution.strategy_runtime import _paper_trade_counts_toward_realized
from backend.app.market_data.upstox_derivatives import UpstoxDerivativesData
from backend.app.strategies.canonical_schema import migrate_strategy_config


class TwoLegDerivativeData:
    async def resolve_contract(self, leg, timestamp, spot):
        option_type = str(leg.get("option_type")).upper()
        return {
            "entry_price": 100.0,
            "lot_size": 1,
            "strike": 100.0,
            "instrument_key": option_type,
            "trading_symbol": f"TEST-{option_type}",
            "expiry": "2026-01-08",
        }

    async def price_at(self, instrument_key, timestamp):
        return 50.0 if instrument_key == "CE" else 100.0


def _time_condition(operator, value):
    return {"lhs": "Time", "op": operator, "rhs_value": value}


def _live_entry_config(started_at):
    return {
        "instrument": "NIFTY 50",
        "timeframe": "5m",
        "capital": 100_000,
        "strategy_type": "intraday",
        "trading_window": {"start_time": "09:15", "end_time": "15:14"},
        "risk_management": {"max_transactions_per_day": 1},
        "_live_mode": True,
        "_live_start_time": started_at,
        "_live_windows": [{"start": started_at, "end": None}],
        "cases": [{
            "entry_when": [_time_condition(">=", "09:15")],
            "exit_when": [],
            "legs": [{
                "segment": "Option",
                "action": "Buy",
                "option_type": "CE",
                "strike_selection": "ATM",
                "lots": 1,
            }],
        }],
    }


def test_live_entry_in_candle_opened_before_deploy_is_allowed_after_candle_closes():
    candles = pd.DataFrame(
        {
            "open": [100, 100],
            "high": [101, 101],
            "low": [99, 99],
            "close": [100, 100],
            "volume": [10, 10],
        },
        index=pd.date_range(
            "2026-01-05 09:10",
            periods=2,
            freq="5min",
            tz="Asia/Kolkata",
        ),
    )

    result = asyncio.run(
        AlgoverseEngine(
            _live_entry_config("2026-01-05T09:17:00+05:30")
        ).run(candles)
    )

    assert result["open_position"] is not None
    assert result["entry_signal_count"] == 1


def test_live_entry_is_not_allowed_when_deployment_follows_candle_close():
    candles = pd.DataFrame(
        {
            "open": [100, 100],
            "high": [101, 101],
            "low": [99, 99],
            "close": [100, 100],
            "volume": [10, 10],
        },
        index=pd.date_range(
            "2026-01-05 09:10",
            periods=2,
            freq="5min",
            tz="Asia/Kolkata",
        ),
    )

    result = asyncio.run(
        AlgoverseEngine(
            _live_entry_config("2026-01-05T09:21:00+05:30")
        ).run(candles)
    )

    assert result["open_position"] is None
    assert result["entry_signal_count"] == 0


def test_leg_stop_exits_only_the_triggered_leg():
    candles = pd.DataFrame(
        {
            "open": [100, 100, 100, 100],
            "high": [101, 101, 101, 101],
            "low": [99, 99, 99, 99],
            "close": [100, 100, 100, 100],
            "volume": [10, 10, 10, 10],
        },
        index=pd.date_range("2026-01-05 09:15", periods=4, freq="5min", tz="Asia/Kolkata"),
    )
    config = {
        "instrument": "NIFTY 50",
        "capital": 100_000,
        "risk_management": {"max_transactions_per_day": 1},
        "cases": [{
            "entry_when": [_time_condition(">=", "09:20")],
            "exit_when": [],
            "stop_loss_pct": 1000,
            "take_profit_pct": 1000,
            "legs": [
                {"segment": "Option", "action": "Buy", "option_type": "CE",
                 "strike_selection": "ATM", "lots": 1, "stop_loss_pct": 25},
                {"segment": "Option", "action": "Buy", "option_type": "PE",
                 "strike_selection": "ATM", "lots": 1, "stop_loss_pct": 90,
                 "take_profit_pct": 1000},
            ],
        }],
    }

    result = asyncio.run(AlgoverseEngine(config).run(candles, TwoLegDerivativeData()))

    assert len(result["trades"]) == 1
    trade = result["trades"][0]
    assert len(trade["partial_exits"]) == 1
    assert trade["partial_exits"][0]["reason"] == "Leg Stop Loss Hit"
    assert len(trade["legs"]) == 2
    assert trade["remaining_legs"] == []
    assert trade["legs"][0]["exit_reason"] == "Leg Stop Loss Hit"
    assert trade["legs"][0]["exit_market_price"] == 50.0
    assert trade["legs"][0]["exit_fill"]["fill_price"] == 49.95
    assert trade["legs"][0]["exit_fill"]["time"] == "05 Jan 2026 09:25"
    assert trade["legs"][1]["exit_reason"] == "Backtest End"
    assert trade["legs"][1]["exit_fill"]["time"] == "05 Jan 2026 09:30"
    assert trade["legs"][0]["exit_fill"]["time"] != trade["legs"][1]["exit_fill"]["time"]
    assert round(sum(float(leg["pnl"]) for leg in trade["legs"]), 2) == trade["profit"]
    assert trade["partial_exits"][0]["pnl"] == trade["legs"][0]["pnl"]
    assert trade["partial_exits"][0]["exit_fill"] == trade["legs"][0]["exit_fill"]


def test_identical_inputs_produce_identical_trade_ledger():
    candles = pd.DataFrame(
        {
            "open": [100, 100, 100],
            "high": [101, 101, 101],
            "low": [99, 99, 99],
            "close": [100, 100, 100],
            "volume": [10, 10, 10],
        },
        index=pd.date_range(
            "2026-01-05 09:15",
            periods=3,
            freq="5min",
            tz="Asia/Kolkata",
        ),
    )
    config = {
        "instrument": "NIFTY 50",
        "capital": 100_000,
        "risk_management": {"max_transactions_per_day": 1},
        "cases": [{
            "entry_when": [_time_condition(">=", "09:20")],
            "exit_when": [_time_condition(">=", "09:25")],
            "legs": [{
                "segment": "Option",
                "action": "Buy",
                "option_type": "CE",
                "strike_selection": "ATM",
                "lots": 1,
            }],
        }],
    }

    first = asyncio.run(
        AlgoverseEngine(config).run(candles.copy(), TwoLegDerivativeData())
    )
    second = asyncio.run(
        AlgoverseEngine(config).run(candles.copy(), TwoLegDerivativeData())
    )

    assert first["trades"] == second["trades"]


def test_entries_only_use_trading_dates_present_in_index_candles():
    class EntryDateRecorder:
        def __init__(self):
            self.entry_dates = []

        async def resolve_contract(self, leg, timestamp, spot):
            self.entry_dates.append(timestamp.date())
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
            return 100.0

    index = pd.DatetimeIndex([
        "2026-10-21 09:15",
        "2026-10-21 09:20",
        "2026-10-21 09:25",
        "2026-10-23 09:15",
        "2026-10-23 09:20",
        "2026-10-23 09:25",
    ], tz="Asia/Kolkata")
    candles = pd.DataFrame(
        {
            "open": [100] * 6,
            "high": [101] * 6,
            "low": [99] * 6,
            "close": [100] * 6,
            "volume": [10] * 6,
        },
        index=index,
    )
    config = {
        "instrument": "NIFTY 50",
        "capital": 100_000,
        "risk_management": {"max_transactions_per_day": 1},
        "cases": [{
            "entry_when": [_time_condition(">=", "09:20")],
            "exit_when": [_time_condition(">=", "09:25")],
            "legs": [{
                "segment": "Option",
                "action": "Buy",
                "option_type": "CE",
                "strike_selection": "ATM",
                "lots": 1,
            }],
        }],
    }
    data = EntryDateRecorder()

    result = asyncio.run(AlgoverseEngine(config).run(candles, data))

    assert len(result["trades"]) == 2
    assert [entry_date.isoformat() for entry_date in data.entry_dates] == [
        "2026-10-21",
        "2026-10-23",
    ]


def test_live_flat_strategy_evaluates_only_latest_candle_and_keeps_daily_entry_count():
    candles = pd.DataFrame(
        {
            "open": [100, 100, 100, 100],
            "high": [101, 101, 101, 101],
            "low": [99, 99, 99, 99],
            "close": [100, 100, 100, 100],
            "volume": [10, 10, 10, 10],
        },
        index=pd.date_range(
            "2026-01-05 09:15",
            periods=4,
            freq="5min",
            tz="Asia/Kolkata",
        ),
    )
    config = {
        "instrument": "NIFTY 50",
        "_live_mode": True,
        "_live_start_time": "2026-01-05T09:15:00+05:30",
        "_live_windows": [{"start": "2026-01-05T09:15:00+05:30", "end": None}],
        "_live_daily_trans_count": 1,
        "capital": 100_000,
        "risk_management": {"max_transactions_per_day": 2},
        "reentry_policy": {"enabled": True, "max_reentries": 1},
        "cases": [{
            "entry_when": [_time_condition(">=", "09:20")],
            "exit_when": [],
            "legs": [{
                "segment": "Option",
                "action": "Buy",
                "option_type": "CE",
                "strike_selection": "ATM",
                "lots": 1,
            }],
        }],
    }

    result = asyncio.run(AlgoverseEngine(config).run(candles))

    assert result["trades"] == []
    assert result["open_position"]["entry_time"] == "05 Jan 2026 09:30"
    assert result["open_position"]["engine_state"]["daily_trans_count"] == 2

    config["_live_daily_trans_count"] = 2
    capped_result = asyncio.run(AlgoverseEngine(config).run(candles))
    assert capped_result["open_position"] is None

    config["_live_daily_trans_count"] = 1
    config["_live_manual_exit_blocked"] = True
    manually_flat_result = asyncio.run(AlgoverseEngine(config).run(candles))
    assert manually_flat_result["open_position"] is None
    assert any(
        "after a manual exit" in rejection["reason"]
        for rejection in manually_flat_result["entry_rejections"]
    )


def test_current_month_alias_uses_nearest_listed_expiry_without_weekly_guard():
    selected = UpstoxDerivativesData._select_expiry(
        [date(2026, 11, 23)],
        date(2026, 10, 28),
        "Current Month",
    )

    assert selected == date(2026, 11, 23)


def test_missing_leg_risk_fields_do_not_create_leg_exits():
    candles = pd.DataFrame(
        {
            "open": [100, 100, 100],
            "high": [101, 101, 101],
            "low": [99, 99, 99],
            "close": [100, 100, 100],
            "volume": [10, 10, 10],
        },
        index=pd.date_range(
            "2026-01-05 09:15",
            periods=3,
            freq="5min",
            tz="Asia/Kolkata",
        ),
    )
    config = {
        "instrument": "NIFTY 50",
        "capital": 100_000,
        "risk_management": {"max_transactions_per_day": 1},
        "cases": [{
            "entry_when": [_time_condition(">=", "09:20")],
            "exit_when": [],
            "stop_loss_pct": 1000,
            "take_profit_pct": 1000,
            "legs": [{
                "segment": "Option",
                "action": "Buy",
                "option_type": "CE",
                "strike_selection": "ATM",
                "lots": 1,
            }],
        }],
    }

    result = asyncio.run(AlgoverseEngine(config).run(candles, TwoLegDerivativeData()))

    trade = result["trades"][0]
    assert trade["partial_exits"] == []
    assert trade["legs"][0]["exit_reason"] == "Backtest End"


def test_case_target_includes_realized_loss_from_previously_closed_leg():
    config, candles, state = _quote_backed_live_position()
    config["cases"][0]["exit_when"] = []

    closed_leg = deepcopy(state["legs"][0])
    closed_leg.update({"leg_id": 1, "qty": 1, "entry_market_price": 100.0})
    open_leg = {
        "leg_id": 2,
        "segment": "Option",
        "action": "SELL",
        "option_type": "PE",
        "qty": 1,
        "lots": 1,
        "lot_size": 1,
        "strike": 100.0,
        "entry_premium": 50.0,
        "entry_market_price": 50.0,
        "entry_market_price_provenance": "ACTUAL_UPSTOX_QUOTE",
        "instrument_key": "NSE_FO|TEST-PE",
    }
    state["legs"] = [open_leg]
    state["all_legs"] = [closed_leg, deepcopy(open_leg)]
    state["total_cost"] = 50.0
    state["initial_total_cost"] = 150.0
    state["realized_partial_pnl"] = -60.0
    state["sl_pct"] = 1000.0
    state["tp_pct"] = 10.0
    quote_time = pd.Timestamp("2026-01-05 09:30", tz="Asia/Kolkata")

    result = asyncio.run(
        AlgoverseEngine(config).run(
            candles,
            live_position_state=state,
            live_option_quotes={
                "NSE_FO|TEST-PE": {
                    "ltp": 20.0,
                    "received_at": quote_time.isoformat(),
                }
            },
            live_evaluation_time=quote_time,
        )
    )

    assert result["trades"] == []
    assert result["open_position"] is not None
    assert result["open_position"]["engine_state"]["total_cost"] == 150.0
    assert result["open_position"]["engine_state"]["realized_partial_pnl"] == -60.0


def _quote_backed_live_position():
    candles = pd.DataFrame(
        {
            "open": [100, 100, 100],
            "high": [101, 101, 101],
            "low": [99, 99, 99],
            "close": [100, 100, 100],
            "volume": [10, 10, 10],
        },
        index=pd.date_range(
            "2026-01-05 09:15",
            periods=3,
            freq="5min",
            tz="Asia/Kolkata",
        ),
    )
    config = {
        "instrument": "NIFTY 50",
        "_live_mode": True,
        "capital": 100_000,
        "risk_management": {"max_transactions_per_day": 1},
        "cases": [{
            "case_id": 1,
            "entry_when": [_time_condition(">=", "09:25")],
            "exit_when": [_time_condition(">=", "09:30")],
            "legs": [{
                "segment": "Option",
                "action": "Buy",
                "option_type": "CE",
                "strike_selection": "ATM",
                "lots": 1,
            }],
        }],
    }
    initial = asyncio.run(AlgoverseEngine(config).run(candles))
    state = deepcopy(initial["open_position"]["engine_state"])
    json.dumps(state, allow_nan=False)
    leg = state["legs"][0]
    leg.update({
        "instrument_key": "NSE_FO|TEST-CE",
        "entry_premium": 100.0,
        "entry_market_price": 100.0,
        "entry_market_price_provenance": "ACTUAL_UPSTOX_QUOTE",
        "current_premium": 100.0,
    })
    state["all_legs"] = deepcopy(state["legs"])
    state["total_cost"] = 100.0 * float(leg["qty"])
    state["premium_entry_price"] = 100.0
    return config, candles, state


def test_live_position_exit_uses_actual_option_quote_for_realized_pnl():
    config, candles, state = _quote_backed_live_position()
    quote_time = pd.Timestamp("2026-01-05 09:30", tz="Asia/Kolkata")
    result = asyncio.run(
        AlgoverseEngine(config).run(
            candles,
            live_position_state=state,
            live_option_quotes={
                "NSE_FO|TEST-CE": {
                    "ltp": 80.0,
                    "received_at": quote_time.isoformat(),
                }
            },
            live_evaluation_time=quote_time,
        )
    )

    trade = result["trades"][0]
    assert trade["legs"][0]["exit_fill"]["market_price"] == 80.0
    assert trade["premium_exit_price"] == 80.0
    assert trade["price_provenance"] == "ACTUAL_UPSTOX_QUOTE"
    assert trade["profit"] == trade["legs"][0]["pnl"]


def test_manual_position_exit_uses_actual_option_quote_and_records_action_id():
    config, candles, state = _quote_backed_live_position()
    state["manual_controls"] = {
        "exit_all": True,
        "action_id": "manual-action-1",
    }
    quote_time = pd.Timestamp("2026-01-05 09:30", tz="Asia/Kolkata")

    result = asyncio.run(
        AlgoverseEngine(config).run(
            candles,
            live_position_state=state,
            live_option_quotes={
                "NSE_FO|TEST-CE": {
                    "ltp": 80.0,
                    "received_at": quote_time.isoformat(),
                }
            },
            live_evaluation_time=quote_time,
        )
    )

    trade = result["trades"][0]
    assert trade["exit_reason"] == "Manual Exit"
    assert trade["manual_exit"] is True
    assert trade["manual_action_id"] == "manual-action-1"
    assert trade["legs"][0]["exit_fill"]["market_price"] == 80.0
    assert trade["price_provenance"] == "ACTUAL_UPSTOX_QUOTE"


def test_manual_leg_partial_exit_records_manual_fill_and_remaining_leg_quantity():
    config, candles, state = _quote_backed_live_position()
    config["cases"][0]["exit_when"] = []
    leg = state["legs"][0]
    leg.update({
        "qty": 4,
        "lots": 4,
        "manual_control": {
            "exit_quantity": 2,
            "action_id": "manual-leg-1",
        },
    })
    state["all_legs"] = deepcopy(state["legs"])
    state["total_cost"] = 400.0
    quote_time = pd.Timestamp("2026-01-05 09:30", tz="Asia/Kolkata")

    result = asyncio.run(
        AlgoverseEngine(config).run(
            candles,
            live_position_state=state,
            live_option_quotes={
                "NSE_FO|TEST-CE": {
                    "ltp": 80.0,
                    "received_at": quote_time.isoformat(),
                }
            },
            live_evaluation_time=quote_time,
        )
    )

    trade = result["trades"][0]
    manual_partial = next(item for item in trade["partial_exits"] if item["manual"])
    assert manual_partial["quantity"] == 2
    assert manual_partial["manual_action_id"] == "manual-leg-1"


def test_manual_full_leg_exit_uses_actual_quote_and_closes_position():
    config, candles, state = _quote_backed_live_position()
    config["cases"][0]["exit_when"] = []
    leg = state["legs"][0]
    leg.update({
        "qty": 65,
        "lots": 1,
        "lot_size": 65,
        "manual_control": {
            "exit_quantity": 65,
            "action_id": "manual-full-leg",
        },
    })
    state["all_legs"] = deepcopy(state["legs"])
    state["total_cost"] = 6_500.0
    quote_time = pd.Timestamp("2026-01-05 09:30", tz="Asia/Kolkata")

    result = asyncio.run(
        AlgoverseEngine(config).run(
            candles,
            live_position_state=state,
            live_option_quotes={
                "NSE_FO|TEST-CE": {
                    "ltp": 80.0,
                    "received_at": quote_time.isoformat(),
                }
            },
            live_evaluation_time=quote_time,
        )
    )

    trade = result["trades"][0]
    assert trade["exit_reason"] == "Manual Exit"
    assert trade["manual_exit"] is True
    assert trade["manual_action_id"] == "manual-full-leg"
    assert trade["quantity"] == 65
    assert trade["entry_price"] == 100.0
    assert trade["exit_price"] == 79.96
    assert trade["market_exit_price"] == 80.0
    assert trade["profit"] == trade["legs"][0]["pnl"]
    assert trade["legs"][0]["exit_fill"]["market_price"] == 80.0
    assert trade["legs"][0]["exit_market_price_provenance"] == "ACTUAL_UPSTOX_QUOTE"
    assert _paper_trade_counts_toward_realized(SimpleNamespace(
        entry_indicators=trade["legs"],
        exit_indicators={"price_provenance": trade["price_provenance"]},
    ))
    assert result["open_position"] is None


def test_manual_full_leg_exit_keeps_other_position_legs_open():
    config, candles, state = _quote_backed_live_position()
    config["cases"][0]["exit_when"] = []
    first_leg = state["legs"][0]
    first_leg.update({
        "qty": 65,
        "lots": 1,
        "lot_size": 65,
        "manual_control": {
            "exit_quantity": 65,
            "action_id": "manual-one-leg",
        },
    })
    second_leg = {
        "leg_id": 2,
        "segment": "Option",
        "action": "Sell",
        "option_type": "PE",
        "qty": 65,
        "lots": 1,
        "lot_size": 65,
        "strike": 100.0,
        "entry_premium": 50.0,
        "entry_market_price": 50.0,
        "entry_market_price_provenance": "ACTUAL_UPSTOX_QUOTE",
        "instrument_key": "NSE_FO|TEST-PE",
    }
    state["legs"].append(second_leg)
    state["all_legs"] = deepcopy(state["legs"])
    state["total_cost"] = 9_750.0
    quote_time = pd.Timestamp("2026-01-05 09:30", tz="Asia/Kolkata")

    result = asyncio.run(
        AlgoverseEngine(config).run(
            candles,
            live_position_state=state,
            live_option_quotes={
                "NSE_FO|TEST-CE": {
                    "ltp": 80.0,
                    "received_at": quote_time.isoformat(),
                },
                "NSE_FO|TEST-PE": {
                    "ltp": 55.0,
                    "received_at": quote_time.isoformat(),
                },
            },
            live_evaluation_time=quote_time,
        )
    )

    assert result["trades"][0]["manual_exit"] is True
    assert result["trades"][0]["manual_action_id"] == "manual-one-leg"
    assert [leg["leg_id"] for leg in result["open_position"]["legs"]] == [2]
    assert result["open_position"]["premium_quantity"] == 65


def test_leg_price_protection_exits_only_the_configured_quantity():
    config, candles, state = _quote_backed_live_position()
    config["cases"][0]["exit_when"] = []
    state["legs"][0]["manual_control"] = {
        "quantity": 25,
        "target_price": 120.0,
        "stop_loss_price": 90.0,
        "action_id": "leg-stop-25",
    }
    quote_time = pd.Timestamp("2026-01-05 09:30", tz="Asia/Kolkata")

    result = asyncio.run(
        AlgoverseEngine(config).run(
            candles,
            live_position_state=state,
            live_option_quotes={
                "NSE_FO|TEST-CE": {
                    "ltp": 80.0,
                    "received_at": quote_time.isoformat(),
                }
            },
            live_evaluation_time=quote_time,
        )
    )

    trade = result["trades"][0]
    assert trade["exit_reason"] == "Manual Stop Loss"
    assert trade["manual_action_id"] == "leg-stop-25"
    assert trade["quantity"] == 25
    assert trade["partial_exits"][0]["reason"] == "Manual Stop Loss"
    assert result["open_position"]["premium_quantity"] == 25


def test_position_pnl_protection_exits_at_actual_option_quote():
    config, candles, state = _quote_backed_live_position()
    config["cases"][0]["exit_when"] = []
    state["manual_controls"] = {
        "target_pnl": 100.0,
        "action_id": "position-target",
    }
    quote_time = pd.Timestamp("2026-01-05 09:30", tz="Asia/Kolkata")

    result = asyncio.run(
        AlgoverseEngine(config).run(
            candles,
            live_position_state=state,
            live_option_quotes={
                "NSE_FO|TEST-CE": {
                    "ltp": 103.0,
                    "received_at": quote_time.isoformat(),
                }
            },
            live_evaluation_time=quote_time,
        )
    )

    trade = result["trades"][0]
    assert trade["exit_reason"] == "Manual Target Exit"
    assert trade["manual_action_id"] == "position-target"
    assert trade["market_exit_price"] == 103.0
    assert result["open_position"] is None


def test_short_leg_target_protection_uses_the_opposite_price_direction():
    config, candles, state = _quote_backed_live_position()
    config["cases"][0]["exit_when"] = []
    state["legs"][0].update({
        "action": "Sell",
        "manual_control": {
            "quantity": 50,
            "target_price": 90.0,
            "stop_loss_price": 120.0,
            "action_id": "short-leg-target",
        },
    })
    quote_time = pd.Timestamp("2026-01-05 09:30", tz="Asia/Kolkata")

    result = asyncio.run(
        AlgoverseEngine(config).run(
            candles,
            live_position_state=state,
            live_option_quotes={
                "NSE_FO|TEST-CE": {
                    "ltp": 80.0,
                    "received_at": quote_time.isoformat(),
                }
            },
            live_evaluation_time=quote_time,
        )
    )

    trade = result["trades"][0]
    assert trade["exit_reason"] == "Manual Target Exit"
    assert trade["manual_action_id"] == "short-leg-target"
    assert trade["profit"] > 0
    assert result["open_position"] is None


def test_leg_protection_remains_active_until_its_quote_threshold_is_hit():
    config, candles, state = _quote_backed_live_position()
    config["cases"][0]["exit_when"] = []
    state["legs"][0]["manual_control"] = {
        "quantity": 25,
        "target_price": 120.0,
        "stop_loss_price": 90.0,
        "action_id": "leg-stop-25",
    }
    quote_time = pd.Timestamp("2026-01-05 09:30", tz="Asia/Kolkata")

    result = asyncio.run(
        AlgoverseEngine(config).run(
            candles,
            live_position_state=state,
            live_option_quotes={
                "NSE_FO|TEST-CE": {
                    "ltp": 100.0,
                    "received_at": quote_time.isoformat(),
                }
            },
            live_evaluation_time=quote_time,
        )
    )

    assert result["trades"] == []
    assert result["open_position"]["legs"][0]["manual_control"]["action_id"] == "leg-stop-25"


def test_live_position_exit_rejects_missing_option_quotes():
    config, candles, state = _quote_backed_live_position()

    with pytest.raises(ValueError, match="requires an actual entry and fresh quote"):
        asyncio.run(
            AlgoverseEngine(config).run(
                candles,
                live_position_state=state,
                live_option_quotes={},
                live_evaluation_time=pd.Timestamp(
                    "2026-01-05 09:30",
                    tz="Asia/Kolkata",
                ),
            )
        )


def test_explicitly_disabled_reentry_blocks_a_second_entry():
    candles = pd.DataFrame(
        {
            "open": [100, 100, 100, 100],
            "high": [101, 101, 101, 101],
            "low": [99, 99, 99, 99],
            "close": [100, 100, 100, 100],
            "volume": [10, 10, 10, 10],
        },
        index=pd.date_range("2026-01-05 09:15", periods=4, freq="5min", tz="Asia/Kolkata"),
    )
    config = {
        "instrument": "RELIANCE",
        "capital": 100_000,
        "transaction_costs": {"exchange": "NSE"},
        "risk_management": {"max_transactions_per_day": 3},
        "reentry_policy": {"enabled": False},
        "cases": [{
            "entry_when": [_time_condition(">=", "09:20")],
            "exit_when": [_time_condition(">=", "09:25")],
            "legs": [{"segment": "Equity", "action": "Buy", "lots": 1}],
        }],
    }

    result = asyncio.run(AlgoverseEngine(config).run(candles))

    assert len(result["trades"]) == 1
    assert any(
        item["reason"] == "Re-entry is disabled by the strategy policy."
        for item in result["entry_rejections"]
    )


def test_reentry_limit_resets_for_each_trading_day():
    candles = pd.DataFrame(
        {
            "open": [100] * 10,
            "high": [101] * 10,
            "low": [99] * 10,
            "close": [100] * 10,
            "volume": [10] * 10,
        },
        index=pd.to_datetime([
            "2026-01-05 09:15", "2026-01-05 09:20", "2026-01-05 09:25", "2026-01-05 09:30", "2026-01-05 09:35",
            "2026-01-06 09:15", "2026-01-06 09:20", "2026-01-06 09:25", "2026-01-06 09:30", "2026-01-06 09:35",
        ]).tz_localize("Asia/Kolkata"),
    )
    config = {
        "instrument": "RELIANCE",
        "capital": 100_000,
        "transaction_costs": {"exchange": "NSE"},
        "risk_management": {"max_transactions_per_day": 3},
        "reentry_policy": {"enabled": True, "max_reentries": 1},
        "cases": [{
            "entry_when": [_time_condition(">=", "09:20")],
            "exit_when": [_time_condition(">=", "09:25")],
            "legs": [{"segment": "Equity", "action": "Buy", "lots": 1}],
        }],
    }

    result = asyncio.run(AlgoverseEngine(config).run(candles))

    assert len(result["trades"]) == 4
    assert [trade["entry_time"][:11].strip() for trade in result["trades"]] == [
        "05 Jan 2026", "05 Jan 2026", "06 Jan 2026", "06 Jan 2026"
    ]


def test_reentry_cooldown_starts_on_a_later_candle():
    candles = pd.DataFrame(
        {
            "open": [100] * 6,
            "high": [101] * 6,
            "low": [99] * 6,
            "close": [100] * 6,
            "volume": [10] * 6,
        },
        index=pd.date_range(
            "2026-01-05 09:15",
            periods=6,
            freq="5min",
            tz="Asia/Kolkata",
        ),
    )
    config = {
        "instrument": "RELIANCE",
        "capital": 100_000,
        "transaction_costs": {"exchange": "NSE"},
        "risk_management": {"max_transactions_per_day": 3},
        "reentry_policy": {
            "enabled": True,
            "max_reentries": 1,
            "cooldown_candles": 1,
        },
        "cases": [{
            "entry_when": [_time_condition(">=", "09:20")],
            "exit_when": [_time_condition(">=", "09:25")],
            "legs": [{"segment": "Equity", "action": "Buy", "lots": 1}],
        }],
    }

    result = asyncio.run(AlgoverseEngine(config).run(candles))

    assert len(result["trades"]) == 2
    assert [trade["entry_time"] for trade in result["trades"]] == [
        "05 Jan 2026 09:20",
        "05 Jan 2026 09:35",
    ]
    assert any(
        "cooldown blocked" in item["reason"]
        for item in result["entry_rejections"]
    )


def test_legacy_re_execute_migrates_to_explicit_reentry_policy():
    migrated, warnings = migrate_strategy_config({
        "features": {
            "re_execute": True,
            "max_re_entries": 2,
        },
    })

    assert migrated["reentry_policy"] == {
        "enabled": True,
        "max_reentries": 2,
        "cooldown_candles": 0,
        "trigger": "on_any",
    }
    assert any("legacy re_execute" in warning.lower() for warning in warnings)


def test_multi_leg_position_preserves_contract_provenance_and_reconciles_pnl():
    candles = pd.DataFrame(
        {
            "open": [100, 100, 100],
            "high": [101, 101, 101],
            "low": [99, 99, 99],
            "close": [100, 100, 100],
            "volume": [10, 10, 10],
        },
        index=pd.date_range("2026-01-05 09:15", periods=3, freq="5min", tz="Asia/Kolkata"),
    )
    config = {
        "instrument": "NIFTY 50",
        "capital": 100_000,
        "risk_management": {"max_transactions_per_day": 1},
        "transaction_costs": {"brokerage_rate": 0.1},
        "cases": [{
            "entry_when": [_time_condition(">=", "09:20")],
            "exit_when": [_time_condition(">=", "09:25")],
            "legs": [
                {"segment": "Option", "action": "Buy", "option_type": "CE",
                 "strike_selection": "OTM", "lots": 1},
                {"segment": "Option", "action": "Sell", "option_type": "CE",
                 "strike_selection": "ATM", "lots": 1},
                {"segment": "Option", "action": "Sell", "option_type": "PE",
                 "strike_selection": "ATM", "lots": 1},
                {"segment": "Option", "action": "Buy", "option_type": "PE",
                 "strike_selection": "OTM", "lots": 1},
            ],
        }],
    }

    result = asyncio.run(AlgoverseEngine(config).run(candles, TwoLegDerivativeData()))

    assert len(result["trades"]) == 1
    trade = result["trades"][0]
    assert len(trade["legs"]) == 4
    assert all(leg["instrument_key"] in {"CE", "PE"} for leg in trade["legs"])
    assert all(leg["expiry"] == "2026-01-08" for leg in trade["legs"])
    assert all("entry_charges" in leg and "exit_charges" in leg for leg in trade["legs"])
    assert round(sum(float(leg["pnl"]) for leg in trade["legs"]), 2) == trade["profit"]
