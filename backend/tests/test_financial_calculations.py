import asyncio
from datetime import date

import pandas as pd
import pytest

import algoverse_unified_engine as engine_module
from algoverse_unified_engine import AlgoverseEngine
from backend.app.backtest.financial import (
    calculate_charges,
    calculate_margin_requirement,
    calculate_published_charges,
    combine_cost_bases,
    performance_metrics,
    transaction_cost_profile,
)
from backend.app.costs.charges import ChargeConfigurationError


@pytest.mark.parametrize(
    ("segment", "exchange", "trade_date", "side", "expected_exchange", "expected_stt"),
    [
        ("Option", "NSE", date(2026, 2, 28), "BUY", 35.03, 0.0),
        ("Option", "NSE", date(2026, 2, 28), "SELL", 35.03, 100.0),
        ("Option", "NSE", date(2026, 3, 1), "SELL", 35.53, 100.0),
        ("Option", "NSE", date(2026, 4, 1), "SELL", 35.53, 150.0),
        ("Option", "BSE", date(2026, 2, 28), "BUY", 32.5, 0.0),
        ("Option", "BSE", date(2026, 4, 1), "SELL", 32.5, 150.0),
        ("Futures", "NSE", date(2026, 2, 28), "BUY", 1.73, 0.0),
        ("Futures", "NSE", date(2026, 2, 28), "SELL", 1.73, 20.0),
        ("Futures", "NSE", date(2026, 3, 1), "SELL", 1.83, 20.0),
        ("Futures", "NSE", date(2026, 4, 1), "SELL", 1.83, 50.0),
        ("Futures", "BSE", date(2026, 2, 28), "BUY", 0.0, 0.0),
        ("Futures", "BSE", date(2026, 4, 1), "SELL", 0.0, 50.0),
    ],
)
def test_published_option_and_future_fee_periods(
    segment, exchange, trade_date, side, expected_exchange, expected_stt
):
    result = calculate_published_charges(
        100_000,
        side=side,
        trade_date=trade_date,
        segment=segment,
        strategy_type="intraday",
        exchange=exchange,
    )
    assert result["exchange_transaction"] == expected_exchange
    assert result["stt"] == expected_stt
    assert result["cost_basis"] == "UNVERIFIED"
    assert result["data_verification"] == "UNVERIFIED"
    assert result["source_url"] == "https://upstox.com/brokerage-charges/"
    assert result["copied_date"] == "2026-11-14"


def test_published_fee_fixtures_calculate_gst_and_totals_from_source_rates():
    option_buy = calculate_published_charges(
        100_000,
        side="BUY",
        trade_date=date(2026, 4, 1),
        segment="Option",
        strategy_type="intraday",
        exchange="NSE",
    )
    option_sell = calculate_published_charges(
        100_000,
        side="SELL",
        trade_date=date(2026, 4, 1),
        segment="Option",
        strategy_type="intraday",
        exchange="NSE",
    )
    futures_buy = calculate_published_charges(
        100_000,
        side="BUY",
        trade_date=date(2026, 4, 1),
        segment="Futures",
        strategy_type="intraday",
        exchange="NSE",
    )
    futures_sell = calculate_published_charges(
        100_000,
        side="SELL",
        trade_date=date(2026, 4, 1),
        segment="Futures",
        strategy_type="intraday",
        exchange="NSE",
    )

    assert option_buy["gst"] == 9.995418
    assert option_buy["total"] == 68.63
    assert option_sell["total"] == 215.63
    assert futures_buy["gst"] == 3.929418
    assert futures_buy["total"] == 27.86
    assert futures_sell["total"] == 75.86


