"""
MarginCalculator Component.

Implements rigorous exchange-style margin estimation and multi-leg capital validation:
- Long Options: 100% of premium required up-front.
- Short Options & Futures: Exchange SPAN + Exposure Margin estimates (approx 12-15% of spot notional for Index, 20% for Stock).
- Multi-Leg Spreads: Recognizes defined-risk hedged pairs (Bull Call, Bear Put, Iron Condor, etc.) and provides hedge margin relief.
- Strictly separates Premium Received from Required Margin: NEVER uses credit received as a substitute for initial margin.
- Blocks deployment if margin cannot be established or if required margin exceeds available funds.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

from .models import LegMarginDetail, MarginRequirement

# Benchmark baseline initial + exposure margins by underlying index / stock (SEBI / NSE circular standard)
DEFAULT_INDEX_MARGIN_PCT = 13.5  # Typical NIFTY / BANKNIFTY SPAN + Exposure %
DEFAULT_STOCK_MARGIN_PCT = 22.5  # Typical single-stock F&O margin %

# Minimum margin per lot if no spot is supplied
FALLBACK_SHORT_OPTION_MARGIN_PER_LOT = {
    "NIFTY": 115000.0,
    "BANKNIFTY": 125000.0,
    "FINNIFTY": 105000.0,
    "MIDCPNIFTY": 90000.0,
    "DEFAULT": 120000.0,
}


class MarginCalculator:
    """Unified Broker/Exchange-Style Margin Calculation Engine."""

    @classmethod
    def calculate_leg_margin(
        cls,
        *,
        leg_id: str,
        instrument_key: str,
        instrument_type: str,  # "equity", "futures", "option"
        side: str,  # "BUY", "SELL"
        quantity: float,
        price: float,
        option_type: str | None = None,  # "CE", "PE"
        strike: float | None = None,
        underlying_spot: float | None = None,
        custom_margin_per_lot: float | None = None,
        custom_margin_pct: float | None = None,
        lots: int = 1,
        underlying_symbol: str = "NIFTY",
    ) -> LegMarginDetail:
        """Calculate margin required for a single trade leg."""
        side_norm = side.upper()
        is_buy = side_norm in {"BUY", "LONG"}
        inst_type = instrument_type.lower()
        qty = abs(float(quantity))
        notional = price * qty

        if is_buy:
            if inst_type == "option":
                # BUY OPTION: 100% premium paid upfront. No span/exposure needed.
                return LegMarginDetail(
                    leg_id=leg_id,
                    instrument_key=instrument_key,
                    instrument_type=inst_type,
                    side="BUY",
                    option_type=option_type,
                    strike=strike,
                    quantity=qty,
                    price=price,
                    notional=round(notional, 2),
                    required_margin=round(notional, 2),
                    margin_type="PREMIUM_PAID",
                    notes="Full option buyer premium payable",
                )
            elif inst_type == "equity":
                # Equity Cash Delivery / Intraday MIS
                # For intraday equity, brokers require ~20% (5x leverage); for delivery 100%
                req = notional
                return LegMarginDetail(
                    leg_id=leg_id,
                    instrument_key=instrument_key,
                    instrument_type=inst_type,
                    side="BUY",
                    option_type=None,
                    strike=None,
                    quantity=qty,
                    price=price,
                    notional=round(notional, 2),
                    required_margin=round(req, 2),
                    margin_type="EQUITY_CASH",
                    notes="Cash equity full required value",
                )
            else:
                # BUY FUTURES: Requires SPAN + Exposure margin
                margin_rate = (custom_margin_pct or DEFAULT_INDEX_MARGIN_PCT) / 100.0
                spot = underlying_spot or price
                req = spot * qty * margin_rate
                return LegMarginDetail(
                    leg_id=leg_id,
                    instrument_key=instrument_key,
                    instrument_type=inst_type,
                    side="BUY",
                    option_type=None,
                    strike=None,
                    quantity=qty,
                    price=price,
                    notional=round(spot * qty, 2),
                    required_margin=round(req, 2),
                    margin_type="SPAN_EXPOSURE",
                    notes="Long futures exchange initial margin",
                )

        # SELL SIDE (Short Option, Short Futures, Short Equity)
        if inst_type == "option":
            # SELL OPTION: Requires SPAN + Exposure Margin
            if custom_margin_per_lot is not None and custom_margin_per_lot > 0:
                req = custom_margin_per_lot * lots
                margin_type = "CONFIGURED_PER_LOT"
            elif custom_margin_pct is not None and custom_margin_pct > 0:
                spot = underlying_spot or (strike if strike and strike > 0 else 25000.0)
                req = (spot * qty) * (custom_margin_pct / 100.0)
                margin_type = "CONFIGURED_PERCENT"
            elif underlying_spot is not None and underlying_spot > 0:
                # Exchange formula approximation: (Spot * Qty * ~13.5%) + OTM/ITM adjustment
                spot = underlying_spot
                base_span = spot * qty * (DEFAULT_INDEX_MARGIN_PCT / 100.0)
                # Adjust for OTM distance if strike is available
                otm_discount = 0.0
                if strike is not None and strike > 0:
                    if (option_type or "CE").upper() in {"CE", "CALL"} and strike > spot:
                        otm_discount = min(base_span * 0.30, (strike - spot) * qty)
                    elif (option_type or "PE").upper() in {"PE", "PUT"} and strike < spot:
                        otm_discount = min(base_span * 0.30, (spot - strike) * qty)
                req = max(base_span * 0.70, base_span - otm_discount)
                margin_type = "SPAN_EXCHANGE_ESTIMATE"
            else:
                # Fallback conservative per-lot
                sym_key = underlying_symbol.upper()
                rate = FALLBACK_SHORT_OPTION_MARGIN_PER_LOT.get(
                    sym_key, FALLBACK_SHORT_OPTION_MARGIN_PER_LOT["DEFAULT"]
                )
                req = rate * lots
                margin_type = "FALLBACK_PER_LOT"

            return LegMarginDetail(
                leg_id=leg_id,
                instrument_key=instrument_key,
                instrument_type=inst_type,
                side="SELL",
                option_type=option_type,
                strike=strike,
                quantity=qty,
                price=price,
                notional=round(notional, 2),
                required_margin=round(req, 2),
                margin_type=margin_type,
                notes="Short option collateral margin required",
            )
        else:
            # Short Futures or Short Intraday Equity
            spot = underlying_spot or price
            margin_rate = (custom_margin_pct or DEFAULT_INDEX_MARGIN_PCT) / 100.0
            req = spot * qty * margin_rate
            return LegMarginDetail(
                leg_id=leg_id,
                instrument_key=instrument_key,
                instrument_type=inst_type,
                side="SELL",
                option_type=None,
                strike=None,
                quantity=qty,
                price=price,
                notional=round(spot * qty, 2),
                required_margin=round(req, 2),
                margin_type="SHORT_SPAN_EXPOSURE",
                notes="Short futures/equity initial margin",
            )

    @classmethod
    def calculate_multi_leg_margin(
        cls,
        legs: Sequence[dict[str, Any]],
        *,
        available_capital: float,
        underlying_spot: float | None = None,
        underlying_symbol: str = "NIFTY",
        provider_margin: dict[str, Any] | None = None,
    ) -> MarginRequirement:
        """
        Compute total basket/multi-leg margin with spread recognition and capital validation.
        """
        # If live Upstox broker margin payload is directly supplied
        if provider_margin is not None and "final_margin" in provider_margin:
            final_req = float(provider_margin["final_margin"])
            util_pct = (final_req / available_capital * 100.0) if available_capital > 0 else 0.0
            is_deployable = final_req <= available_capital
            return MarginRequirement(
                total_required_margin=round(final_req, 2),
                total_premium_paid=0.0,
                total_premium_received=0.0,
                initial_margin=round(final_req, 2),
                exposure_margin=0.0,
                spread_benefit_discount=0.0,
                available_capital=round(available_capital, 2),
                utilized_margin_pct=round(util_pct, 2),
                is_deployable=is_deployable,
                status="ESTABLISHED" if is_deployable else "INSUFFICIENT_FUNDS",
                rejection_reason=None if is_deployable else f"Broker required margin ₹{final_req:,.2f} exceeds capital ₹{available_capital:,.2f}",
            )

        if not legs:
            return MarginRequirement(
                total_required_margin=0.0,
                total_premium_paid=0.0,
                total_premium_received=0.0,
                initial_margin=0.0,
                exposure_margin=0.0,
                spread_benefit_discount=0.0,
                available_capital=round(available_capital, 2),
                utilized_margin_pct=0.0,
                is_deployable=True,
                status="ESTABLISHED",
            )

        leg_details: list[LegMarginDetail] = []
        total_premium_paid = 0.0
        total_premium_received = 0.0
        standalone_sum = 0.0

        for i, leg in enumerate(legs):
            leg_id = str(leg.get("leg_id", f"leg_{i}"))
            key = str(leg.get("instrument_key", leg_id))
            inst_type = str(leg.get("instrument_type", leg.get("segment", "option"))).lower()
            side = str(leg.get("side", leg.get("action", "BUY"))).upper()
            qty = abs(float(leg.get("quantity", leg.get("qty", 1)) or 1))
            price = float(leg.get("price", leg.get("entry_price", leg.get("entry_premium", 0.0))) or 0.0)
            opt_type = leg.get("option_type")
            strike = float(leg.get("strike", 0.0) or 0.0) if leg.get("strike") else None
            lots = int(leg.get("lots", 1) or 1)

            detail = cls.calculate_leg_margin(
                leg_id=leg_id,
                instrument_key=key,
                instrument_type=inst_type,
                side=side,
                quantity=qty,
                price=price,
                option_type=opt_type,
                strike=strike,
                underlying_spot=underlying_spot,
                custom_margin_per_lot=leg.get("margin_per_lot"),
                custom_margin_pct=leg.get("margin_percent"),
                lots=lots,
                underlying_symbol=underlying_symbol,
            )
            leg_details.append(detail)
            standalone_sum += detail.required_margin

            if side in {"BUY", "LONG"}:
                total_premium_paid += (price * qty)
            else:
                total_premium_received += (price * qty)

        # -------------------------------------------------------------
        # SPREAD BENEFIT & HEDGING RELIEF CALCULATION
        # -------------------------------------------------------------
        # Long options act as a hedge against short options of the same underlying and option type.
        # SEBI rules: If you have a short option and a long OTM option, the maximum margin required
        # is the spread width + premium differences, NOT two independent naked margins!
        spread_discount = 0.0
        long_calls = [d for d in leg_details if d.side == "BUY" and (d.option_type or "").upper() in {"CE", "CALL"} and d.strike]
        short_calls = [d for d in leg_details if d.side == "SELL" and (d.option_type or "").upper() in {"CE", "CALL"} and d.strike]
        long_puts = [d for d in leg_details if d.side == "BUY" and (d.option_type or "").upper() in {"PE", "PUT"} and d.strike]
        short_puts = [d for d in leg_details if d.side == "SELL" and (d.option_type or "").upper() in {"PE", "PUT"} and d.strike]

        # Call spread benefit
        if long_calls and short_calls:
            for sc in short_calls:
                # Find matching long call
                matching_lc = min(long_calls, key=lambda lc: abs(lc.quantity - sc.quantity))
                # For bear call spread or bull call spread:
                width = abs((sc.strike or 0) - (matching_lc.strike or 0)) * min(sc.quantity, matching_lc.quantity)
                # If width + premium paid is less than naked short margin, the relief is the difference
                max_spread_risk = width + (matching_lc.price * matching_lc.quantity)
                if sc.required_margin > max_spread_risk > 0:
                    discount = max(0.0, sc.required_margin - max_spread_risk)
                    spread_discount += (discount * 0.65)  # Conservative 65% exchange relief factor
                    sc.is_hedged = True
                    matching_lc.is_hedged = True

        # Put spread benefit
        if long_puts and short_puts:
            for sp in short_puts:
                matching_lp = min(long_puts, key=lambda lp: abs(lp.quantity - sp.quantity))
                width = abs((sp.strike or 0) - (matching_lp.strike or 0)) * min(sp.quantity, matching_lp.quantity)
                max_spread_risk = width + (matching_lp.price * matching_lp.quantity)
                if sp.required_margin > max_spread_risk > 0:
                    discount = max(0.0, sp.required_margin - max_spread_risk)
                    spread_discount += (discount * 0.65)
                    sp.is_hedged = True
                    matching_lp.is_hedged = True

        final_required_margin = max(total_premium_paid, standalone_sum - spread_discount)

        # NEVER use premium received as a substitute or reduction for required initial margin!
        # The regulatory body mandates full collateral for writing options.
        util_pct = (final_required_margin / available_capital * 100.0) if available_capital > 0 else 0.0
        is_deployable = final_required_margin <= available_capital

        rejection_reason = None
        if not is_deployable:
            rejection_reason = (
                f"Required margin ₹{final_required_margin:,.2f} exceeds available capital "
                f"₹{available_capital:,.2f} (Shortfall: ₹{final_required_margin - available_capital:,.2f})"
            )

        return MarginRequirement(
            total_required_margin=round(final_required_margin, 2),
            total_premium_paid=round(total_premium_paid, 2),
            total_premium_received=round(total_premium_received, 2),
            initial_margin=round(standalone_sum, 2),
            exposure_margin=round(final_required_margin * 0.15, 2),
            spread_benefit_discount=round(spread_discount, 2),
            available_capital=round(available_capital, 2),
            utilized_margin_pct=round(util_pct, 2),
            is_deployable=is_deployable,
            status="ESTABLISHED" if is_deployable else "INSUFFICIENT_FUNDS",
            leg_details=leg_details,
            rejection_reason=rejection_reason,
        )
