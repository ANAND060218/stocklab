"""Compatibility adapter to the canonical dated charge engine."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Any, Literal

from backend.app.costs.charges import (
    calculate_published_charges,
    combine_cost_bases,
    parse_trade_date,
)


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
    cost_basis: str = "UNVERIFIED"
    data_verification: str = "UNVERIFIED"
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _instrument_segment(
    product: str,
    instrument_type: str,
) -> tuple[str, str]:
    normalized_instrument = instrument_type.lower().split(".")[-1]
    normalized_product = product.upper().split(".")[-1]
    if normalized_product in {"OPTIONS", "OPTION"} or normalized_instrument in {
        "option", "options", "opt", "ce", "pe",
    }:
        return "Option", "intraday"
    if normalized_product in {"FUTURES", "FUTURE"} or normalized_instrument in {
        "future", "futures", "fut",
    }:
        return "Futures", "intraday"
    if normalized_instrument in {"equity", "stock", "equity_delivery"}:
        is_delivery = normalized_product in {"D", "DELIVERY", "CNC", "MTF"}
        return "Equity", "delivery" if is_delivery else "intraday"
    raise ValueError(f"Unsupported instrument_type {instrument_type!r}.")


def _breakdown(
    turnover: float,
    *,
    side: str,
    quantity: float,
    price: float,
    product: str,
    instrument_type: str,
    exchange: str,
    timestamp: date | datetime | str | None,
    order_count: int,
    is_options_exercise: bool,
    is_delivery_sell: bool,
) -> StatutoryChargesBreakdown:
    if timestamp is None:
        raise ValueError("A fill timestamp/date is required for charge calculation.")
    if quantity < 0 or price < 0:
        raise ValueError("quantity and price must be non-negative.")
    segment, strategy_type = _instrument_segment(product, instrument_type)
    trade_date = parse_trade_date(timestamp)
    charges = calculate_published_charges(
        turnover,
        side=side,
        trade_date=trade_date,
        segment=segment,
        strategy_type=strategy_type,
        exchange=exchange,
        order_count=order_count,
        include_demat_charge=is_delivery_sell,
        is_options_exercise=is_options_exercise,
    )
    if charges["total"] is None:
        raise ValueError("Charge total is unavailable because the configured profile is incomplete.")
    stt_schedule = (
        "Post-April-2026"
        if trade_date >= date(2026, 4, 1)
        else "Pre-April-2026"
    )
    return StatutoryChargesBreakdown(
        brokerage=round(charges["brokerage"], 4),
        stt=round(charges["stt"], 4),
        exchange_charges=round(charges["exchange_transaction"], 4),
        gst=round(charges["gst"], 4),
        stamp_duty=round(charges["stamp_duty"], 4),
        sebi_charges=round(charges["sebi"], 4),
        ipft_charges=round(charges["ipft"], 4),
        dp_charges=round(charges["demat"], 4),
        total_charges=round(charges["total"], 2),
        turnover=round(turnover, 4),
        effective_stt_schedule=stt_schedule,
        effective_exchange_schedule=charges["effective_exchange_schedule"],
        cost_basis=charges["cost_basis"],
        data_verification=charges["data_verification"],
        warnings=list(charges["warnings"]),
    )


def calculate_execution_charges(
    *,
    side: Literal["BUY", "SELL"] | str,
    quantity: float,
    price: float,
    product: Literal[
        "I", "D", "CO", "MTF", "INTRADAY", "DELIVERY", "FUTURES", "OPTIONS"
    ] | str = "OPTIONS",
    instrument_type: Literal["equity", "futures", "options", "index"] | str = "options",
    exchange: Literal["NSE", "BSE", "MCX"] | str = "NSE",
    timestamp: date | datetime | str | None = None,
    is_options_exercise: bool = False,
    is_delivery_sell: bool = False,
    order_count: int = 1,
) -> StatutoryChargesBreakdown:
    """Calculate statutory charges for a dated fill through the shared profile."""
    quantity_value = float(quantity)
    price_value = float(price)
    return _breakdown(
        quantity_value * price_value,
        side=side.upper(),
        quantity=quantity_value,
        price=price_value,
        product=str(product),
        instrument_type=str(instrument_type),
        exchange=str(exchange),
        timestamp=timestamp,
        order_count=order_count,
        is_options_exercise=is_options_exercise,
        is_delivery_sell=is_delivery_sell,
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
    is_delivery_sell: bool = False,
) -> StatutoryChargesBreakdown:
    """Calculate entry and exit charges using each fill's own effective date."""
    actual_entry_time = entry_time if entry_time is not None else timestamp
    actual_exit_time = exit_time if exit_time is not None else actual_entry_time
    if actual_entry_time is None or actual_exit_time is None:
        raise ValueError("Entry and exit fill dates are required for round-trip charges.")
    normalized_entry = entry_side.upper()
    if normalized_entry in {"LONG", "BUY"}:
        normalized_entry = "BUY"
    elif normalized_entry in {"SHORT", "SELL"}:
        normalized_entry = "SELL"
    else:
        raise ValueError("entry_side must be BUY/LONG or SELL/SHORT.")
    exit_side = "SELL" if normalized_entry == "BUY" else "BUY"
    entry = calculate_execution_charges(
        side=normalized_entry,
        quantity=quantity,
        price=entry_price,
        product=product,
        instrument_type=instrument_type,
        exchange=exchange,
        timestamp=actual_entry_time,
        is_delivery_sell=is_delivery_sell,
    )
    exit_ = calculate_execution_charges(
        side=exit_side,
        quantity=quantity,
        price=exit_price,
        product=product,
        instrument_type=instrument_type,
        exchange=exchange,
        timestamp=actual_exit_time,
        is_delivery_sell=is_delivery_sell,
    )
    entry_date = parse_trade_date(actual_entry_time)
    exit_date = parse_trade_date(actual_exit_time)
    return StatutoryChargesBreakdown(
        brokerage=round(entry.brokerage + exit_.brokerage, 4),
        stt=round(entry.stt + exit_.stt, 4),
        exchange_charges=round(entry.exchange_charges + exit_.exchange_charges, 4),
        gst=round(entry.gst + exit_.gst, 4),
        stamp_duty=round(entry.stamp_duty + exit_.stamp_duty, 4),
        sebi_charges=round(entry.sebi_charges + exit_.sebi_charges, 4),
        ipft_charges=round(entry.ipft_charges + exit_.ipft_charges, 4),
        dp_charges=round(entry.dp_charges + exit_.dp_charges, 4),
        total_charges=round(entry.total_charges + exit_.total_charges, 2),
        turnover=round(entry.turnover + exit_.turnover, 4),
        effective_stt_schedule=(
            f"{entry.effective_stt_schedule}->{exit_.effective_stt_schedule}"
        ),
        effective_exchange_schedule=(
            f"{entry.effective_exchange_schedule}->{exit_.effective_exchange_schedule}"
        ),
        cost_basis=combine_cost_bases([entry.cost_basis, exit_.cost_basis]),
        data_verification=(
            "VERIFIED"
            if entry.data_verification == exit_.data_verification == "VERIFIED"
            else "UNVERIFIED"
        ),
        warnings=list(dict.fromkeys(entry.warnings + exit_.warnings)),
    )
