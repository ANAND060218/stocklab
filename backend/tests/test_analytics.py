from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from backend.app.analytics.calendar_stats import (
    compare_benchmark,
    day_of_week_stats,
    instrument_breakdown,
    monthly_stats,
    rolling_twenty_day_metrics,
    trade_type_breakdown,
)
from backend.app.analytics.equity import build_mtm_equity, drawdown_series
from backend.app.analytics.performance import (
    calculate_trade_stats,
    daily_performance_metrics,
    mae_mfe_summary,
    trade_mae_mfe,
)
from backend.app.analytics.report import build_analytics_report
from backend.app.analytics.robustness import (
    analytics_warnings,
    monte_carlo,
    parameter_sensitivity,
    stress_run,
    walk_forward,
)
from backend.app.analytics.schema import analytics_report_json_schema
from backend.app.analytics.trades import ReconciliationError, normalize_trade_ledger


def test_D02_drawdown_uses_time_local_peak():
    # The 90 mark is 30 below its then-peak of 120 (25%), not below a future peak.
    result = drawdown_series([100, 120, 110, 90, 130, 125, 130])

    assert result.points[3].drawdown_amount == 30
    assert result.points[3].drawdown_pct == pytest.approx(25.0)
    assert result.max_drawdown_amount == 30
    assert result.max_drawdown_pct == pytest.approx(25.0)
    assert result.drawdown_periods == 2
    assert result.longest_duration_points == 3
    assert result.unrecovered is False


def test_D50_daily_mtm_sharpe_and_drawdown_basis():
    start = datetime(2026, 1, 1, tzinfo=UTC)
    equity = [1000, 1010, 1005, 1020, 990, 995, 1025, 1020, 1030, 1028]
    marks = [
        (start + timedelta(days=index), value - 1000, 0)
        for index, value in enumerate(equity)
    ]
    curve = build_mtm_equity(1000, marks)
    report = daily_performance_metrics(curve.daily, risk_free_rate=0.0)

    # 9 daily returns: sample SD is 0.0165028541665; Sharpe = mean/SD*sqrt(252).
    assert report["sharpe_ratio"] == pytest.approx(3.0726553502250167)
    # Downside RMS is 0.0100946908372; Sortino = mean/downside RMS*sqrt(252).
    assert report["sortino_ratio"] == pytest.approx(5.023193277189122)
    assert report["cagr"] == pytest.approx((1028 / 1000) ** (365 / 9) - 1)
    assert report["max_drawdown_amount"] == 30
    assert report["max_drawdown_pct"] == pytest.approx(30 / 1020 * 100)
    assert report["longest_duration"] == timedelta(days=3)
    assert report["drawdown_basis"] == "mark_to_market_equity"
    assert report["risk_free_rate"] == 0.0


def test_mtm_equity_uses_realized_and_unrealized_and_calendar_forward_fill():
    start = datetime(2026, 1, 5, 10, tzinfo=UTC)
    marks = [
        (start, 10, 5),
        (start + timedelta(days=2), 20, -5),
        (start + timedelta(days=3), 25, 0),
    ]
    curve = build_mtm_equity(
        1000,
        marks,
        trading_days=[
            date(2026, 1, 5),
            date(2026, 1, 6),
            date(2026, 1, 7),
            date(2026, 1, 8),
        ],
    )

    assert [point.equity for point in curve.bars] == [1015, 1015, 1025]
    assert [point.equity for point in curve.daily] == [1015, 1015, 1015, 1025]
    assert [point.equity for point in curve.realized_only] == [1010, 1010, 1020, 1025]


def test_performance_metrics_keep_undefined_values_null_and_infinite_flag():
    no_trades = calculate_trade_stats([])
    profitable_only = calculate_trade_stats([{"net_pnl": 5}, {"net_pnl": 2}])
    insufficient = daily_performance_metrics([100, 110])

    assert no_trades["win_rate_pct"] is None
    assert no_trades["expectancy"] is None
    assert no_trades["profit_factor"] is None
    assert profitable_only["profit_factor"] is None
    assert profitable_only["profit_factor_infinite"] is True
    assert insufficient["sharpe_ratio"] is None
    assert insufficient["sortino_ratio"] is None
    assert insufficient["cagr"] is None
    assert insufficient["calmar_ratio"] is None


