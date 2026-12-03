"""Trade-ledger normalization and reconciliation."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

RECONCILIATION_TOLERANCE = 0.01


class ReconciliationError(ValueError):
    """Raised when reported trade P&L does not reconcile to its components."""


def normalize_trade_ledger(
    trade: Mapping[str, Any],
    *,
    tolerance: float = RECONCILIATION_TOLERANCE,
) -> dict[str, Any]:
    """Copy a ledger row and enforce ``net = gross - slippage - charges``.

    Missing net P&L is derived from the supplied components. Missing gross,
    slippage, or charges are rejected rather than being treated as zero.
    """
    if not math.isfinite(float(tolerance)) or tolerance < 0:
        raise ValueError("tolerance must be a finite non-negative number.")
    required = ("gross_pnl", "slippage", "charges")
    missing = [field for field in required if field not in trade or trade[field] is None]
    if missing:
        raise ReconciliationError(
            "Cannot reconcile trade ledger; required fields are missing: "
            + ", ".join(missing)
        )
    gross = _number(trade["gross_pnl"], "gross_pnl")
    slippage = _number(trade["slippage"], "slippage")
    charges = _number(trade["charges"], "charges")
    if slippage < 0 or charges < 0:
        raise ReconciliationError("slippage and charges must be non-negative costs.")

    expected_net = gross - slippage - charges
    reported_net = trade.get("net_pnl")
    if reported_net is not None:
        actual_net = _number(reported_net, "net_pnl")
        if abs(actual_net - expected_net) > tolerance:
            raise ReconciliationError(
                f"net_pnl {actual_net} does not reconcile to {expected_net} "
                f"within tolerance {tolerance}."
            )
    else:
        actual_net = expected_net

    normalized = dict(trade)
    normalized.update(
        gross_pnl=gross,
        slippage=slippage,
        charges=charges,
        net_pnl=actual_net,
    )
    return normalized


def _number(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise ReconciliationError(f"{name} must be a finite number.")
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ReconciliationError(f"{name} must be a finite number.") from exc
    if not math.isfinite(result):
        raise ReconciliationError(f"{name} must be a finite number.")
    return result
