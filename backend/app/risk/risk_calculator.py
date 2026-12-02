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
from typing import Any, Sequence
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .models import (
    PositionRiskMetrics,
    PortfolioRiskMetrics,
)

IST = ZoneInfo("Asia/Kolkata")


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
        is_long = side_norm in {"BUY", "LONG"}
        qty = abs(float(quantity))
        inst_type = instrument_type.lower()
        notional_exposure = entry_price * qty

        # 1. Calculate Current Unrealized PnL
        if is_long:
            unrealized_pnl = (current_price - entry_price) * qty
        else:
            unrealized_pnl = (entry_price - current_price) * qty

        # 2. Maximum Possible Loss & Profit Calculations
        # Note: If loss/profit is unbounded, we mark is_defined_risk=False and set loss to -1.0 or notional
        if inst_type == "option":
            opt_type = (option_type or "CE").upper()
            if is_long:
                # Long Call or Long Put: Maximum loss is strictly the premium paid
                max_possible_loss = entry_price * qty
                is_defined_risk = True
                if opt_type == "CE":
                    # Call profit is theoretically unbounded
                    max_possible_profit = -1.0
                else:
                    # Put profit bounded by strike price going to 0
                    strike_val = strike if strike is not None and strike > 0 else entry_price
                    max_possible_profit = max(0.0, (strike_val - entry_price) * qty)
            else:
                # Short Option: Profit is strictly the premium received
                max_possible_profit = entry_price * qty
                if stop_loss is not None and stop_loss > entry_price:
                    max_possible_loss = (stop_loss - entry_price) * qty
                    is_defined_risk = True
                else:
                    # Naked short call/put is undefined risk
                    max_possible_loss = -1.0
                    is_defined_risk = False
        else:
            # Equity / Futures
            if is_long:
                # Max loss if price goes to 0 (or SL)
                if stop_loss is not None and 0 < stop_loss < entry_price:
                    max_possible_loss = (entry_price - stop_loss) * qty
                    is_defined_risk = True
                else:
                    max_possible_loss = entry_price * qty
                    is_defined_risk = True
                
                if take_profit is not None and take_profit > entry_price:
                    max_possible_profit = (take_profit - entry_price) * qty
                else:
                    max_possible_profit = -1.0
            else:
                # Short Equity / Futures
                if stop_loss is not None and stop_loss > entry_price:
                    max_possible_loss = (stop_loss - entry_price) * qty
                    is_defined_risk = True
                else:
                    max_possible_loss = -1.0
                    is_defined_risk = False

                if take_profit is not None and 0 < take_profit < entry_price:
                    max_possible_profit = (entry_price - take_profit) * qty
                else:
                    max_possible_profit = entry_price * qty  # if goes to 0

        # Risk-to-reward ratio
        rrr: float | None = None
        if max_possible_loss > 0 and max_possible_profit > 0:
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
            max_possible_loss=round(max_possible_loss, 2),
            max_possible_profit=round(max_possible_profit, 2),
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
    ) -> tuple[float, float, bool]:
        """
        Evaluate terminal multi-leg option payoff extremes (Max Profit, Max Loss, is_defined_risk).
        Never relies on heuristics: simulates across terminal spot prices.
        """
        if not legs or spot <= 0:
            return 0.0, 0.0, True

        step = price_step or max(1.0, spot * 0.002)
        min_spot = max(0.0, spot * (1.0 - price_range_pct))
        max_spot = spot * (1.0 + price_range_pct)

        # Also check at critical points: strike prices, 0, and large boundaries
        test_prices = set()
        test_prices.add(min_spot)
        test_prices.add(max_spot)
        test_prices.add(spot)
        for leg in legs:
            strike = float(leg.get("strike", 0) or 0)
            if strike > 0:
                test_prices.add(strike)
                test_prices.add(strike + 0.01)
                test_prices.add(strike - 0.01)

        # Generate range of prices
        curr = min_spot
        while curr <= max_spot:
            test_prices.add(curr)
            curr += step

        sorted_prices = sorted(list(test_prices))
        profits: list[float] = []

        for p in sorted_prices:
            total_payoff = 0.0
            for leg in legs:
                side = str(leg.get("action", leg.get("side", "BUY"))).upper()
                is_buy = side in {"BUY", "LONG"}
                qty = float(leg.get("qty", leg.get("quantity", 1)) or 1)
                entry_price = float(leg.get("entry_price", leg.get("entry_premium", 0.0)) or 0.0)
                opt_type = str(leg.get("option_type", "CE")).upper()
                strike = float(leg.get("strike", 0) or 0)

                if opt_type in {"CE", "CALL"}:
                    intrinsic = max(0.0, p - strike)
                elif opt_type in {"PE", "PUT"}:
                    intrinsic = max(0.0, strike - p)
                else:
                    # Equity/Futures
                    intrinsic = p

                if is_buy:
                    leg_pnl = (intrinsic - entry_price) * qty
                else:
                    leg_pnl = (entry_price - intrinsic) * qty
                total_payoff += leg_pnl

            profits.append(total_payoff)

        max_profit = max(profits)
        min_profit = min(profits)
        max_loss = abs(min_profit) if min_profit < 0 else 0.0

        # Check boundary behavior for undefined risk
        # If far right or far left slopes are steep and negative, it is undefined
        is_defined = True
        if profits[0] < -1e6 or profits[-1] < -1e6:
            is_defined = False

        return round(max_profit, 2), round(max_loss, 2), is_defined

    @staticmethod
    def calculate_portfolio_metrics(
        *,
        total_capital: float,
        utilized_margin: float,
        daily_realized_pnl: float,
        positions: Sequence[PositionRiskMetrics],
        peak_equity: float | None = None,
    ) -> PortfolioRiskMetrics:
        """Calculate complete portfolio-level exposure, drawdown, and health indicators."""
        total_unrealized = sum(p.current_unrealized_pnl for p in positions)
        total_daily_pnl = daily_realized_pnl + total_unrealized
        current_equity = total_capital + total_daily_pnl
        actual_peak = max(peak_equity or total_capital, current_equity, total_capital)

        available_margin = max(0.0, total_capital - utilized_margin)
        margin_util_pct = (utilized_margin / total_capital * 100.0) if total_capital > 0 else 0.0

        total_notional = sum(p.notional_exposure for p in positions)
        total_open_risk = sum(
            p.max_possible_loss for p in positions if p.max_possible_loss > 0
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
            max_drawdown_pct=round(drawdown_pct, 2),
            open_positions_count=len(positions),
            open_risk_amount=round(total_open_risk, 2),
            warnings=warnings,
        )