def test_trade_stats_treat_zero_pnl_as_neutral_and_exposure_is_explicit():
    stats = calculate_trade_stats(
        [
            {"net_pnl": 10, "risk_per_trade": 5, "duration_seconds": 60},
            {"net_pnl": 0, "risk_per_trade": 5, "duration_seconds": 120},
            {"net_pnl": 20, "risk_per_trade": 10, "duration_seconds": 180},
            {"net_pnl": -5, "risk_per_trade": 5, "duration_seconds": 60},
            {"net_pnl": -10, "risk_per_trade": 10, "duration_seconds": 60},
            {"net_pnl": 0, "risk_per_trade": 5, "duration_seconds": 60},
            {"net_pnl": -15, "risk_per_trade": 15, "duration_seconds": 60},
        ],
        total_period_seconds=1200,
    )

    assert stats["max_consecutive_wins"] == 2
    assert stats["max_consecutive_losses"] == 3
    assert stats["expectancy_R"] == pytest.approx(1 / 7)
    assert stats["average_duration_seconds"] == pytest.approx(600 / 7)
    assert stats["exposure_time_pct"] == pytest.approx(50.0)
    assert stats["sqn"] is not None


def test_mae_mfe_and_winning_trade_stop_placement_diagnostics():
    result = trade_mae_mfe([-1, 2, -3, 4], risk_per_trade=2)
    summary = mae_mfe_summary(
        [
            {"net_pnl": 5, "price_path": [-3, 2]},
            {"net_pnl": 2, "price_path": [-1, 4]},
            {"net_pnl": -1, "price_path": [-2, 1]},
        ],
        stop_threshold=2,
    )

    assert result["mae"] == 3
    assert result["mfe"] == 4
    assert result["mae_R"] == 1.5
    assert result["mfe_R"] == 2
    assert summary["winning_trades"] == 2
    assert summary["wins_exceeding_stop_threshold_pct"] == 50.0


def test_D14_undefined_metrics_and_calendar_keys():
    trades = [
        {"exit_time": datetime(2025, 1, 3, tzinfo=UTC), "net_pnl": 10},
        {"exit_time": datetime(2026, 1, 3, tzinfo=UTC), "net_pnl": -5},
    ]
    monthly = monthly_stats(trades)
    weekdays = day_of_week_stats(trades)
    types = trade_type_breakdown(
        [
            {"net_pnl": 2, "trade_type": "spread", "legs": [{"type": "CE"}, {"type": "PE"}]},
            {"net_pnl": 3, "trade_type": "spread", "legs": [{"type": "CE"}]},
        ]
    )

    assert set(monthly["year_month"]) == {(2025, 1), (2026, 1)}
    assert monthly["year_month"][(2025, 1)]["pnl"] == 10
    assert monthly["year_month"][(2026, 1)]["pnl"] == -5
    assert monthly["matrix"][2025][2] is None
    assert set(weekdays) == {0, 1, 2, 3, 4}
    assert weekdays[0]["trade_count"] == 0
    assert weekdays[0]["win_rate_pct"] is None
    assert types["trades"]["spread"]["count"] == 2
    assert types["trades"]["spread"]["denominator"] == 2
    assert types["legs"]["CE"]["count"] == 2
    assert types["legs"]["CE"]["denominator"] == 3
    assert instrument_breakdown(
        [{"instrument": "NIFTY", "net_pnl": 5}]
    )["NIFTY"]["pnl"] == 5
    rolling = rolling_twenty_day_metrics([100 + value + value % 3 for value in range(20)])
    assert len(rolling) == 1
    assert rolling[0]["sharpe_ratio"] is not None