def test_earliest_rates_are_approximated_and_unknown_exchange_rates_block_exact_basis():
    old_rate = calculate_published_charges(
        100_000,
        side="SELL",
        trade_date=date(2024, 9, 30),
        segment="Futures",
        strategy_type="intraday",
        exchange="NSE",
    )
    bse_equity = calculate_published_charges(
        100_000,
        side="SELL",
        trade_date=date(2026, 4, 1),
        segment="Equity",
        strategy_type="delivery",
        exchange="BSE",
        allow_unconfigured=True,
    )

    assert old_rate["cost_basis"] == "UNVERIFIED"
    assert any("verification" in warning for warning in old_rate["warnings"])
    assert old_rate["stt"] == 20
    assert bse_equity["cost_basis"] == "UNCONFIGURED"
    assert "exchange_transaction" in bse_equity["unconfigured_components"]
    assert bse_equity["warnings"]
    assert combine_cost_bases([
        "EXACT_DATED_RATES",
        "APPROXIMATED_WITH_CURRENT_RATES",
    ]) == "APPROXIMATED_WITH_CURRENT_RATES"
    assert combine_cost_bases(["EXACT_DATED_RATES", "UNVERIFIED"]) == "UNVERIFIED"
    assert combine_cost_bases(["EXACT_DATED_RATES", "UNCONFIGURED"]) == "UNCONFIGURED"


def test_published_fee_schedule_uses_latest_known_rates_after_copy_date():
    option_result = calculate_published_charges(
        100_000,
        side="SELL",
        trade_date=date(2026, 11, 15),
        segment="Option",
        strategy_type="intraday",
        exchange="NSE",
    )
    futures_result = calculate_published_charges(
        100_000,
        side="SELL",
        trade_date=date(2026, 11, 15),
        segment="Futures",
        strategy_type="intraday",
        exchange="NSE",
    )

    for result in (option_result, futures_result):
        assert result["cost_basis"] == "UNVERIFIED"
        assert result["unconfigured_components"] == []
        assert any("latest known" in warning for warning in result["warnings"])
        assert result["source_url"] == "https://upstox.com/brokerage-charges/"
        assert result["copied_date"] == "2026-11-14"
    assert option_result["exchange_transaction"] == 35.53
    assert option_result["stt"] == 150
    assert option_result["total"] == 215.63
    assert futures_result["exchange_transaction"] == 1.83
    assert futures_result["stt"] == 50
    assert futures_result["total"] == 75.86


def test_post_copy_date_does_not_hide_genuinely_unconfigured_rates():
    result = calculate_published_charges(
        100_000,
        side="SELL",
        trade_date=date(2026, 11, 15),
        segment="Equity",
        strategy_type="delivery",
        exchange="BSE",
        allow_unconfigured=True,
    )
    assert result["cost_basis"] == "UNCONFIGURED"
    assert "exchange_transaction" in result["unconfigured_components"]
    assert "rates_after_source_copy_date" not in result["unconfigured_components"]


def test_charges_apply_side_specific_tax_rules():
    config = {
        "brokerage_rate": 0.1,
        "exchange_transaction_rate": 0.05,
        "gst_rate": 18.0,
        "stt_rate": 0.025,
        "sebi_rate": 0.001,
        "stamp_duty_rate": 0.015,
        "ipft_rate": 0.002,
        "other_rate": 0.01,
    }
    buy = calculate_charges(100_000, side="BUY", config=config)
    sell = calculate_charges(100_000, side="SELL", config=config)

    assert buy["stt"] == 0
    assert buy["stamp_duty"] == 15
    assert sell["stt"] == 25
    assert sell["stamp_duty"] == 0
    assert buy["ipft"] == 2
    assert buy["gst"] == 27.36
    assert sell["gst"] == 27.36
    assert buy["total"] == 205.36
    assert sell["total"] == 215.36


def test_margin_requires_explicit_configuration_for_short_and_futures():
    result = calculate_margin_requirement([
        {"action": "Sell", "segment": "Option", "lots": 1, "qty": 50, "entry_market_price": 100},
        {"action": "Buy", "segment": "Option", "lots": 1, "qty": 50, "entry_market_price": 50},
    ])
    assert result["required"] == 2500
    assert result["status"] == "approximate"
    assert result["unconfigured_legs"] == ["leg[0] option SELL"]

    configured = calculate_margin_requirement(
        [{"action": "Sell", "segment": "Futures", "lots": 1, "qty": 50, "entry_market_price": 100}],
        spot=100,
        config={"margin_percent": 20},
    )
    assert configured["required"] == 1000
    assert configured["status"] == "configured"


