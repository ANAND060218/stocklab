"""Compatibility exports for historical backtest financial imports."""

from datetime import date, datetime
from typing import Any

from backend.app.analytics.performance import performance_metrics
from backend.app.costs.charges import (
    CHARGE_FIELDS,
    CHARGE_PROFILE_PATH,
    calculate_charges,
    combine_cost_bases,
    published_charge_profile,
    transaction_cost_profile,
)
from backend.app.costs.charges import (
    calculate_published_charges as _calculate_published_charges,
)
from backend.app.risk.legacy_margin_adapter import calculate_margin_requirement

CHARGE_PROFILE_METADATA = (
    "profile_name",
    "source",
    "effective_from",
    "effective_to",
)
UPSTOX_CHARGE_PROFILE_PATH = CHARGE_PROFILE_PATH


def calculate_published_charges(
    turnover: float,
    *,
    side: str,
    trade_date: date | datetime | str,
    segment: str,
    strategy_type: str,
    exchange: str | None,
    order_count: int = 1,
    include_demat_charge: bool = True,
    is_options_exercise: bool = False,
    allow_unconfigured: bool = False,
    strict_reference_data: bool = False,
) -> dict[str, Any]:
    """Keep legacy callers' nullable UNCONFIGURED result while routing centrally."""
    return _calculate_published_charges(
        turnover,
        side=side,
        trade_date=trade_date,
        segment=segment,
        strategy_type=strategy_type,
        exchange=exchange,
        order_count=order_count,
        include_demat_charge=include_demat_charge,
        is_options_exercise=is_options_exercise,
        allow_unconfigured=allow_unconfigured,
        strict_reference_data=strict_reference_data,
    )


__all__ = [
    "CHARGE_FIELDS",
    "CHARGE_PROFILE_METADATA",
    "UPSTOX_CHARGE_PROFILE_PATH",
    "calculate_charges",
    "calculate_margin_requirement",
    "calculate_published_charges",
    "combine_cost_bases",
    "performance_metrics",
    "published_charge_profile",
    "transaction_cost_profile",
]
