"""
RiskCalculator Component.

Computes:
- Maximum possible loss and profit (defined vs undefined risk).
- Position-level risk and Risk-to-Reward ratio.
- Portfolio-level exposure and net exposure.
- Daily realized and unrealized P&L tracking.
- Maximum drawdown and exposure limit tracking.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Any

from .models import (
    PortfolioRiskMetrics,
    PositionRiskMetrics,
)


@dataclass(frozen=True)
class PayoffExtremes:
    max_profit: float | None
    max_loss: float | None
    is_defined_risk: bool
    breakevens: tuple[float, ...]
    payoff_at_breakpoints: dict[float, float]

    def __iter__(self):
        yield self.max_profit
        yield self.max_loss
        yield self.is_defined_risk

    def __getitem__(self, index: int):
        return (self.max_profit, self.max_loss, self.is_defined_risk)[index]


def _payoff_at_price(legs: Sequence[dict[str, Any]], terminal_spot: float) -> float:
    if not math.isfinite(terminal_spot) or terminal_spot < 0:
        raise ValueError("terminal_spot must be finite and non-negative")
    total = 0.0
    for index, leg in enumerate(legs):
        side = str(leg.get("action", leg.get("side", "BUY"))).upper()
        if side not in {"BUY", "LONG", "SELL", "SHORT"}:
            raise ValueError(f"Unsupported side on payoff leg {index}: {side}")
        is_buy = side in {"BUY", "LONG"}
        quantity = abs(float(leg.get("quantity", leg.get("qty", 1))))
        entry = float(
            leg.get(
                "entry_fill_price",
                leg.get("entry_price", leg.get("entry_premium", leg.get("price", 0))),
            )
        )
        if not math.isfinite(quantity) or quantity <= 0:
            raise ValueError(f"Payoff leg {index} quantity must be positive and finite")
        if not math.isfinite(entry) or entry < 0:
            raise ValueError(f"Payoff leg {index} entry price must be non-negative and finite")
        option_type = str(leg.get("option_type", "")).upper()
        if option_type in {"CE", "CALL"} or (
            not option_type and str(leg.get("instrument_type", "")).lower() == "option"
        ):
            strike = float(leg.get("strike", float("nan")))
            if not math.isfinite(strike) or strike < 0:
                raise ValueError(f"Payoff leg {index} requires a finite non-negative strike")
            intrinsic = max(0.0, terminal_spot - strike)
        elif option_type in {"PE", "PUT"}:
            strike = float(leg.get("strike", float("nan")))
            if not math.isfinite(strike) or strike < 0:
                raise ValueError(f"Payoff leg {index} requires a finite non-negative strike")
            intrinsic = max(0.0, strike - terminal_spot)
        elif option_type:
            raise ValueError(f"Payoff leg {index} has unsupported option_type")
        else:
            intrinsic = terminal_spot
        total += ((intrinsic - entry) if is_buy else (entry - intrinsic)) * quantity
    return total


class RiskCalculator:
    """Unified Risk & Exposure Computation Engine."""

    @staticmethod
    def calculate_position_risk(
        *,
        position_id: str,
        symbol: str,
        side: str,  # "BUY", "SELL", "LONG", "SHORT"
        quantity: float,
        entry_price: float,
        current_price: float,
        instrument_type: str = "equity",  # "equity", "futures", "option"
        option_type: str | None = None,  # "CE", "PE"
        strike: float | None = None,
        stop_loss: float | None = None,
        take_profit: float | None = None,
    ) -> PositionRiskMetrics:
        """
        Calculate maximum possible loss, maximum possible profit, notional exposure,
        and current P&L for a single instrument or option leg.
        """
        side_norm = side.upper()
        if side_norm not in {"BUY", "LONG", "SELL", "SHORT"}:
            raise ValueError(f"Unsupported position side: {side}")
        is_long = side_norm in {"BUY", "LONG"}
        qty = abs(float(quantity))
        if not math.isfinite(qty) or qty <= 0:
            raise ValueError("quantity must be finite and greater than zero")
        if not math.isfinite(entry_price) or entry_price < 0:
            raise ValueError("entry_price must be finite and non-negative")
        if not math.isfinite(current_price) or current_price < 0:
            raise ValueError("current_price must be finite and non-negative")
        inst_type = instrument_type.lower()
        if inst_type not in {"equity", "future", "futures", "option"}:
            raise ValueError(f"Unsupported instrument type: {instrument_type}")
        notional_exposure = entry_price * qty

        # 1. Calculate Current Unrealized PnL
        if is_long:
            unrealized_pnl = (current_price - entry_price) * qty
        else:
            unrealized_pnl = (entry_price - current_price) * qty

        # 2. Maximum Possible Loss & Profit Calculations
        max_possible_loss: float | None
        max_possible_profit: float | None
        if inst_type == "option":
            opt_type = (option_type or "").upper()
            if opt_type not in {"CE", "CALL", "PE", "PUT"}:
                raise ValueError("option_type must be CE/CALL or PE/PUT for options")
            if strike is None or not math.isfinite(strike) or strike < 0:
                raise ValueError("a finite, non-negative strike is required for options")
            is_call = opt_type in {"CE", "CALL"}
            if is_long:
                max_possible_loss = entry_price * qty
                is_defined_risk = True
                max_possible_profit = (
                    None if is_call else max(0.0, (strike - entry_price) * qty)
                )
            else:
                max_possible_profit = entry_price * qty
                if stop_loss is not None and stop_loss > entry_price:
                    max_possible_loss = (stop_loss - entry_price) * qty
                    is_defined_risk = True
                else:
                    max_possible_loss = (
                        None if is_call else max(0.0, (strike - entry_price) * qty)
                    )
                    is_defined_risk = max_possible_loss is not None
        else:
            if is_long:
                if stop_loss is not None and 0 < stop_loss < entry_price:
                    max_possible_loss = (entry_price - stop_loss) * qty
                else:
                    max_possible_loss = entry_price * qty
                if take_profit is not None and take_profit > entry_price:
                    max_possible_profit = (take_profit - entry_price) * qty
                else:
                    max_possible_profit = None
                is_defined_risk = True
            else:
                if stop_loss is not None and stop_loss > entry_price:
                    max_possible_loss = (stop_loss - entry_price) * qty
                    is_defined_risk = True
                else:
                    max_possible_loss = None
                    is_defined_risk = False

                if take_profit is not None and 0 < take_profit < entry_price:
                    max_possible_profit = (entry_price - take_profit) * qty
                else:
                    max_possible_profit = entry_price * qty  # if goes to 0

        # Risk-to-reward ratio
        rrr: float | None = None
        if (
            max_possible_loss is not None
            and max_possible_profit is not None
            and max_possible_loss > 0
            and max_possible_profit > 0
        ):
            rrr = round(max_possible_profit / max_possible_loss, 2)

        return PositionRiskMetrics(
            position_id=position_id,
            symbol=symbol,
            instrument_type=inst_type,
            side="BUY" if is_long else "SELL",
            quantity=qty,
            entry_price=entry_price,
            current_price=current_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            max_possible_loss=(
                round(max_possible_loss, 2) if max_possible_loss is not None else None
            ),
            max_possible_profit=(
                round(max_possible_profit, 2) if max_possible_profit is not None else None
            ),
            current_unrealized_pnl=round(unrealized_pnl, 2),
            current_realized_pnl=0.0,
            risk_to_reward_ratio=rrr,
            notional_exposure=round(notional_exposure, 2),
            is_defined_risk=is_defined_risk,
        )

    @staticmethod
    def calculate_multi_leg_payoff_extremes(
        legs: Sequence[dict[str, Any]],
        spot: float,
        price_step: float | None = None,
        price_range_pct: float = 0.20,  # Simulate +/- 20% spot range
    ) -> PayoffExtremes:
        """Calculate exact piecewise-linear expiry payoff at zero, strikes, and infinity."""
        del price_step, price_range_pct
        if not math.isfinite(spot) or spot <= 0:
            raise ValueError("spot must be finite and greater than zero")
        if not legs:
            return PayoffExtremes(0.0, 0.0, True, (), {0.0: 0.0})

        breakpoints = {0.0}
        right_slope = 0.0
        for index, leg in enumerate(legs):
            side = str(leg.get("action", leg.get("side", "BUY"))).upper()
            if side not in {"BUY", "LONG", "SELL", "SHORT"}:
                raise ValueError(f"Unsupported side on payoff leg {index}: {side}")
            is_buy = side in {"BUY", "LONG"}
            quantity = abs(float(leg.get("quantity", leg.get("qty", 1))))
            entry = float(
                leg.get(
                    "entry_fill_price",
                    leg.get("entry_price", leg.get("entry_premium", leg.get("price", 0))),
                )
            )
            if not math.isfinite(quantity) or quantity <= 0:
                raise ValueError(f"Payoff leg {index} quantity must be positive and finite")
            if not math.isfinite(entry) or entry < 0:
                raise ValueError(f"Payoff leg {index} entry price must be non-negative and finite")

            raw_type = leg.get("option_type")
            instrument_type = str(leg.get("instrument_type", "")).lower()
            if raw_type is not None or instrument_type == "option":
                option_type = str(raw_type or "").upper()
                if option_type in {"CE", "CALL"}:
                    option_type = "CALL"
                    signed_slope = quantity if is_buy else -quantity
                elif option_type in {"PE", "PUT"}:
                    option_type = "PUT"
                    signed_slope = 0.0
                else:
                    raise ValueError(f"Payoff leg {index} has unsupported option_type")
                strike = float(leg.get("strike", float("nan")))
                if not math.isfinite(strike) or strike < 0:
                    raise ValueError(f"Payoff leg {index} requires a finite non-negative strike")
                breakpoints.add(strike)
            else:
                option_type = None
                strike = None
                signed_slope = quantity if is_buy else -quantity
            right_slope += signed_slope

        points = sorted(breakpoints)
        values = {point: _payoff_at_price(legs, point) for point in points}
        tail_value = values[points[-1]]
        if right_slope > 0:
            max_profit = None
        else:
            max_profit = round(max(values.values()), 2)
        if right_slope < 0:
            max_loss = None
        else:
            max_loss = round(max(0.0, -min(values.values())), 2)
        is_defined = max_loss is not None

        breakevens: list[float] = []
        for left, right in pairwise(points):
            left_value = values[left]
            right_value = values[right]
            if left_value == 0:
                breakevens.append(left)
            if left_value * right_value < 0:
                breakevens.append(left - left_value * (right - left) / (right_value - left_value))
            if right_value == 0:
                breakevens.append(right)
        if len(points) == 1 and values[points[0]] == 0:
            breakevens.append(points[0])
        elif right_slope and tail_value:
            root = points[-1] - tail_value / right_slope
            if root >= points[-1]:
                breakevens.append(root)

        normalized: list[float] = []
        for value in sorted(breakevens):
            rounded = round(value, 8)
            if not normalized or abs(rounded - normalized[-1]) > 1e-8:
                normalized.append(rounded)
        rounded_values = {point: round(value, 2) for point, value in values.items()}
        return PayoffExtremes(
            max_profit=max_profit,
            max_loss=max_loss,
            is_defined_risk=is_defined,
            breakevens=tuple(normalized),
            payoff_at_breakpoints=rounded_values,
        )

    @staticmethod
    def calculate_payoff_at_price(
        legs: Sequence[dict[str, Any]],
        terminal_spot: float,
    ) -> float:
        """Return the basket's expiry P&L at one non-negative terminal underlying price."""
        return _payoff_at_price(legs, terminal_spot)

    @staticmethod
    def calculate_portfolio_metrics(
        *,
        total_capital: float,
        utilized_margin: float,
        daily_realized_pnl: float,
        positions: Sequence[PositionRiskMetrics],
        peak_equity: float | None = None,
        max_drawdown_pct: float = 0.0,
    ) -> PortfolioRiskMetrics:
        """Calculate complete portfolio-level exposure, drawdown, and health indicators."""
        total_unrealized = sum(p.current_unrealized_pnl for p in positions)
        total_daily_pnl = daily_realized_pnl + total_unrealized
        current_equity = total_capital + total_daily_pnl
        if not math.isfinite(max_drawdown_pct) or max_drawdown_pct < 0:
            raise ValueError("max_drawdown_pct must be finite and non-negative")
        actual_peak = max(peak_equity if peak_equity is not None else total_capital, current_equity, total_capital)

        available_margin = max(0.0, total_capital - utilized_margin)
        margin_util_pct = (utilized_margin / total_capital * 100.0) if total_capital > 0 else 0.0

        total_notional = sum(p.notional_exposure for p in positions)
        total_open_risk = (
            None
            if any(p.max_possible_loss is None for p in positions)
            else sum(p.max_possible_loss or 0.0 for p in positions)
        )

        drawdown_amount = max(0.0, actual_peak - current_equity)
        drawdown_pct = (drawdown_amount / actual_peak * 100.0) if actual_peak > 0 else 0.0

        warnings = []
        if margin_util_pct > 80.0:
            warnings.append(f"High margin utilization: {margin_util_pct:.1f}%")
        if drawdown_pct > 15.0:
            warnings.append(f"Elevated portfolio drawdown: {drawdown_pct:.1f}%")
        if any(not p.is_defined_risk for p in positions):
            warnings.append("Portfolio contains undefined-risk naked positions")

        return PortfolioRiskMetrics(
            total_capital=round(total_capital, 2),
            utilized_margin=round(utilized_margin, 2),
            available_margin=round(available_margin, 2),
            margin_utilization_pct=round(margin_util_pct, 2),
            total_notional_exposure=round(total_notional, 2),
            daily_realized_pnl=round(daily_realized_pnl, 2),
            daily_unrealized_pnl=round(total_unrealized, 2),
            total_daily_pnl=round(total_daily_pnl, 2),
            peak_equity=round(actual_peak, 2),
            current_equity=round(current_equity, 2),
            current_drawdown_amount=round(drawdown_amount, 2),
            current_drawdown_pct=round(drawdown_pct, 2),
            max_drawdown_pct=round(max(max_drawdown_pct, drawdown_pct), 2),
            open_positions_count=len(positions),
            open_risk_amount=(
                round(total_open_risk, 2) if total_open_risk is not None else None
            ),
            warnings=warnings,
        )