def test_benchmark_comparison_is_null_when_returns_are_insufficient():
    assert compare_benchmark([100, 101], [100, 102])["beta"] is None
    sufficient = compare_benchmark([100, 110, 100, 120], [100, 105, 95, 115])
    assert sufficient["beta"] is not None
    assert sufficient["alpha"] is not None


def test_trade_ledger_reconciles_and_raises_on_mismatch():
    normalized = normalize_trade_ledger(
        {"gross_pnl": 100, "slippage": 2, "charges": 3, "net_pnl": 95}
    )
    assert normalized["net_pnl"] == 95
    assert normalize_trade_ledger(
        {"gross_pnl": 100, "slippage": 2, "charges": 3}
    )["net_pnl"] == 95

    with pytest.raises(ReconciliationError):
        normalize_trade_ledger(
            {"gross_pnl": 100, "slippage": 2, "charges": 3, "net_pnl": 96}
        )


def test_robustness_runs_are_deterministic_and_use_injected_runner():
    first = monte_carlo(
        [10, -5, 3], n=100, seed=7, initial_equity=100, ruin_threshold=90
    )
    second = monte_carlo(
        [10, -5, 3], n=100, seed=7, initial_equity=100, ruin_threshold=90
    )
    windows = walk_forward(
        lambda values, config: {"sum": sum(values) + config["offset"]},
        list(range(10)),
        {"offset": 1},
        splits=[(0, 4, 4, 6), (0, 6, 6, 8)],
        mode="anchored",
    )
    sensitivity = parameter_sensitivity(
        lambda config: {"sharpe_ratio": config["x"]},
        {},
        {"x": [1, 2.5, 3]},
    )

    assert first == second
    assert set(first["final_equity_percentiles"]) == {5, 50, 95}
    assert first["probability_of_ruin"] is not None
    assert windows[0]["in_sample"]["sum"] == 7
    assert windows[0]["out_of_sample"]["sum"] == 10
    assert sensitivity["plateau_score"] == 1.0


def test_stress_run_scales_inputs_without_mutating_config_and_warns_on_concentration():
    config = {
        "transaction_costs": {"brokerage_rate": 0.1},
        "slippage": {"mode": "fixed_points", "value": 0.2, "min_tick": 0.05},
    }
    stressed = stress_run(
        lambda candidate: {
            "brokerage_rate": candidate["transaction_costs"]["brokerage_rate"],
            "slippage": candidate["slippage"]["value"],
        },
        config,
    )
    warning_list = analytics_warnings(
        [
            {
                "exit_time": datetime(2026, 1, index + 1, tzinfo=UTC),
                "net_pnl": 10,
            }
            for index in range(3)
        ],
        data_quality={"data_verification": "UNVERIFIED"},
    )

    assert stressed["metrics"] == pytest.approx(
        {"brokerage_rate": 0.15, "slippage": 0.3}
    )
    assert config["transaction_costs"]["brokerage_rate"] == 0.1
    assert config["slippage"]["value"] == 0.2
    assert {warning["code"] for warning in warning_list} == {
        "LOW_TRADE_COUNT",
        "TOP_TRADE_DEPENDENCE",
        "SINGLE_MONTH_DEPENDENCE",
        "DATA_UNVERIFIED",
    }


def test_report_has_nullable_sections_and_exportable_json_schema():
    report = build_analytics_report(
        {
            "data_quality": {
                "price_provenance": ["UPSTOX"],
                "synthetic_fraction": 0.25,
                "cost_basis": "CONFIGURED",
                "data_verification": "UNVERIFIED",
            }
        }
    )
    schema = analytics_report_json_schema()

    assert report["equity"] is None
    assert report["data_quality"]["price_provenance"] == ["UPSTOX"]
    assert report["data_quality"]["synthetic_fraction"] == 0.25
    assert report["data_quality"]["data_verification"] == "UNVERIFIED"
    assert report["definitions"]
    assert schema["type"] == "object"
    assert "data_quality" in schema["properties"]