def test_performance_metrics_use_net_trade_profits_and_equity_curve():
    metrics = performance_metrics([100, -50, 25], [1000, 1100, 1050, 1075], 1000)
    assert metrics["gross_profit"] == 125
    assert metrics["gross_loss"] == 50
    assert metrics["profit_factor"] == 2.5
    assert metrics["expectancy"] == 25
    assert metrics["max_drawdown"] == 50
    assert round(metrics["win_rate_pct"], 2) == 66.67
    assert metrics["average_win"] == 62.5
    assert metrics["average_loss"] == 50
    assert metrics["risk_reward_ratio"] == 1.25
    # Returns are 10%, -4.54545%, and 2.38095%; sample SD and sqrt(252) annualize to 5.69881.
    assert metrics["sharpe_ratio"] == pytest.approx(5.698810795806862)


def test_cost_profile_flags_zero_incomplete_and_stale_rates():
    zero_cost = transaction_cost_profile({}, as_of=date(2026, 11, 14))
    assert zero_cost["status"] == "zero_cost"
    assert zero_cost["cost_basis"] == "UNCONFIGURED"
    assert zero_cost["warnings"]

    incomplete = transaction_cost_profile(
        {"brokerage_rate": 0.1},
        as_of=date(2026, 11, 14),
    )
    assert incomplete["status"] == "incomplete"
    assert incomplete["missing_rate_fields"]

    stale = transaction_cost_profile(
        {
            "profile_name": "Test",
            "source": "Test schedule",
            "effective_from": "2026-01-01",
            "effective_to": "2026-01-31",
            **{field: 0.1 for field in (
                "brokerage_rate",
                "exchange_transaction_rate",
                "gst_rate",
                "stt_rate",
                "sebi_rate",
                "stamp_duty_rate",
                "ipft_rate",
                "other_rate",
            )},
        },
        as_of=date(2026, 11, 14),
    )
    assert stale["status"] == "stale"
    assert any("stale" in warning for warning in stale["warnings"])


def test_performance_metrics_use_daily_returns_and_trade_durations():
    metrics = performance_metrics(
        [100, -50, 25],
        [1000, 1100, 1050, 1075],
        1000,
        daily_equity=[1000, 1100, 1045],
        trade_durations_seconds=[120, 480],
    )
    assert metrics["return_frequency"] == "daily"
    assert metrics["average_trade_duration_seconds"] == 300
    assert metrics["trade_duration_count"] == 2
    assert metrics["drawdown_basis"] == "mark_to_market_equity"
    assert round(metrics["sharpe_ratio"], 2) == 3.74
    assert round(metrics["sortino_ratio"], 2) == 11.22


