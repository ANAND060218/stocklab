"""Canonical analytics calculations and report contracts."""

from .calendar_stats import (
    compare_benchmark,
    day_of_week_stats,
    instrument_breakdown,
    monthly_stats,
    rolling_twenty_day_metrics,
    trade_type_breakdown,
)
from .equity import EquityCurve, EquityPoint, build_mtm_equity, drawdown_series
from .performance import (
    calculate_trade_stats,
    daily_performance_metrics,
    mae_mfe_summary,
    performance_metrics,
    trade_mae_mfe,
)
from .report import build_analytics_report
from .robustness import (
    analytics_warnings,
    monte_carlo,
    parameter_sensitivity,
    stress_run,
    walk_forward,
)
from .schema import AnalyticsReport, analytics_report_json_schema
from .trades import ReconciliationError, normalize_trade_ledger

__all__ = [
    "AnalyticsReport",
    "EquityCurve",
    "EquityPoint",
    "ReconciliationError",
    "analytics_report_json_schema",
    "analytics_warnings",
    "build_analytics_report",
    "build_mtm_equity",
    "calculate_trade_stats",
    "compare_benchmark",
    "daily_performance_metrics",
    "day_of_week_stats",
    "drawdown_series",
    "instrument_breakdown",
    "mae_mfe_summary",
    "monte_carlo",
    "monthly_stats",
    "normalize_trade_ledger",
    "parameter_sensitivity",
    "performance_metrics",
    "rolling_twenty_day_metrics",
    "stress_run",
    "trade_mae_mfe",
    "trade_type_breakdown",
    "walk_forward",
]
