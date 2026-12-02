"""
ChargeCalculator Component.

Maintains exact, date-effective Upstox & Indian regulatory statutory fee schedules:
- Exchange Fees: Transition effective 1 March 2026.
- STT / CTT: Transition effective 1 April 2026.
- Brokerage: Equity Delivery flat ₹20, Intraday min(₹20, 0.1%), Futures min(₹20, 0.05%), Options flat ₹20.
- Calculates entry and exit charges independently and recombines for roundtrip accounting.
- Preserves full breakdown of Brokerage, STT, Exchange, GST, Stamp Duty, SEBI, IPFT, DP charges.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

from .models import ChargeBreakdown

IST = ZoneInfo("Asia/Kolkata")

# Regulatory Cutoff Dates
EXCHANGE_FEE_HIKE_DATE = date(2026, 3, 1)
STT_FEE_HIKE_DATE = date(2026, 4, 1)


class ChargeCalculator:
    """Unified Statutory and Brokerage Fee Engine."""

    @staticmethod
    def _parse_date(dt: date | datetime | str | None) -> date:
        if dt is None:
            return datetime.now(IST).date()
        if isinstance(dt, datetime):
            return dt.astimezone(IST).date() if dt.tzinfo else dt.date()
        if isinstance(dt, date):
            return dt
        try:
            parsed = datetime.fromisoformat(str(dt).replace("Z", "+00:00"))
            return parsed.astimezone(IST).date() if parsed.tzinfo else parsed.date()
        except Exception:
            return datetime.now(IST).date()

    @classmethod
    def calculate_entry_charges(
        cls,
        *,
        side: Literal["BUY", "SELL"] | str,
        quantity: float,
        price: float,
        product: str = "OPTIONS",
        instrument_type: str = "options",
        exchange: str = "NSE",
        timestamp: date | datetime | str | None = None,
    ) -> ChargeBreakdown:
        """Calculate fees for an entry fill."""
        return cls._calculate_fill_charges(
            side=side,
            quantity=quantity,
            price=price,
            product=product,
            instrument_type=instrument_type,
            exchange=exchange,
            timestamp=timestamp,
            is_entry=True,
        )

    @classmethod
    def calculate_exit_charges(
        cls,
        *,
        side: Literal["BUY", "SELL"] | str,
        quantity: float,
        price: float,
        product: str = "OPTIONS",
        instrument_type: str = "options",
        exchange: str = "NSE",
        timestamp: date | datetime | str | None = None,
        is_delivery_sell: bool = False,
    ) -> ChargeBreakdown:
        """Calculate fees for an exit fill."""
        return cls._calculate_fill_charges(
            side=side,
            quantity=quantity,
            price=price,
            product=product,
            instrument_type=instrument_type,
            exchange=exchange,
            timestamp=timestamp,
            is_entry=False,
            is_delivery_sell=is_delivery_sell,
        )

    @classmethod
    def calculate_roundtrip(
        cls,
        *,
        entry_side: str,
        quantity: float,
        entry_price: float,
        exit_price: float,
        product: str = "OPTIONS",
        instrument_type: str = "options",
        exchange: str = "NSE",
        entry_time: date | datetime | str | None = None,
        exit_time: date | datetime | str | None = None,
    ) -> ChargeBreakdown:
        """
        Calculate combined entry and exit fees with exact gross P&L and net P&L reconciliation.
        """
        entry_side_norm = entry_side.upper()
        exit_side_norm = "SELL" if entry_side_norm in {"BUY", "LONG"} else "BUY"

        entry_breakdown = cls.calculate_entry_charges(
            side=entry_side_norm,
            quantity=quantity,
            price=entry_price,
            product=product,
            instrument_type=instrument_type,
            exchange=exchange,
            timestamp=entry_time,
        )
        exit_breakdown = cls.calculate_exit_charges(
            side=exit_side_norm,
            quantity=quantity,
            price=exit_price,
            product=product,
            instrument_type=instrument_type,
            exchange=exchange,
            timestamp=exit_time,
        )

        total_charges = entry_breakdown.total_charges + exit_breakdown.total_charges
        qty = abs(float(quantity))

        # Gross P&L
        if entry_side_norm in {"BUY", "LONG"}:
            gross_pnl = (exit_price - entry_price) * qty
        else:
            gross_pnl = (entry_price - exit_price) * qty

        net_pnl = gross_pnl - total_charges

        return ChargeBreakdown(
            brokerage=round(entry_breakdown.brokerage + exit_breakdown.brokerage, 4),
            stt=round(entry_breakdown.stt + exit_breakdown.stt, 4),
            exchange_charges=round(entry_breakdown.exchange_charges + exit_breakdown.exchange_charges, 4),
            gst=round(entry_breakdown.gst + exit_breakdown.gst, 4),
            stamp_duty=round(entry_breakdown.stamp_duty + exit_breakdown.stamp_duty, 4),
            sebi_charges=round(entry_breakdown.sebi_charges + exit_breakdown.sebi_charges, 4),
            ipft_charges=round(entry_breakdown.ipft_charges + exit_breakdown.ipft_charges, 4),
            dp_charges=round(entry_breakdown.dp_charges + exit_breakdown.dp_charges, 4),
            total_charges=round(total_charges, 4),
            turnover=round(entry_breakdown.turnover + exit_breakdown.turnover, 4),
            gross_pnl=round(gross_pnl, 2),
            net_pnl=round(net_pnl, 2),
            effective_stt_schedule=f"{entry_breakdown.effective_stt_schedule}->{exit_breakdown.effective_stt_schedule}",
            effective_exchange_schedule=f"{entry_breakdown.effective_exchange_schedule}->{exit_breakdown.effective_exchange_schedule}",
            effective_date=f"{entry_breakdown.effective_date} -> {exit_breakdown.effective_date}",
        )

    @classmethod
    def _calculate_fill_charges(
        cls,
        *,
        side: str,
        quantity: float,
        price: float,
        product: str,
        instrument_type: str,
        exchange: str,
        timestamp: date | datetime | str | None,
        is_entry: bool = True,
        is_delivery_sell: bool = False,
    ) -> ChargeBreakdown:
        side_norm = side.upper()
        prod_norm = product.upper()
        inst_norm = instrument_type.lower()
        exch_norm = exchange.upper()
        trade_date = cls._parse_date(timestamp)

        qty = max(0.0, float(quantity))
        px = max(0.0, float(price))
        turnover = px * qty

        is_delivery = prod_norm in {"D", "DELIVERY"} or (inst_norm == "equity" and prod_norm not in {"I", "INTRADAY"})
        is_intraday = prod_norm in {"I", "INTRADAY"} and inst_norm == "equity"
        is_futures = inst_norm in {"futures", "future", "fut"}
        is_options = inst_norm in {"options", "option", "opt"}

        # 1. Brokerage
        brokerage = 0.0
        if is_delivery:
            # ₹20 flat or 2.5% whichever is lower (Upstox rule)
            brokerage = min(20.0, 0.025 * turnover)
        elif is_intraday:
            # ₹20 flat or 0.05% whichever is lower
            brokerage = min(20.0, 0.0005 * turnover)
        elif is_futures:
            # ₹20 flat or 0.05% whichever is lower
            brokerage = min(20.0, 0.0005 * turnover)
        elif is_options:
            # Flat ₹20 per executed order
            brokerage = 20.0 if turnover > 0 else 0.0

        # 2. STT / CTT (Date-effective)
        stt = 0.0
        stt_schedule = "Pre-April-2026"
        is_post_stt_hike = trade_date >= STT_FEE_HIKE_DATE

        if is_post_stt_hike:
            stt_schedule = "Post-April-2026"
            if is_delivery:
                # 0.1% on both Buy and Sell
                stt = 0.001 * turnover
            elif is_intraday and side_norm == "SELL":
                # 0.025% on Sell
                stt = 0.00025 * turnover
            elif is_futures and side_norm == "SELL":
                # 0.05% on Sell (hiked from 0.02%)
                stt = 0.0005 * turnover
            elif is_options and side_norm == "SELL":
                # 0.15% on Sell on premium value (hiked from 0.1%)
                stt = 0.0015 * turnover
        else:
            if is_delivery:
                stt = 0.001 * turnover
            elif is_intraday and side_norm == "SELL":
                stt = 0.00025 * turnover
            elif is_futures and side_norm == "SELL":
                stt = 0.0002 * turnover
            elif is_options and side_norm == "SELL":
                stt = 0.001 * turnover

        # 3. Exchange Transaction Charges (Date-effective)
        exchange_charges = 0.0
        exch_schedule = "Pre-March-2026"
        is_post_exch_hike = trade_date >= EXCHANGE_FEE_HIKE_DATE

        if exch_norm == "NSE":
            if is_options:
                # 0.03503% pre vs 0.03553% post on premium
                rate = 0.0003553 if is_post_exch_hike else 0.0003503
                exch_schedule = "NSE-Options-Post-March-2026" if is_post_exch_hike else "NSE-Options-Pre-March-2026"
                exchange_charges = rate * turnover
            elif is_futures:
                rate = 0.0000175
                exch_schedule = "NSE-Futures"
                exchange_charges = rate * turnover
            else:
                # Equity
                rate = 0.0000297
                exch_schedule = "NSE-Cash"
                exchange_charges = rate * turnover
        elif exch_norm == "BSE":
            if is_options:
                rate = 0.000325
                exch_schedule = "BSE-Options"
                exchange_charges = rate * turnover
            elif is_futures:
                rate = 0.0
                exch_schedule = "BSE-Futures"
                exchange_charges = 0.0
            else:
                rate = 0.0000375
                exch_schedule = "BSE-Cash"
                exchange_charges = rate * turnover

        # 4. Stamp Duty (Payable on BUY transactions only)
        stamp_duty = 0.0
        if side_norm in {"BUY", "LONG"} and turnover > 0:
            if is_delivery:
                stamp_duty = 0.00015 * turnover
            elif is_intraday:
                stamp_duty = 0.00003 * turnover
            elif is_futures:
                stamp_duty = 0.00002 * turnover
            elif is_options:
                stamp_duty = 0.00003 * turnover

        # 5. IPFT Charges
        ipft_charges = 0.0
        if turnover > 0:
            ipft_charges = (0.01 / 10_000_000.0) * turnover

        # 6. SEBI Charges: ₹10 / crore
        sebi_charges = 0.0
        if turnover > 0:
            sebi_charges = (10.0 / 10_000_000.0) * turnover

        # 7. Demat (DP) Charges: ₹20 per scrip on delivery sell
        dp_charges = 20.0 if (is_delivery and side_norm == "SELL" and is_delivery_sell) else 0.0

        # 8. GST: 18% on (Brokerage + Exchange Charges + IPFT + DP)
        gst_taxable = brokerage + exchange_charges + ipft_charges + dp_charges
        gst = 0.18 * gst_taxable

        total_charges = (
            brokerage
            + stt
            + exchange_charges
            + gst
            + stamp_duty
            + sebi_charges
            + ipft_charges
            + dp_charges
        )

        return ChargeBreakdown(
            brokerage=round(brokerage, 4),
            stt=round(stt, 4),
            exchange_charges=round(exchange_charges, 4),
            gst=round(gst, 4),
            stamp_duty=round(stamp_duty, 4),
            sebi_charges=round(sebi_charges, 4),
            ipft_charges=round(ipft_charges, 4),
            dp_charges=round(dp_charges, 4),
            total_charges=round(total_charges, 4),
            turnover=round(turnover, 4),
            gross_pnl=0.0,
            net_pnl=-round(total_charges, 4),
            effective_stt_schedule=stt_schedule,
            effective_exchange_schedule=exch_schedule,
            effective_date=trade_date.isoformat(),
        )