def test_engine_persists_configured_charges_separately_from_gross_profit():
    candles = pd.DataFrame(
        {
            "open": [100, 100, 110],
            "high": [101, 101, 111],
            "low": [99, 99, 109],
            "close": [100, 100, 110],
            "volume": [10, 10, 10],
        },
        index=pd.date_range("2026-01-05 09:15", periods=3, freq="5min", tz="Asia/Kolkata"),
    )
    config = {
        "instrument": "RELIANCE",
        "capital": 100_000,
        "pricing_mode": "historical",
        "transaction_costs": {"brokerage_rate": 1.0, "exchange": "NSE"},
        "cases": [{
            "entry_when": [{"lhs": "Time", "op": ">=", "rhs_value": "09:20"}],
            "exit_when": [{"lhs": "Time", "op": ">=", "rhs_value": "09:25"}],
            "legs": [{"segment": "Equity", "action": "Buy", "lots": 1}],
        }],
    }

    result = asyncio.run(AlgoverseEngine(config).run(candles))
    assert len(result["trades"]) == 1
    trade = result["trades"][0]
    assert trade["gross_profit"] > trade["profit"]
    assert trade["transaction_costs"] > 0
    assert result["transaction_costs_included"] is True
    assert result["transaction_cost_profile"]["status"] == "unverified"
    assert result["transaction_cost_profile"]["profile_id"] == "upstox_public_schedule"
    assert result["data_verification"] == "UNVERIFIED"
    assert trade["duration_seconds"] == 300
    assert trade["data_verification"] == "UNVERIFIED"
    leg = trade["legs"][0]
    assert leg["entry_fill"]["fill_price"] == 100.05
    assert leg["exit_fill"]["fill_price"] == 109.95
    # BUY entry and SELL exit each pay ₹0.05 per share; the charge bases use those fills.
    expected_entry = calculate_published_charges(
        leg["entry_fill"]["fill_price"] * leg["qty"],
        side="BUY",
        trade_date=date(2026, 1, 5),
        segment="Equity",
        strategy_type="intraday",
        exchange="NSE",
    )["total"]
    expected_exit = calculate_published_charges(
        leg["exit_fill"]["fill_price"] * leg["qty"],
        side="SELL",
        trade_date=date(2026, 1, 5),
        segment="Equity",
        strategy_type="intraday",
        exchange="NSE",
    )["total"]
    assert leg["entry_charges"] == expected_entry
    assert leg["exit_charges"] == expected_exit
    assert trade["slippage_cost"] == pytest.approx(0.1)
    assert trade["profit"] == pytest.approx(
        trade["gross_profit"] - trade["slippage_cost"] - trade["transaction_costs"]
    )
    assert leg["entry_fill"]["fill_price_provenance"] == "CONFIGURED_MODEL"
    assert leg["exit_fill"]["market_price_provenance"] == "ACTUAL_HISTORICAL"


def test_D12_engine_does_not_turn_unconfigured_charges_into_zero(monkeypatch):
    candles = pd.DataFrame(
        {
            "open": [100, 100, 110],
            "high": [101, 101, 111],
            "low": [99, 99, 109],
            "close": [100, 100, 110],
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
        "instrument": "RELIANCE",
        "capital": 100_000,
        "pricing_mode": "historical",
        "transaction_costs": {"exchange": "NSE"},
        "cases": [{
            "entry_when": [{"lhs": "Time", "op": ">=", "rhs_value": "09:20"}],
            "exit_when": [{"lhs": "Time", "op": ">=", "rhs_value": "09:25"}],
            "legs": [{"segment": "Equity", "action": "Buy", "lots": 1}],
        }],
    }

    monkeypatch.setattr(
        engine_module,
        "calculate_published_charges",
        lambda *args, **kwargs: {
            "total": None,
            "unconfigured_components": ["exchange_transaction"],
        },
    )

    with pytest.raises(ChargeConfigurationError, match="exchange_transaction"):
        asyncio.run(AlgoverseEngine(config).run(candles))


def test_engine_applies_dated_costs_and_price_provenance():
    candles = pd.DataFrame(
        {
            "open": [100, 100, 110],
            "high": [101, 101, 111],
            "low": [99, 99, 109],
            "close": [100, 100, 110],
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
        "instrument": "RELIANCE",
        "capital": 100_000,
        "pricing_mode": "historical",
        "transaction_costs": {"exchange": "NSE"},
        "cases": [{
            "entry_when": [{"lhs": "Time", "op": ">=", "rhs_value": "09:20"}],
            "exit_when": [{"lhs": "Time", "op": ">=", "rhs_value": "09:25"}],
            "legs": [{"segment": "Equity", "action": "Buy", "lots": 1}],
        }],
    }

    result = asyncio.run(AlgoverseEngine(config).run(candles))

    assert result["transaction_cost_profile"]["status"] == "unverified"
    assert result["transaction_costs_included"] is True
    assert result["cost_basis"] == "UNVERIFIED"
    assert result["transaction_costs_total"] > 0
    assert result["price_provenance"] == "ACTUAL_HISTORICAL"
    trade = result["trades"][0]
    assert trade["price_provenance"] == "ACTUAL_HISTORICAL"
    assert trade["legs"][0]["entry_fill"]["fill_price_provenance"] == "CONFIGURED_MODEL"
