"""
Paper Trading Market Pricing and Fill Simulation Engine.

Enforces realistic bid/ask execution, liquidity depth constraints,
explicit pricing provenance, and limit order matching rules.

Pricing Provenance:
- ACTUAL_BID_ASK: Real bid/ask prices with depth liquidity.
- ACTUAL_LTP_ESTIMATE: Fallback to last traded price with configured slippage.
- HISTORICAL_OHLC_ESTIMATE: Historical candle estimate (backtesting).
- UNAVAILABLE: Missing or stale market quote; cannot execute.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import math
from typing import Any

from backend.app.models.enums import (
    OrderStatusEnum,
    OrderSideEnum,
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
    timestamp: datetime | None = None
    is_stale: bool = False
    stale_reason: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MarketQuote:
        if not isinstance(data, dict):
            return cls(instrument_key="", is_stale=True, stale_reason="Invalid quote object")
        
        inst_key = str(data.get("instrument_key") or data.get("key") or "")
        symbol = data.get("symbol")
        ltp = _to_float(data.get("ltp") or data.get("last_price") or data.get("price"))
        bid = _to_float(data.get("bid") or data.get("best_bid"))
        ask = _to_float(data.get("ask") or data.get("best_ask"))
        bid_qty = _to_float(data.get("bid_qty") or data.get("bid_quantity") or data.get("buy_quantity"))
        ask_qty = _to_float(data.get("ask_qty") or data.get("ask_quantity") or data.get("sell_quantity"))

        # Parse depth if available
        depth = data.get("depth") or {}
        bids_raw = depth.get("buy") or depth.get("bids") or data.get("depth_bids") or []
        asks_raw = depth.get("sell") or depth.get("asks") or data.get("depth_asks") or []

        depth_bids = []
        for b in bids_raw:
            p = _to_float(b.get("price") if isinstance(b, dict) else (b[0] if isinstance(b, (list, tuple)) else None))
            q = _to_float(b.get("quantity") if isinstance(b, dict) else (b[1] if isinstance(b, (list, tuple)) else None))
            if p is not None and p > 0 and q is not None and q > 0:
                depth_bids.append(MarketDepthLevel(price=p, quantity=q, orders=int(b.get("orders", 1) if isinstance(b, dict) else 1)))

        depth_asks = []
        for a in asks_raw:
            p = _to_float(a.get("price") if isinstance(a, dict) else (a[0] if isinstance(a, (list, tuple)) else None))
            q = _to_float(a.get("quantity") if isinstance(a, dict) else (a[1] if isinstance(a, (list, tuple)) else None))
            if p is not None and p > 0 and q is not None and q > 0:
                depth_asks.append(MarketDepthLevel(price=p, quantity=q, orders=int(a.get("orders", 1) if isinstance(a, dict) else 1)))

        if not bid and depth_bids:
            bid = depth_bids[0].price
        if not bid_qty and depth_bids:
            bid_qty = sum(b.quantity for b in depth_bids)
        if not ask and depth_asks:
            ask = depth_asks[0].price
        if not ask_qty and depth_asks:
            ask_qty = sum(a.quantity for a in depth_asks)

        is_stale = bool(data.get("is_stale", False))
        stale_reason = data.get("stale_reason")

        return cls(
            instrument_key=inst_key,
            symbol=symbol,
            ltp=ltp,
            bid=bid,
            ask=ask,
            bid_qty=bid_qty,
            ask_qty=ask_qty,
            depth_bids=depth_bids,
            depth_asks=depth_asks,
            timestamp=data.get("timestamp"),
            is_stale=is_stale,
            stale_reason=stale_reason,
        )


def _to_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
        return f if math.isfinite(f) else None
    except (ValueError, TypeError):
        return None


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


def evaluate_order_fill(
    *,
    side: OrderSideEnum | str,
    order_type: OrderTypeEnum | str = OrderTypeEnum.MARKET,
    quantity: float,
    limit_price: float | None = None,
    quote: MarketQuote | None = None,
    default_slippage_pct: float = 0.05,
    allow_ltp_estimate: bool = True,
    max_quote_age_seconds: float = 60.0,
) -> SimulatedFillResult:
    """
    Simulates order execution against current market depth / quotes.
    
    Adheres strictly to the following rules:
    - Never executes if quote is missing, stale, or prices are non-positive.
    - Validates bid/ask consistency (rejects crossed markets where bid > ask).
    - For MARKET BUY: executes against Ask price and Ask liquidity.
    - For MARKET SELL: executes against Bid price and Bid liquidity.
    - Partial fills if requested quantity exceeds available depth.
    - Explicit provenance: ACTUAL_BID_ASK or ACTUAL_LTP_ESTIMATE.
    - Never labels an LTP estimate as confirmed bid/ask.
    - For LIMIT orders: checks whether ask <= limit (BUY) or bid >= limit (SELL).
    """
    side_str = (side.value if hasattr(side, "value") else str(side)).upper()
    if "." in side_str:
        side_str = side_str.split(".")[-1]

    order_type_str = (order_type.value if hasattr(order_type, "value") else str(order_type)).upper()
    if "." in order_type_str:
        order_type_str = order_type_str.split(".")[-1]

    req_qty = max(0.0, float(quantity))

    if req_qty <= 0:
        return SimulatedFillResult(
            executable=False,
            fill_quantity=0.0,
            fill_price=0.0,
            remaining_quantity=0.0,
            provenance=PricingProvenanceEnum.UNAVAILABLE,
            bid=None,
            ask=None,
            spread=None,
            slippage=0.0,
            status=OrderStatusEnum.REJECTED,
            rejection_reason="Requested quantity must be greater than zero",
        )

    # 1. Missing Quote Check
    if quote is None:
        return SimulatedFillResult(
            executable=False,
            fill_quantity=0.0,
            fill_price=0.0,
            remaining_quantity=req_qty,
            provenance=PricingProvenanceEnum.UNAVAILABLE,
            bid=None,
            ask=None,
            spread=None,
            slippage=0.0,
            status=OrderStatusEnum.REJECTED,
            rejection_reason="Market quote unavailable for contract",
        )

    # 2. Stale Quote Check
    if quote.is_stale:
        return SimulatedFillResult(
            executable=False,
            fill_quantity=0.0,
            fill_price=0.0,
            remaining_quantity=req_qty,
            provenance=PricingProvenanceEnum.UNAVAILABLE,
            bid=quote.bid,
            ask=quote.ask,
            spread=None,
            slippage=0.0,
            status=OrderStatusEnum.REJECTED,
            rejection_reason=f"Stale market data: {quote.stale_reason or 'Quote timestamp expired'}",
        )

    # 3. Invalid Bid/Ask (Crossed Book Check)
    if quote.bid is not None and quote.ask is not None:
        if quote.bid > 0 and quote.ask > 0 and quote.bid > quote.ask:
            return SimulatedFillResult(
                executable=False,
                fill_quantity=0.0,
                fill_price=0.0,
                remaining_quantity=req_qty,
                provenance=PricingProvenanceEnum.UNAVAILABLE,
                bid=quote.bid,
                ask=quote.ask,
                spread=round(quote.ask - quote.bid, 2),
                slippage=0.0,
                status=OrderStatusEnum.REJECTED,
                rejection_reason=f"Invalid crossed market depth: bid ({quote.bid}) > ask ({quote.ask})",
            )

    has_bid_ask = (
        quote.bid is not None and quote.bid > 0 and
        quote.ask is not None and quote.ask > 0
    )
    spread = round(quote.ask - quote.bid, 2) if has_bid_ask else None

    # 4. Check for Actual Bid/Ask Execution
    if (side_str == "BUY" and quote.ask is not None and quote.ask > 0) or (
        side_str == "SELL" and quote.bid is not None and quote.bid > 0
    ):
        target_price = quote.ask if side_str == "BUY" else quote.bid
        available_qty = quote.ask_qty if side_str == "BUY" else quote.bid_qty

        # Limit order condition
        if order_type_str in {"LIMIT", "SL_LIMIT"}:
            if limit_price is None or limit_price <= 0:
                return SimulatedFillResult(
                    executable=False,
                    fill_quantity=0.0,
                    fill_price=0.0,
                    remaining_quantity=req_qty,
                    provenance=PricingProvenanceEnum.UNAVAILABLE,
                    bid=quote.bid,
                    ask=quote.ask,
                    spread=spread,
                    slippage=0.0,
                    status=OrderStatusEnum.REJECTED,
                    rejection_reason="Limit price must be specified for LIMIT orders",
                )
            if side_str == "BUY" and target_price > limit_price:
                # Ask is higher than limit: order remains open / pending
                return SimulatedFillResult(
                    executable=False,
                    fill_quantity=0.0,
                    fill_price=0.0,
                    remaining_quantity=req_qty,
                    provenance=PricingProvenanceEnum.ACTUAL_BID_ASK,
                    bid=quote.bid,
                    ask=quote.ask,
                    spread=spread,
                    slippage=0.0,
                    status=OrderStatusEnum.OPEN,
                    notes=f"Pending limit: Ask ({target_price}) > Limit ({limit_price})",
                )
            if side_str == "SELL" and target_price < limit_price:
                # Bid is lower than limit: order remains open / pending
                return SimulatedFillResult(
                    executable=False,
                    fill_quantity=0.0,
                    fill_price=0.0,
                    remaining_quantity=req_qty,
                    provenance=PricingProvenanceEnum.ACTUAL_BID_ASK,
                    bid=quote.bid,
                    ask=quote.ask,
                    spread=spread,
                    slippage=0.0,
                    status=OrderStatusEnum.OPEN,
                    notes=f"Pending limit: Bid ({target_price}) < Limit ({limit_price})",
                )

        # Check liquidity depth
        if available_qty is not None and available_qty <= 0:
            return SimulatedFillResult(
                executable=False,
                fill_quantity=0.0,
                fill_price=0.0,
                remaining_quantity=req_qty,
                provenance=PricingProvenanceEnum.ACTUAL_BID_ASK,
                bid=quote.bid,
                ask=quote.ask,
                spread=spread,
                slippage=0.0,
                status=OrderStatusEnum.REJECTED if order_type_str == "MARKET" else OrderStatusEnum.OPEN,
                rejection_reason="No executable market depth available on target side",
            )

        fill_qty = min(req_qty, available_qty) if available_qty is not None else req_qty
        rem_qty = req_qty - fill_qty
        status = OrderStatusEnum.FILLED if rem_qty <= 0 else OrderStatusEnum.PARTIALLY_FILLED

        # Slippage vs LTP if known
        slippage = 0.0
        if quote.ltp is not None and quote.ltp > 0:
            if side_str == "BUY":
                slippage = max(0.0, round(target_price - quote.ltp, 4))
            else:
                slippage = max(0.0, round(quote.ltp - target_price, 4))

        return SimulatedFillResult(
            executable=True,
            fill_quantity=fill_qty,
            fill_price=round(target_price, 2),
            remaining_quantity=rem_qty,
            provenance=PricingProvenanceEnum.ACTUAL_BID_ASK,
            bid=quote.bid,
            ask=quote.ask,
            spread=spread,
            slippage=slippage,
            status=status,
            notes=f"Filled via confirmed {side_str} book depth",
        )

    # 5. Fallback to LTP Estimate if enabled and LTP exists
    if allow_ltp_estimate and quote.ltp is not None and quote.ltp > 0:
        base_ltp = quote.ltp

        # Limit order check against LTP
        if order_type_str in {"LIMIT", "SL_LIMIT"}:
            if limit_price is None or limit_price <= 0:
                return SimulatedFillResult(
                    executable=False,
                    fill_quantity=0.0,
                    fill_price=0.0,
                    remaining_quantity=req_qty,
                    provenance=PricingProvenanceEnum.UNAVAILABLE,
                    bid=None,
                    ask=None,
                    spread=None,
                    slippage=0.0,
                    status=OrderStatusEnum.REJECTED,
                    rejection_reason="Limit price must be specified for LIMIT orders",
                )
            if side_str == "BUY" and base_ltp > limit_price:
                return SimulatedFillResult(
                    executable=False,
                    fill_quantity=0.0,
                    fill_price=0.0,
                    remaining_quantity=req_qty,
                    provenance=PricingProvenanceEnum.ACTUAL_LTP_ESTIMATE,
                    bid=None,
                    ask=None,
                    spread=None,
                    slippage=0.0,
                    status=OrderStatusEnum.OPEN,
                    notes=f"Pending limit: LTP ({base_ltp}) > Limit ({limit_price})",
                )
            if side_str == "SELL" and base_ltp < limit_price:
                return SimulatedFillResult(
                    executable=False,
                    fill_quantity=0.0,
                    fill_price=0.0,
                    remaining_quantity=req_qty,
                    provenance=PricingProvenanceEnum.ACTUAL_LTP_ESTIMATE,
                    bid=None,
                    ask=None,
                    spread=None,
                    slippage=0.0,
                    status=OrderStatusEnum.OPEN,
                    notes=f"Pending limit: LTP ({base_ltp}) < Limit ({limit_price})",
                )

        # Apply configurable slippage model
        slip_pct = max(0.0, float(default_slippage_pct))
        slip_mult = (1.0 + (slip_pct / 100.0)) if side_str == "BUY" else (1.0 - (slip_pct / 100.0))
        est_fill_price = round(base_ltp * slip_mult, 2)
        slippage = abs(round(est_fill_price - base_ltp, 4))

        return SimulatedFillResult(
            executable=True,
            fill_quantity=req_qty,
            fill_price=est_fill_price,
            remaining_quantity=0.0,
            provenance=PricingProvenanceEnum.ACTUAL_LTP_ESTIMATE,
            bid=None,
            ask=None,
            spread=None,
            slippage=slippage,
            status=OrderStatusEnum.FILLED,
            notes="Estimated fill using live LTP and configured slippage model (depth unavailable)",
        )

    # 6. Market data insufficient
    return SimulatedFillResult(
        executable=False,
        fill_quantity=0.0,
        fill_price=0.0,
        remaining_quantity=req_qty,
        provenance=PricingProvenanceEnum.UNAVAILABLE,
        bid=None,
        ask=None,
        spread=None,
        slippage=0.0,
        status=OrderStatusEnum.REJECTED,
        rejection_reason="Insufficient market data: neither bid/ask depth nor valid LTP is available",
    )
