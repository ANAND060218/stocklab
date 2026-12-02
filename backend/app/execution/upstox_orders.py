"""Small Upstox V3 order client used only by explicitly enabled live strategies."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import httpx

from backend.app.core.config import settings
from backend.app.market_data.upstox_history import INSTRUMENT_KEYS


UPSTOX_ORDER_URL = "https://api-hft.upstox.com"
UPSTOX_ORDER_STATUS_URL = "https://api.upstox.com/v2"


class UpstoxOrderError(RuntimeError):
    """Raised when an Upstox order cannot be safely submitted or reconciled."""


def resolve_equity_instrument(symbol: str) -> str:
    instrument_key = INSTRUMENT_KEYS.get(symbol.strip().upper())
    if not instrument_key or not instrument_key.startswith("NSE_EQ|"):
        raise UpstoxOrderError(
            f"Live orders currently support configured NSE cash equities only; {symbol} is not one."
        )
    return instrument_key


def validate_live_order(symbol: str, quantity: int, price: float) -> str:
    if not settings.ENABLE_LIVE_TRADING:
        raise UpstoxOrderError(
            "Live order placement is disabled. Set ENABLE_LIVE_TRADING=true in the backend environment "
            "only after verifying your Upstox account and risk limits."
        )
    if not settings.UPSTOX_ACCESS_TOKEN:
        raise UpstoxOrderError("UPSTOX_ACCESS_TOKEN is not configured for live order placement.")
    if quantity < 1 or quantity > settings.LIVE_MAX_ORDER_QUANTITY:
        raise UpstoxOrderError(
            f"Live order quantity must be between 1 and {settings.LIVE_MAX_ORDER_QUANTITY}."
        )
    if quantity * price > settings.LIVE_MAX_ORDER_NOTIONAL:
        raise UpstoxOrderError(
            f"Live order notional exceeds the configured ₹{settings.LIVE_MAX_ORDER_NOTIONAL:,.0f} limit."
        )
    return resolve_equity_instrument(symbol)


async def place_market_order(
    symbol: str,
    side: str,
    quantity: int,
    price: float,
    client_order_id: str | None = None,
) -> dict[str, Any]:
    instrument_key = validate_live_order(symbol, quantity, price)
    if side not in {"BUY", "SELL"}:
        raise UpstoxOrderError("Live order side must be BUY or SELL.")

    client_order_id = client_order_id or str(uuid4())
    payload = {
        "quantity": quantity,
        "product": "I",
        "validity": "DAY",
        "price": 0,
        "tag": client_order_id[:20],
        "instrument_token": instrument_key,
        "order_type": "MARKET",
        "transaction_type": side,
        "disclosed_quantity": 0,
        "trigger_price": 0,
        "is_amo": False,
        "slice": False,
        "market_protection": 0,
    }

    try:
        async with httpx.AsyncClient(
            base_url=UPSTOX_ORDER_URL,
            timeout=15.0,
            headers={
                "Authorization": f"Bearer {settings.UPSTOX_ACCESS_TOKEN}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        ) as client:
            response = await client.post("/v3/order/place", json=payload)
    except httpx.HTTPError as exc:
        raise UpstoxOrderError("Could not connect to the Upstox order API.") from exc

    try:
        result = response.json()
    except ValueError as exc:
        raise UpstoxOrderError(
            f"Upstox returned a non-JSON order response (HTTP {response.status_code})."
        ) from exc

    if response.status_code >= 400 or result.get("status") != "success":
        detail = result.get("errors") or result.get("message") or result.get("error")
        raise UpstoxOrderError(
            f"Upstox rejected the order (HTTP {response.status_code}): {detail or 'unknown error'}"
        )

    data = result.get("data") or {}
    order_id = data.get("order_id")
    if not order_id:
        raise UpstoxOrderError("Upstox accepted the request without returning an order ID.")
    return {
        "broker_order_id": str(order_id),
        "client_order_id": client_order_id,
        "instrument_key": instrument_key,
        "side": side,
        "quantity": quantity,
        "status": "PENDING",
    }


async def get_order_status(order_id: str) -> dict[str, Any]:
    if not settings.UPSTOX_ACCESS_TOKEN:
        raise UpstoxOrderError("UPSTOX_ACCESS_TOKEN is not configured for order reconciliation.")

    try:
        async with httpx.AsyncClient(
            base_url=UPSTOX_ORDER_STATUS_URL,
            timeout=15.0,
            headers={
                "Authorization": f"Bearer {settings.UPSTOX_ACCESS_TOKEN}",
                "Accept": "application/json",
            },
        ) as client:
            response = await client.get("/v2/order/details", params={"order_id": order_id})
    except httpx.HTTPError as exc:
        raise UpstoxOrderError("Could not connect to the Upstox order-status API.") from exc

    try:
        result = response.json()
    except ValueError as exc:
        raise UpstoxOrderError(
            f"Upstox returned a non-JSON order-status response (HTTP {response.status_code})."
        ) from exc

    if response.status_code >= 400 or result.get("status") != "success":
        detail = result.get("errors") or result.get("message") or result.get("error")
        raise UpstoxOrderError(
            f"Upstox order-status request failed (HTTP {response.status_code}): "
            f"{detail or 'unknown error'}"
        )

    data = result.get("data") or {}
    if isinstance(data, list):
        data = data[0] if data else {}
    if not isinstance(data, dict):
        raise UpstoxOrderError("Upstox returned an invalid order-status payload.")
    return data
