"""Pure paper-order fill simulation against timestamped quotes and visible depth."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Any, Literal

from backend.app.execution.slippage import SlippageModel, apply_slippage
from backend.app.models.enums import (
    OrderSideEnum,
    OrderStatusEnum,
    OrderTypeEnum,
    PricingProvenanceEnum,
)


@dataclass
class MarketDepthLevel:
    price: float
    quantity: float
    orders: int = 1


@dataclass
class MarketQuote:
    instrument_key: str
    symbol: str | None = None
    ltp: float | None = None
    bid: float | None = None
    ask: float | None = None
    bid_qty: float | None = None
    ask_qty: float | None = None
    depth_bids: list[MarketDepthLevel] = field(default_factory=list)
    depth_asks: list[MarketDepthLevel] = field(default_factory=list)
    timestamp: datetime | str | None = None
    is_stale: bool = False
    stale_reason: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MarketQuote:
        if not isinstance(data, dict):
            return cls(instrument_key="", is_stale=True, stale_reason="Invalid quote object")
        depth = data.get("depth") or {}
        bids = _parse_depth(depth.get("buy") or depth.get("bids") or data.get("depth_bids"))
        asks = _parse_depth(depth.get("sell") or depth.get("asks") or data.get("depth_asks"))
        bid = _first_float(data, "bid", "best_bid")
        ask = _first_float(data, "ask", "best_ask")
        bid_qty = _first_float(data, "bid_qty", "bid_quantity", "buy_quantity")
        ask_qty = _first_float(data, "ask_qty", "ask_quantity", "sell_quantity")
        if bid is None and bids:
            bid = bids[0].price
        if ask is None and asks:
            ask = asks[0].price
        if bid_qty is None and bids:
            bid_qty = sum(level.quantity for level in bids)
        if ask_qty is None and asks:
            ask_qty = sum(level.quantity for level in asks)
        timestamp = data.get("timestamp")
        if isinstance(timestamp, str):
            try:
                timestamp = datetime.fromisoformat(timestamp)
            except ValueError:
                pass
        return cls(
            instrument_key=str(data.get("instrument_key") or data.get("key") or ""),
            symbol=data.get("symbol"),
            ltp=_first_float(data, "ltp", "last_price", "price"),
            bid=bid,
            ask=ask,
            bid_qty=bid_qty,
            ask_qty=ask_qty,
            depth_bids=bids,
            depth_asks=asks,
            timestamp=timestamp,
            is_stale=bool(data.get("is_stale", False)),
            stale_reason=data.get("stale_reason"),
        )

    def age_seconds(self, now: datetime) -> float | None:
        timestamp = self.timestamp
        if isinstance(timestamp, str):
            try:
                timestamp = datetime.fromisoformat(timestamp)
            except ValueError:
                return None
        if not isinstance(timestamp, datetime):
            return None
        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
            return None
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        return (now.astimezone(UTC) - timestamp.astimezone(UTC)).total_seconds()


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _first_float(data: dict[str, Any], *keys: str) -> float | None:
    for key in keys:
        parsed = _to_float(data.get(key))
        if parsed is not None:
            return parsed
    return None


def _parse_depth(raw_levels: Any) -> list[MarketDepthLevel]:
    levels: list[MarketDepthLevel] = []
    if not isinstance(raw_levels, list):
        return levels
    for level in raw_levels:
        if isinstance(level, dict):
            price = _to_float(level.get("price"))
            quantity = _to_float(level.get("quantity", level.get("qty")))
            orders = level.get("orders", 1)
        elif isinstance(level, (list, tuple)) and len(level) >= 2:
            price, quantity, orders = _to_float(level[0]), _to_float(level[1]), 1
        else:
            continue
        if price is None or quantity is None or price <= 0 or quantity <= 0:
            continue
        levels.append(MarketDepthLevel(price, quantity, max(1, int(orders))))
    return levels


@dataclass
class SimulatedFillResult:
    executable: bool
    fill_quantity: float
    fill_price: float
    remaining_quantity: float
    provenance: PricingProvenanceEnum
    bid: float | None
    ask: float | None
    spread: float | None
    slippage: float
    status: OrderStatusEnum
    rejection_reason: str | None = None
    notes: str | None = None


def _result(
    *,
    status: OrderStatusEnum,
    quantity: float,
    quote: MarketQuote | None,
    reason: str | None = None,
    notes: str | None = None,
    provenance: PricingProvenanceEnum = PricingProvenanceEnum.UNAVAILABLE,
) -> SimulatedFillResult:
    spread = (
        quote.ask - quote.bid
        if quote is not None
        and quote.bid is not None
        and quote.ask is not None
        and quote.bid > 0
        and quote.ask > 0
        else None
    )
    return SimulatedFillResult(
        executable=False,
        fill_quantity=0.0,
        fill_price=0.0,
        remaining_quantity=quantity,
        provenance=provenance,
        bid=quote.bid if quote else None,
        ask=quote.ask if quote else None,
        spread=round(spread, 8) if spread is not None else None,
        slippage=0.0,
        status=status,
        rejection_reason=reason,
        notes=notes,
    )


def _round_adverse(price: float, side: str, tick: float) -> float:
    units = Decimal(str(price)) / Decimal(str(tick))
    rounding = ROUND_CEILING if side == "BUY" else ROUND_FLOOR
    return float(units.to_integral_value(rounding=rounding) * Decimal(str(tick)))


def evaluate_order_fill(
    *,
    side: OrderSideEnum | str,
    order_type: OrderTypeEnum | str = OrderTypeEnum.MARKET,
    quantity: float,
    limit_price: float | None = None,
    quote: MarketQuote | None = None,
    default_slippage_pct: float | None = None,
    allow_ltp_estimate: bool = True,
    max_quote_age_seconds: float = 60.0,
    now: datetime | None = None,
    instrument_tick: float = 0.05,
    one_sided_policy: Literal["reject", "ltp_with_widened_slippage"] = "reject",
    slippage_model: SlippageModel | None = None,
    latency_seconds: float = 0.0,
) -> SimulatedFillResult:
    """Evaluate the supplied quote; for latency, callers pass the quote observed at t+latency."""
    side_text = str(getattr(side, "value", side)).upper().split(".")[-1]
    type_text = str(getattr(order_type, "value", order_type)).upper().split(".")[-1]
    if side_text not in {"BUY", "SELL"}:
        raise ValueError("side must be BUY or SELL")
    if type_text not in {"MARKET", "LIMIT", "SL_LIMIT"}:
        raise ValueError(f"Unsupported fill order type: {type_text}")
    request_qty = float(quantity)
    if not math.isfinite(request_qty) or request_qty <= 0:
        return _result(
            status=OrderStatusEnum.REJECTED,
            quantity=max(0.0, request_qty) if math.isfinite(request_qty) else 0.0,
            quote=quote,
            reason="Requested quantity must be greater than zero and finite",
        )
    if not math.isfinite(instrument_tick) or instrument_tick <= 0:
        raise ValueError("instrument_tick must be finite and greater than zero")
    if not math.isfinite(max_quote_age_seconds) or max_quote_age_seconds < 0:
        raise ValueError("max_quote_age_seconds must be finite and non-negative")
    if not math.isfinite(latency_seconds) or latency_seconds < 0:
        raise ValueError("latency_seconds must be finite and non-negative")
    if one_sided_policy not in {"reject", "ltp_with_widened_slippage"}:
        raise ValueError("Unsupported one_sided_policy")
    if quote is None:
        return _result(
            status=OrderStatusEnum.REJECTED,
            quantity=request_qty,
            quote=None,
            reason="Market quote unavailable for contract",
        )

    if quote.is_stale:
        return _result(
            status=OrderStatusEnum.REJECTED,
            quantity=request_qty,
            quote=quote,
            reason=f"Stale market data: {quote.stale_reason or 'Quote timestamp expired'}",
        )
    check_time = now or datetime.now(UTC)
    if quote.timestamp is not None:
        age = quote.age_seconds(check_time)
        if age is None:
            return _result(
                status=OrderStatusEnum.REJECTED,
                quantity=request_qty,
                quote=quote,
                reason="Quote timestamp is invalid or naive",
            )
        if age < 0 or age > max_quote_age_seconds:
            return _result(
                status=OrderStatusEnum.REJECTED,
                quantity=request_qty,
                quote=quote,
                reason=f"Quote is stale: age {age:.3f}s exceeds {max_quote_age_seconds:.3f}s",
            )

    bid, ask = quote.bid, quote.ask
    if bid is not None and ask is not None and bid > 0 and ask > 0 and bid > ask:
        return _result(
            status=OrderStatusEnum.REJECTED,
            quantity=request_qty,
            quote=quote,
            reason=f"Invalid crossed market: bid ({bid}) > ask ({ask})",
        )
    limit_value: float | None = None
    if bid is None or bid <= 0 or ask is None or ask <= 0:
        if one_sided_policy != "ltp_with_widened_slippage" or not allow_ltp_estimate:
            return _result(
                status=OrderStatusEnum.REJECTED,
                quantity=request_qty,
                quote=quote,
                reason="One-sided or missing book rejected by pricing policy",
            )
        if quote.ltp is None or quote.ltp <= 0:
            return _result(
                status=OrderStatusEnum.REJECTED,
                quantity=request_qty,
                quote=quote,
                reason="LTP estimate unavailable",
            )
        if type_text in {"LIMIT", "SL_LIMIT"}:
            if limit_price is None or not math.isfinite(limit_price) or limit_price <= 0:
                return _result(
                    status=OrderStatusEnum.REJECTED,
                    quantity=request_qty,
                    quote=quote,
                    reason="A positive finite limit_price is required",
                )
            would_cross = quote.ltp <= limit_price if side_text == "BUY" else quote.ltp >= limit_price
            if not would_cross:
                return _result(
                    status=OrderStatusEnum.OPEN,
                    quantity=request_qty,
                    quote=quote,
                    notes="Pending LTP-estimated limit; limit condition not met",
                    provenance=PricingProvenanceEnum.ACTUAL_LTP_ESTIMATE,
                )
        model = slippage_model
        if model is None:
            if default_slippage_pct is None:
                return _result(
                    status=OrderStatusEnum.REJECTED,
                    quantity=request_qty,
                    quote=quote,
                    reason="LTP estimate requires an explicitly configured slippage model",
                )
            model = SlippageModel(
                mode="percent",
                value=default_slippage_pct,
                min_tick=instrument_tick,
            )
        try:
            estimated_price = apply_slippage(
                side_text,
                quote.ltp,
                quote=(
                    {"bid": bid, "ask": ask}
                    if bid is not None and ask is not None
                    else None
                ),
                model=model,
            )
        except ValueError as exc:
            return _result(
                status=OrderStatusEnum.REJECTED,
                quantity=request_qty,
                quote=quote,
                reason=f"Unable to apply LTP slippage model: {exc}",
            )
        return SimulatedFillResult(
            executable=True,
            fill_quantity=request_qty,
            fill_price=estimated_price,
            remaining_quantity=0.0,
            provenance=PricingProvenanceEnum.ACTUAL_LTP_ESTIMATE,
            bid=bid,
            ask=ask,
            spread=None,
            slippage=round(abs(estimated_price - quote.ltp), 8),
            status=OrderStatusEnum.FILLED,
            notes=f"Estimated from LTP with configured slippage; quote latency={latency_seconds}s",
        )

    if type_text in {"LIMIT", "SL_LIMIT"}:
        if limit_price is None or not math.isfinite(limit_price) or limit_price <= 0:
            return _result(
                status=OrderStatusEnum.REJECTED,
                quantity=request_qty,
                quote=quote,
                reason="A positive finite limit_price is required",
                provenance=PricingProvenanceEnum.ACTUAL_BID_ASK,
            )
        limit_value = float(limit_price)
        if (side_text == "BUY" and ask > limit_price) or (
            side_text == "SELL" and bid < limit_price
        ):
            return _result(
                status=OrderStatusEnum.OPEN,
                quantity=request_qty,
                quote=quote,
                notes="Limit condition not met",
                provenance=PricingProvenanceEnum.ACTUAL_BID_ASK,
            )

    if side_text == "BUY":
        levels = sorted(quote.depth_asks, key=lambda level: level.price)
        if (
            not levels
            and ask is not None
            and ask > 0
            and quote.ask_qty is not None
            and quote.ask_qty > 0
        ):
            levels = [MarketDepthLevel(ask, quote.ask_qty)]
        best_price = ask
    else:
        levels = sorted(quote.depth_bids, key=lambda level: level.price, reverse=True)
        if (
            not levels
            and bid is not None
            and bid > 0
            and quote.bid_qty is not None
            and quote.bid_qty > 0
        ):
            levels = [MarketDepthLevel(bid, quote.bid_qty)]
        best_price = bid
    if not levels:
        return _result(
            status=OrderStatusEnum.REJECTED,
            quantity=request_qty,
            quote=quote,
            reason="No executable market depth available on the target side",
            provenance=PricingProvenanceEnum.ACTUAL_BID_ASK,
        )

    remaining = request_qty
    filled = 0.0
    value = 0.0
    for level in levels:
        if type_text in {"LIMIT", "SL_LIMIT"}:
            if limit_value is None:
                raise RuntimeError("Validated limit order lost its limit price")
            if side_text == "BUY" and level.price > limit_value:
                break
            if side_text == "SELL" and level.price < limit_value:
                break
        consumed = min(remaining, level.quantity)
        filled += consumed
        value += consumed * level.price
        remaining -= consumed
        if remaining <= 1e-12:
            remaining = 0.0
            break
    if filled <= 0:
        return _result(
            status=OrderStatusEnum.OPEN,
            quantity=request_qty,
            quote=quote,
            notes="No depth level satisfies the order price",
            provenance=PricingProvenanceEnum.ACTUAL_BID_ASK,
        )
    vwap = value / filled
    fill_price = _round_adverse(vwap, side_text, instrument_tick)
    slippage = max(0.0, vwap - best_price) if side_text == "BUY" else max(0.0, best_price - vwap)
    return SimulatedFillResult(
        executable=True,
        fill_quantity=filled,
        fill_price=fill_price,
        remaining_quantity=remaining,
        provenance=PricingProvenanceEnum.ACTUAL_BID_ASK,
        bid=bid,
        ask=ask,
        spread=round(ask - bid, 8),
        slippage=round(slippage, 8),
        status=OrderStatusEnum.FILLED if remaining == 0 else OrderStatusEnum.PARTIALLY_FILLED,
        notes=(
            f"Filled {filled:g} across depth at VWAP {vwap:.8g}; "
            f"quote latency={latency_seconds}s"
        ),
    )
