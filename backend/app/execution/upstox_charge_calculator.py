"""
Upstox & Indian Regulatory Statutory Brokerage and Charges Calculator.

Implements exact statutory fee structures, effective date transitions, and
brokerage calculations for Equity Delivery, Intraday, Futures, and Options.

Effective Dates:
- Exchange fees:
    <= 28 Feb 2026 vs >= 1 March 2026
- STT / CTT:
    <= 31 March 2026 vs >= 1 April 2026
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import date, datetime, timezone
from typing import Any, Literal
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

# Cutoff dates
EXCHANGE_FEE_HIKE_DATE = date(2026, 3, 1)
STT_FEE_HIKE_DATE = date(2026, 4, 1)


@dataclass
class StatutoryChargesBreakdown:
    brokerage: float
    stt: float
    exchange_charges: float
    gst: float
    stamp_duty: float
    sebi_charges: float
    ipft_charges: float
    dp_charges: float
    total_charges: float
    turnover: float
    effective_stt_schedule: str
    effective_exchange_schedule: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _to_date(dt: date | datetime | str | None) -> date:
    if dt is None:
        return datetime.now(IST).date()
    if isinstance(dt, datetime):
        return dt.astimezone(IST).date() if dt.tzinfo else dt.date()
    if isinstance(dt, date):
        return dt
    try:
        # ISO string parsing
        parsed = datetime.fromisoformat(dt.replace("Z", "+00:00"))
        return parsed.astimezone(IST).date() if parsed.tzinfo else parsed.date()
    except Exception:
        return datetime.now(IST).date()


def calculate_execution_charges(
    *,
    side: Literal["BUY", "SELL"] | str,
    quantity: float,
    price: float,
    product: Literal["I", "D", "CO", "MTF", "INTRADAY", "DELIVERY", "FUTURES", "OPTIONS"] | str = "OPTIONS",
    instrument_type: Literal["equity", "futures", "options", "index"] | str = "options",
    exchange: Literal["NSE", "BSE", "MCX"] | str = "NSE",
    timestamp: date | datetime | str | None = None,
    is_options_exercise: bool = False,
    is_delivery_sell: bool = False,
) -> StatutoryChargesBreakdown:
    """
    Calculate Upstox statutory and broker charges for a single order fill.
    
    Parameters:
    - side: 'BUY' or 'SELL'
    - quantity: number of shares / contracts
    - price: execution price (premium for options, share price for equity/futures)
    - product: order product type ('I', 'D', 'INTRADAY', 'DELIVERY', 'OPTIONS', etc.)
    - instrument_type: 'equity', 'futures', 'options'
    - exchange: 'NSE' or 'BSE'
    - timestamp: fill timestamp used for date-effective regulatory rates
    """
    side_upper = (side.value if hasattr(side, "value") else str(side)).upper()
    if "." in side_upper:
        side_upper = side_upper.split(".")[-1]
    prod_upper = (product.value if hasattr(product, "value") else str(product)).upper()
    if "." in prod_upper:
        prod_upper = prod_upper.split(".")[-1]
    inst_lower = (instrument_type.value if hasattr(instrument_type, "value") else str(instrument_type)).lower()
    if "." in inst_lower:
        inst_lower = inst_lower.split(".")[-1]
    exch_upper = (exchange.value if hasattr(exchange, "value") else str(exchange)).upper()
    if "." in exch_upper:
        exch_upper = exch_upper.split(".")[-1]
    trade_date = _to_date(timestamp)

    qty = max(0.0, float(quantity))
    prc = max(0.0, float(price))
    turnover = qty * prc

    # Classify segment
    is_options = inst_lower in {"options", "option", "ce", "pe"} or prod_upper == "OPTIONS"
    is_futures = inst_lower in {"futures", "future", "fut"} or prod_upper == "FUTURES"
    is_delivery = (
        not is_options
        and not is_futures
        and (prod_upper in {"D", "DELIVERY", "CNC"} or inst_lower == "equity_delivery")
    )
    is_intraday = not is_options and not is_futures and not is_delivery

    # 1. Brokerage
    # - Equity Delivery: Flat ₹20 per executed order
    # - Equity Intraday: ₹20 or 0.1% whichever is lower
    # - Equity Futures: ₹20 or 0.05% whichever is lower
    # - Equity Options: Flat ₹20 per executed order
    brokerage = 0.0
    if turnover > 0:
        if is_delivery:
            brokerage = 20.0
        elif is_intraday:
            brokerage = min(20.0, 0.001 * turnover)
        elif is_futures:
            brokerage = min(20.0, 0.0005 * turnover)
        elif is_options:
            brokerage = 20.0

    # 2. STT / CTT
    # Schedule cutoff: 1st April 2026
    after_april_2026 = trade_date >= STT_FEE_HIKE_DATE
    stt_schedule_name = "from_01_apr_2026" if after_april_2026 else "oct_2024_to_mar_2026"
    stt = 0.0

    if turnover > 0:
        if is_delivery:
            # 0.1% on buy & sell
            stt = 0.001 * turnover
        elif is_intraday:
            # 0.025% on sell side
            if side_upper == "SELL":
                stt = 0.00025 * turnover
        elif is_futures:
            # <= 31 Mar 2026: 0.02% on sell-side
            # >= 1 Apr 2026: 0.05% on sell-side
            if side_upper == "SELL":
                rate = 0.0005 if after_april_2026 else 0.0002
                stt = rate * turnover
        elif is_options:
            # <= 31 Mar 2026: 0.1% on sell side (on premium)
            # >= 1 Apr 2026: 0.15% on sell side (on premium)
            # 0.15% on sales of option that is exercised
            if is_options_exercise:
                stt = 0.0015 * turnover
            elif side_upper == "SELL":
                rate = 0.0015 if after_april_2026 else 0.001
                stt = rate * turnover

    # 3. Exchange Fees (Transaction Charges)
    # Schedule cutoff: 1st March 2026
    after_march_2026 = trade_date >= EXCHANGE_FEE_HIKE_DATE
    exch_schedule_name = "from_01_mar_2026" if after_march_2026 else "oct_2024_to_feb_2026"
    exchange_charges = 0.0

    if turnover > 0:
        if is_delivery or is_intraday:
            # <= 28 Feb 2026: NSE: 0.00297%; BSE: 0.00297%
            # >= 1 Mar 2026: NSE: 0.00307%
            rate = 0.0000307 if after_march_2026 else 0.0000297
            exchange_charges = rate * turnover
        elif is_futures:
            # <= 28 Feb 2026: NSE: 0.00173%; BSE: Nil
            # >= 1 Mar 2026: NSE: 0.00183%; BSE: Nil
            if exch_upper == "NSE":
                rate = 0.0000183 if after_march_2026 else 0.0000173
                exchange_charges = rate * turnover
            else:
                exchange_charges = 0.0
        elif is_options:
            # <= 28 Feb 2026: NSE: 0.03503% (on premium); BSE: 0.0325% (on premium)
            # >= 1 Mar 2026: NSE: 0.03553% (on premium); BSE: 0.0325% (on premium)
            if exch_upper == "BSE":
                exchange_charges = 0.000325 * turnover
            else:
                rate = 0.0003553 if after_march_2026 else 0.0003503
                exchange_charges = rate * turnover

    # 4. Stamp Duty (Buy side only)
    # - Equity Delivery: 0.015% or ₹1500 / crore
    # - Equity Intraday: 0.003% or ₹300 / crore
    # - Equity Futures: 0.002% or ₹200 / crore
    # - Equity Options: 0.003% or ₹300 / crore (on premium)
    stamp_duty = 0.0
    if side_upper == "BUY" and turnover > 0:
        if is_delivery:
            stamp_duty = 0.00015 * turnover
        elif is_intraday:
            stamp_duty = 0.00003 * turnover
        elif is_futures:
            stamp_duty = 0.00002 * turnover
        elif is_options:
            stamp_duty = 0.00003 * turnover

    # 5. IPFT Charges
    # Combined with transaction charges: ₹0.01 per crore on traded value (+ GST)
    # 1 crore = 10,000,000 => ₹0.01 / 10,000,000 = 1e-9 * turnover
    ipft_charges = 0.0
    if turnover > 0:
        ipft_charges = (0.01 / 10_000_000.0) * turnover

    # 6. SEBI Charges
    # ₹10 / crore on traded value (on premium for options)
    # ₹10 / 10,000,000 = 1e-6 * turnover
    sebi_charges = 0.0
    if turnover > 0:
        sebi_charges = (10.0 / 10_000_000.0) * turnover

    # 7. Demat (DP) Charges
    # Delivery sell only: ₹20 per scrip per day
    dp_charges = 0.0
    if is_delivery and side_upper == "SELL" and is_delivery_sell:
        dp_charges = 20.0

    # 8. GST
    # 18% on (brokerage + transaction charges + demat charges + IPFT charges)
    gst_taxable = brokerage + exchange_charges + ipft_charges + dp_charges
    gst = 0.18 * gst_taxable

    # Total statutory charges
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

    return StatutoryChargesBreakdown(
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
        effective_stt_schedule=stt_schedule_name,
        effective_exchange_schedule=exch_schedule_name,
    )


def calculate_roundtrip_charges(
    *,
    entry_side: Literal["BUY", "SELL"] | str,
    quantity: float,
    entry_price: float,
    exit_price: float,
    product: str = "OPTIONS",
    instrument_type: str = "options",
    exchange: str = "NSE",
    entry_time: date | datetime | str | None = None,
    exit_time: date | datetime | str | None = None,
    timestamp: date | datetime | str | None = None,
) -> StatutoryChargesBreakdown:
    """Calculate combined entry and exit charges for a completed trade."""
    actual_entry_time = entry_time or timestamp
    actual_exit_time = exit_time or actual_entry_time
    exit_side = "SELL" if str(entry_side).upper() == "BUY" else "BUY"
    
    entry_breakdown = calculate_execution_charges(
        side=entry_side,
        quantity=quantity,
        price=entry_price,
        product=product,
        instrument_type=instrument_type,
        exchange=exchange,
        timestamp=actual_entry_time,
    )
    exit_breakdown = calculate_execution_charges(
        side=exit_side,
        quantity=quantity,
        price=exit_price,
        product=product,
        instrument_type=instrument_type,
        exchange=exchange,
        timestamp=actual_exit_time,
    )

    total_brokerage = entry_breakdown.brokerage + exit_breakdown.brokerage
    total_stt = entry_breakdown.stt + exit_breakdown.stt
    total_exchange = entry_breakdown.exchange_charges + exit_breakdown.exchange_charges
    total_gst = entry_breakdown.gst + exit_breakdown.gst
    total_stamp = entry_breakdown.stamp_duty + exit_breakdown.stamp_duty
    total_sebi = entry_breakdown.sebi_charges + exit_breakdown.sebi_charges
    total_ipft = entry_breakdown.ipft_charges + exit_breakdown.ipft_charges
    total_dp = entry_breakdown.dp_charges + exit_breakdown.dp_charges
    total_charges = entry_breakdown.total_charges + exit_breakdown.total_charges
    total_turnover = entry_breakdown.turnover + exit_breakdown.turnover

    return StatutoryChargesBreakdown(
        brokerage=round(total_brokerage, 4),
        stt=round(total_stt, 4),
        exchange_charges=round(total_exchange, 4),
        gst=round(total_gst, 4),
        stamp_duty=round(total_stamp, 4),
        sebi_charges=round(total_sebi, 4),
        ipft_charges=round(total_ipft, 4),
        dp_charges=round(total_dp, 4),
        total_charges=round(total_charges, 4),
        turnover=round(total_turnover, 4),
        effective_stt_schedule=f"{entry_breakdown.effective_stt_schedule}->{exit_breakdown.effective_stt_schedule}",
        effective_exchange_schedule=f"{entry_breakdown.effective_exchange_schedule}->{exit_breakdown.effective_exchange_schedule}",
    )
