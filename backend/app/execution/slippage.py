"""Deterministic per-fill slippage and adverse tick rounding."""

from __future__ import annotations

import math
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class SlippageModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["fixed_points", "percent", "spread_based"] = "fixed_points"
    value: float = Field(default=0.0, ge=0)
    min_tick: float = Field(default=0.05, gt=0)
    spread_k: float = Field(default=0.5, ge=0)
    floor_points: float = Field(default=0.0, ge=0)
    per_side: bool = True

    @model_validator(mode="after")
    def validate_finite_values(self) -> SlippageModel:
        for field in ("value", "min_tick", "spread_k", "floor_points"):
            if not math.isfinite(getattr(self, field)):
                raise ValueError(f"{field} must be finite.")
        return self


def _slippage_points(
    reference_price: float,
    quote: dict[str, Any] | None,
    model: SlippageModel,
) -> float:
    if model.mode == "fixed_points":
        amount = model.value
    elif model.mode == "percent":
        amount = reference_price * model.value / 100.0
    else:
        if quote is None or quote.get("bid") is None or quote.get("ask") is None:
            raise ValueError("spread_based slippage requires both bid and ask.")
        bid = float(quote["bid"])
        ask = float(quote["ask"])
        if not math.isfinite(bid) or not math.isfinite(ask) or bid < 0 or ask < bid:
            raise ValueError("Quote bid and ask must be finite, non-negative, and uncrossed.")
        amount = max((ask - bid) * model.spread_k, model.floor_points)
    if not model.per_side:
        amount /= 2.0
    return amount


def apply_slippage(
    side: str,
    reference_price: float,
    *,
    quote: dict[str, Any] | None = None,
    model: SlippageModel,
) -> float:
    """Apply one side of slippage; fixed_points are rupees per unit per side."""
    normalized_side = side.upper()
    if normalized_side not in {"BUY", "SELL"}:
        raise ValueError("side must be BUY or SELL.")
    reference = float(reference_price)
    if not math.isfinite(reference) or reference < 0:
        raise ValueError("reference_price must be finite and non-negative.")
    amount = _slippage_points(reference, quote, model)
    raw_fill = reference + amount if normalized_side == "BUY" else reference - amount
    if raw_fill < 0:
        raise ValueError("Sell-side slippage cannot result in a negative fill price.")
    tick = Decimal(str(model.min_tick))
    units = Decimal(str(raw_fill)) / tick
    rounding = ROUND_CEILING if normalized_side == "BUY" else ROUND_FLOOR
    return float(units.to_integral_value(rounding=rounding) * tick)


def slippage_cost(
    *,
    entry_fill: float,
    exit_fill: float,
    market_entry: float,
    market_exit: float,
    quantity: float,
) -> float:
    """Return absolute entry plus exit execution shortfall for the filled quantity."""
    values = tuple(
        float(value)
        for value in (entry_fill, exit_fill, market_entry, market_exit, quantity)
    )
    if any(not math.isfinite(value) for value in values):
        raise ValueError("Slippage inputs must be finite.")
    entry, exit_, market_in, market_out, qty = values
    if min(entry, exit_, market_in, market_out) < 0 or qty < 0:
        raise ValueError("Prices and quantity must be non-negative.")
    return round((abs(entry - market_in) + abs(exit_ - market_out)) * qty, 8)
