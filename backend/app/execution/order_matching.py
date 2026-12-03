"""Pure evaluation of pending limit and stop orders against a supplied quote."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from backend.app.execution.paper_pricing import (
    MarketQuote,
    SimulatedFillResult,
    evaluate_order_fill,
)
from backend.app.market.calendar import ExchangeCalendar
from backend.app.models.enums import OrderStatusEnum

IST = ZoneInfo("Asia/Kolkata")


@dataclass(frozen=True)
class MatchResult:
    status: OrderStatusEnum
    fill: SimulatedFillResult | None
    triggered: bool
    remaining_quantity: float
    notes: tuple[str, ...] = ()


def _value(order: Any, key: str, default: Any = None) -> Any:
    if isinstance(order, dict):
        return order.get(key, default)
    return getattr(order, key, default)


def _enum_text(value: Any) -> str:
    return str(getattr(value, "value", value)).upper().split(".")[-1]


def _transition(current: OrderStatusEnum, target: OrderStatusEnum) -> None:
    from backend.app.execution.paper_execution import validate_order_transition

    validate_order_transition(current, target)


def _calendar_expired(
    now: datetime,
    exchange: str,
    calendar: ExchangeCalendar | Any | None,
) -> bool:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    active_calendar = calendar or ExchangeCalendar(strict=True)
    local_now = now.astimezone(IST)
    session = active_calendar.session_hours(local_now.date(), exchange)
    if session is None:
        return True
    if local_now.time().replace(tzinfo=None) >= session[1]:
        return True
    return not active_calendar.is_trading_day(local_now.date(), exchange)


def evaluate_pending(
    order: Any,
    quote: MarketQuote | None,
    now: datetime,
    *,
    calendar: ExchangeCalendar | Any | None = None,
) -> MatchResult:
    """Evaluate one pending order without mutating it or performing I/O."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    current_text = _enum_text(_value(order, "status", OrderStatusEnum.OPEN.value))
    try:
        current_status = OrderStatusEnum(current_text)
    except ValueError as exc:
        raise ValueError(f"Unsupported current order status: {current_text}") from exc
    if current_status not in {
        OrderStatusEnum.OPEN,
        OrderStatusEnum.SUBMITTED,
        OrderStatusEnum.PARTIALLY_FILLED,
        OrderStatusEnum.TRIGGERED,
    }:
        return MatchResult(
            status=current_status,
            fill=None,
            triggered=False,
            remaining_quantity=float(_value(order, "quantity", 0) or 0),
            notes=("Order is not pending.",),
        )

    quantity = float(_value(order, "remaining_quantity", _value(order, "quantity", 0)) or 0)
    if quantity <= 0:
        raise ValueError("Pending order quantity must be greater than zero")
    side = _enum_text(_value(order, "side", ""))
    if side not in {"BUY", "SELL"}:
        raise ValueError(f"Unsupported order side: {side}")
    order_type = _enum_text(_value(order, "type", _value(order, "order_type", "MARKET")))
    if order_type in {"STOP", "STOP_MARKET", "SL_MARKET"}:
        order_type = "SL"
    if order_type not in {"MARKET", "LIMIT", "SL", "SL_LIMIT"}:
        raise ValueError(f"Unsupported pending order type: {order_type}")
    validity = _enum_text(_value(order, "validity", "GTC"))
    notes: list[str] = []

    if validity == "DAY":
        exchange = str(_value(order, "exchange", "NSE"))
        if _calendar_expired(now, exchange, calendar):
            _transition(current_status, OrderStatusEnum.EXPIRED)
            return MatchResult(
                status=OrderStatusEnum.EXPIRED,
                fill=None,
                triggered=False,
                remaining_quantity=quantity,
                notes=(f"DAY order expired at {exchange} session close.",),
            )

    triggered = order_type not in {"SL", "SL_LIMIT"} or current_status == OrderStatusEnum.TRIGGERED
    effective_type = order_type
    effective_limit = _value(order, "limit_price", _value(order, "price"))
    if order_type in {"SL", "SL_LIMIT"}:
        trigger = _value(order, "trigger_price", _value(order, "trigger"))
        if not triggered:
            trigger_ltp = quote.ltp if quote is not None else None
            if trigger is None or trigger_ltp is None or trigger_ltp <= 0:
                return MatchResult(
                    status=current_status,
                    fill=None,
                    triggered=False,
                    remaining_quantity=quantity,
                    notes=("Stop order awaits a valid trigger price and LTP.",),
                )
            trigger_price = float(trigger)
            if side == "BUY":
                triggered = trigger_ltp >= trigger_price
            else:
                triggered = trigger_ltp <= trigger_price
        if not triggered:
            return MatchResult(
                status=current_status,
                fill=None,
                triggered=False,
                remaining_quantity=quantity,
                notes=("Stop trigger condition not met.",),
            )
        if current_status != OrderStatusEnum.TRIGGERED and quote is not None and quote.ltp is not None:
            notes.append(f"Stop triggered at LTP {quote.ltp:g}.")
        if order_type == "SL":
            effective_type = "MARKET"
        else:
            effective_type = "LIMIT"
            effective_limit = _value(order, "limit_price")
            if effective_limit is None:
                raise ValueError("SL_LIMIT order requires limit_price")

    fill = evaluate_order_fill(
        side=side,
        order_type=effective_type,
        quantity=quantity,
        limit_price=float(effective_limit) if effective_limit is not None else None,
        quote=quote,
        now=now,
    )
    if not fill.executable:
        if validity == "IOC":
            _transition(current_status, OrderStatusEnum.CANCELLED)
            return MatchResult(
                status=OrderStatusEnum.CANCELLED,
                fill=None,
                triggered=triggered,
                remaining_quantity=quantity,
                notes=tuple(notes + ["IOC remainder cancelled because no fill was available."]),
            )
        next_status = (
            OrderStatusEnum.OPEN
            if fill.status == OrderStatusEnum.OPEN
            and current_status != OrderStatusEnum.PARTIALLY_FILLED
            else current_status
        )
        if next_status != current_status:
            _transition(current_status, next_status)
        if fill.notes:
            notes.append(fill.notes)
        if fill.rejection_reason:
            notes.append(fill.rejection_reason)
        return MatchResult(
            status=next_status,
            fill=None,
            triggered=triggered,
            remaining_quantity=quantity,
            notes=tuple(notes),
        )

    if fill.remaining_quantity > 0 and validity == "IOC":
        _transition(current_status, OrderStatusEnum.CANCELLED)
        return MatchResult(
            status=OrderStatusEnum.CANCELLED,
            fill=fill,
            triggered=triggered,
            remaining_quantity=fill.remaining_quantity,
            notes=tuple(notes + ["IOC unfilled remainder cancelled."]),
        )
    if fill.remaining_quantity > 0:
        next_status = (
            OrderStatusEnum.PARTIALLY_FILLED
            if current_status == OrderStatusEnum.PARTIALLY_FILLED
            else OrderStatusEnum.OPEN
        )
        _transition(current_status, next_status)
        return MatchResult(
            status=next_status,
            fill=fill,
            triggered=triggered,
            remaining_quantity=fill.remaining_quantity,
            notes=tuple(notes + ["Partial fill; unfilled quantity remains OPEN."]),
        )

    _transition(current_status, OrderStatusEnum.FILLED)
    return MatchResult(
        status=OrderStatusEnum.FILLED,
        fill=fill,
        triggered=triggered,
        remaining_quantity=0.0,
        notes=tuple(notes),
    )
