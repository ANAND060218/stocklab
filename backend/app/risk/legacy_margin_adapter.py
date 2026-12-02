"""Compatibility margin calculation used by historical backtest callers."""

from __future__ import annotations

import math
from typing import Any


def calculate_margin_requirement(
    legs: list[dict[str, Any]],
    *,
    spot: float | None = None,
    config: dict[str, Any] | None = None,
    provider_margin: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Calculate configured margin and identify unconfigured approximations."""
    if provider_margin is not None:
        if provider_margin.get("historical"):
            raise ValueError(
                "Current Upstox margin cannot be used as historical backtest margin."
            )
        if "final_margin" not in provider_margin:
            raise ValueError("provider_margin must contain Upstox final_margin.")
        return {
            "required": float(provider_margin.get("required_margin", 0.0) or 0.0),
            "final": float(provider_margin["final_margin"]),
            "components": provider_margin.get("margins") or [],
            "status": "current_provider",
            "source": "upstox_api",
            "historical": False,
            "unconfigured_legs": [],
        }
    settings = config or {}
    total = 0.0
    components: list[dict[str, Any]] = []
    unconfigured: list[str] = []
    for index, leg in enumerate(legs):
        action = str(leg.get("action", "Buy")).upper()
        segment = str(leg.get("segment", "Option")).lower()
        quantity = int(leg.get("qty", 0) or 0)
        price = float(leg.get("entry_market_price", leg.get("entry_premium", 0)) or 0)
        notional = abs(price * quantity)
        if action == "BUY" and segment in {"option", "equity"}:
            required = notional
            source = "premium_notional"
        else:
            per_lot = leg.get("margin_per_lot", settings.get("margin_per_lot"))
            margin_percent = leg.get("margin_percent", settings.get("margin_percent"))
            lots = int(leg.get("lots", 1) or 1)
            if per_lot is not None:
                required = float(per_lot) * lots
                source = "configured_per_lot"
            elif margin_percent is not None:
                base = abs(float(spot or 0) * quantity) if segment == "futures" else notional
                required = base * float(margin_percent) / 100.0
                source = "configured_percent"
            else:
                required = 0.0
                source = "unconfigured"
                unconfigured.append(f"leg[{index}] {segment} {action}")
        if required < 0 or not math.isfinite(required):
            raise ValueError(f"Invalid margin requirement for leg[{index}].")
        total += required
        components.append({
            "leg_index": index,
            "required": round(required, 8),
            "source": source,
        })
    return {
        "required": round(total, 8),
        "components": components,
        "status": "approximate" if unconfigured else "configured",
        "unconfigured_legs": unconfigured,
    }
