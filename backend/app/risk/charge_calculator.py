"""Compatibility adapter exposing the canonical dated charge engine to risk callers."""

from __future__ import annotations

from datetime import date, datetime
from backend.app.costs.charges import (
    calculate_published_charges,
    combine_cost_bases,
    parse_trade_date,
)

from .models import ChargeBreakdown


def _side(value: str) -> str:
    normalized = value.upper().split(".")[-1]
    if normalized in {"BUY", "LONG"}:
        return "BUY"
    if normalized in {"SELL", "SHORT"}:
        return "SELL"
    raise ValueError("side must be BUY/LONG or SELL/SHORT.")


def _segment(product: str, instrument_type: str) -> tuple[str, str]:
    product_key = product.upper().split(".")[-1]
    instrument_key = instrument_type.lower().split(".")[-1]
    if product_key in {"OPTIONS", "OPTION"} or instrument_key in {
        "options", "option", "opt", "ce", "pe",
    }:
        return "Option", "intraday"
    if product_key in {"FUTURES", "FUTURE"} or instrument_key in {
        "futures", "future", "fut",
    }:
        return "Futures", "intraday"
    if instrument_key in {"equity", "stock", "equity_delivery"}:
        delivery = product_key in {"D", "DELIVERY", "CNC", "MTF"}
        return "Equity", "delivery" if delivery else "intraday"
    raise ValueError(
        f"Unsupported product/instrument combination: {product!r}/{instrument_type!r}."
    )


def _calculate(
    *,
    side: str,
    quantity: float,
    price: float,
    product: str,
    instrument_type: str,
    exchange: str,
    timestamp: date | datetime | str | None,
    is_delivery_sell: bool = False,
) -> ChargeBreakdown:
    if timestamp is None:
        raise ValueError("A fill timestamp/date is required for charge calculation.")
    if quantity < 0 or price < 0:
        raise ValueError("quantity and price must be non-negative.")
    trade_date = parse_trade_date(timestamp)
    segment, strategy_type = _segment(product, instrument_type)
    result = calculate_published_charges(
        float(quantity) * float(price),
        side=_side(side),
        trade_date=trade_date,
        segment=segment,
        strategy_type=strategy_type,
        exchange=exchange,
        include_demat_charge=is_delivery_sell,
    )
    if result["total"] is None:
        raise ValueError("Charge total is unavailable because the configured profile is incomplete.")
    return ChargeBreakdown(
        brokerage=round(result["brokerage"], 4),
        stt=round(result["stt"], 4),
        exchange_charges=round(result["exchange_transaction"], 4),
        gst=round(result["gst"], 4),
        stamp_duty=round(result["stamp_duty"], 4),
        sebi_charges=round(result["sebi"], 4),
        ipft_charges=round(result["ipft"], 4),
        dp_charges=round(result["demat"], 4),
        total_charges=round(result["total"], 2),
        turnover=round(float(quantity) * float(price), 4),
        gross_pnl=0.0,
        net_pnl=-round(result["total"], 2),
        effective_stt_schedule=(
            "Post-April-2026"
            if trade_date >= date(2026, 4, 1)
            else "Pre-April-2026"
        ),
        effective_exchange_schedule=result["effective_exchange_schedule"],
        effective_date=trade_date.isoformat(),
        cost_basis=result["cost_basis"],
        data_verification=result["data_verification"],
        warnings=list(result["warnings"]),
    )


class ChargeCalculator:
    """Keep the former risk API while delegating every fill to costs/charges."""

    @staticmethod
    def _parse_date(value: date | datetime | str | None) -> date:
        return parse_trade_date(value)

    @classmethod
    def calculate_entry_charges(
        cls,
        *,
        side: str,
        quantity: float,
        price: float,
        product: str = "OPTIONS",
        instrument_type: str = "options",
        exchange: str = "NSE",
        timestamp: date | datetime | str | None = None,
    ) -> ChargeBreakdown:
        return _calculate(
            side=side,
            quantity=quantity,
            price=price,
            product=product,
            instrument_type=instrument_type,
            exchange=exchange,
            timestamp=timestamp,
        )

    @classmethod
    def calculate_exit_charges(
        cls,
        *,
        side: str,
        quantity: float,
        price: float,
        product: str = "OPTIONS",
        instrument_type: str = "options",
        exchange: str = "NSE",
        timestamp: date | datetime | str | None = None,
        is_delivery_sell: bool = False,
    ) -> ChargeBreakdown:
        return _calculate(
            side=side,
            quantity=quantity,
            price=price,
            product=product,
            instrument_type=instrument_type,
            exchange=exchange,
            timestamp=timestamp,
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
        is_delivery_sell: bool = False,
    ) -> ChargeBreakdown:
        if entry_time is None or exit_time is None:
            raise ValueError("Entry and exit fill dates are required for round-trip charges.")
        entry_direction = _side(entry_side)
        exit_direction = "SELL" if entry_direction == "BUY" else "BUY"
        entry = _calculate(
            side=entry_direction,
            quantity=quantity,
            price=entry_price,
            product=product,
            instrument_type=instrument_type,
            exchange=exchange,
            timestamp=entry_time,
            is_delivery_sell=is_delivery_sell,
        )
        exit_ = _calculate(
            side=exit_direction,
            quantity=quantity,
            price=exit_price,
            product=product,
            instrument_type=instrument_type,
            exchange=exchange,
            timestamp=exit_time,
            is_delivery_sell=is_delivery_sell,
        )
        total = round(entry.total_charges + exit_.total_charges, 2)
        gross = (
            (exit_price - entry_price) * abs(quantity)
            if entry_direction == "BUY"
            else (entry_price - exit_price) * abs(quantity)
        )
        return ChargeBreakdown(
            brokerage=round(entry.brokerage + exit_.brokerage, 4),
            stt=round(entry.stt + exit_.stt, 4),
            exchange_charges=round(entry.exchange_charges + exit_.exchange_charges, 4),
            gst=round(entry.gst + exit_.gst, 4),
            stamp_duty=round(entry.stamp_duty + exit_.stamp_duty, 4),
            sebi_charges=round(entry.sebi_charges + exit_.sebi_charges, 4),
            ipft_charges=round(entry.ipft_charges + exit_.ipft_charges, 4),
            dp_charges=round(entry.dp_charges + exit_.dp_charges, 4),
            total_charges=total,
            turnover=round(entry.turnover + exit_.turnover, 4),
            gross_pnl=round(gross, 2),
            net_pnl=round(gross - total, 2),
            effective_stt_schedule=(
                f"{entry.effective_stt_schedule}->{exit_.effective_stt_schedule}"
            ),
            effective_exchange_schedule=(
                f"{entry.effective_exchange_schedule}->{exit_.effective_exchange_schedule}"
            ),
            effective_date=f"{entry.effective_date} -> {exit_.effective_date}",
            cost_basis=combine_cost_bases([entry.cost_basis, exit_.cost_basis]),
            data_verification=(
                "VERIFIED"
                if entry.data_verification == exit_.data_verification == "VERIFIED"
                else "UNVERIFIED"
            ),
            warnings=list(dict.fromkeys(entry.warnings + exit_.warnings)),
        )
