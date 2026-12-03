"""Typed analytics report assembly."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .schema import AnalyticsReport, DataQuality

METRIC_DEFINITIONS: dict[str, str] = {
    "equity": "Initial capital + cumulative realized P&L + current unrealized P&L.",
    "realized_only_equity": "Initial capital + cumulative realized P&L.",
    "sharpe_ratio": (
        "Mean daily MTM return above rf/252 divided by sample standard deviation "
        "(ddof=1), multiplied by sqrt(252)."
    ),
    "sortino_ratio": (
        "Mean daily MTM return above rf/252 divided by downside RMS relative to "
        "the same daily target, multiplied by sqrt(252)."
    ),
    "cagr": "Ending equity / starting equity, annualized over elapsed calendar days.",
    "max_drawdown_amount": "Largest peak-to-trough equity decline in currency units.",
    "max_drawdown_pct": (
        "Largest peak-to-trough decline divided by the peak at that point, as percent."
    ),
    "profit_factor": "Gross winning P&L divided by absolute gross losing P&L.",
    "expectancy": "Arithmetic mean net P&L per closed trade.",
    "expectancy_R": "Arithmetic mean net P&L divided by each trade's known initial risk.",
    "mae": "Largest adverse excursion: absolute value of the lowest mark-to-market P&L.",
    "mfe": "Largest favorable excursion: highest mark-to-market P&L.",
    "beta": "Sample covariance of strategy and benchmark returns divided by benchmark variance.",
    "alpha": "Annualized mean strategy return unexplained by benchmark beta and risk-free return.",
}


def build_analytics_report(inputs: Mapping[str, Any]) -> AnalyticsReport:
    """Assemble known sections without inventing missing metrics or provenance."""
    incoming_quality = inputs.get("data_quality")
    if incoming_quality is not None and not isinstance(incoming_quality, Mapping):
        raise TypeError("data_quality must be a mapping when supplied.")
    source_quality = incoming_quality or {}
    data_quality: DataQuality = {
        "price_provenance": source_quality.get("price_provenance"),
        "synthetic_fraction": source_quality.get("synthetic_fraction"),
        "cost_basis": source_quality.get("cost_basis"),
        "data_verification": source_quality.get("data_verification"),
    }
    return {
        "schema_version": 1,
        "equity": _optional_mapping(inputs.get("equity"), "equity"),
        "realized_only_equity": _optional_mapping(
            inputs.get("realized_only_equity"), "realized_only_equity"
        ),
        "performance": _optional_mapping(inputs.get("performance"), "performance"),
        "trade_statistics": _optional_mapping(
            inputs.get("trade_statistics"), "trade_statistics"
        ),
        "calendar_stats": _optional_mapping(
            inputs.get("calendar_stats"), "calendar_stats"
        ),
        "robustness": _optional_mapping(inputs.get("robustness"), "robustness"),
        "data_quality": data_quality,
        "warnings": _optional_warning_list(inputs.get("warnings")),
        "definitions": dict(METRIC_DEFINITIONS),
    }


def _optional_mapping(value: Any, name: str) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise TypeError(f"{name} must be a mapping when supplied.")
    return dict(value)


def _optional_warning_list(value: Any) -> list[dict[str, Any]] | None:
    if value is None:
        return None
    if not isinstance(value, list) or any(not isinstance(item, Mapping) for item in value):
        raise TypeError("warnings must be a list of mappings when supplied.")
    return [dict(item) for item in value]
