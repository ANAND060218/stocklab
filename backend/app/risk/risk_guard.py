"""Per-strategy risk checks, bounded auditing, and serializable emergency state."""

from __future__ import annotations

import logging
import math
import uuid
from collections import deque
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from enum import Enum
from typing import Any, TypeGuard

from .margin_calculator import MarginCalculator, MarginParameterUnavailable
from .models import (
    MarginEstimate,
    PortfolioRiskMetrics,
    PositionRiskMetrics,
    RiskDecisionRecord,
    RiskGuardCheckResult,
    RiskGuardStatus,
    RiskLimitsConfig,
)

logger = logging.getLogger(__name__)
DEFAULT_AUDIT_CAPACITY = 1000


def _is_finite_number(value: Any) -> TypeGuard[int | float]:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _spread_errors(
    bid: Any,
    ask: Any,
    *,
    maximum_spread_pct: float,
    label: str,
) -> list[str]:
    if bid is None and ask is None:
        return []
    if (
        not _is_finite_number(bid)
        or not _is_finite_number(ask)
        or bid <= 0
        or ask <= 0
    ):
        return [f"{label} bid and ask must both be positive finite values"]
    if bid > ask:
        return [f"{label} Crossed market: bid {bid:g} > ask {ask:g}"]
    spread_pct = (ask - bid) / ((ask + bid) / 2) * 100
    if spread_pct > maximum_spread_pct:
        return [
            f"{label} spread ({spread_pct:.2f}%) exceeds limit ({maximum_spread_pct:g}%)"
        ]
    return []


class RiskAction(str, Enum):
    HALT = "HALT"
    FORCE_EXIT_ALL = "FORCE_EXIT_ALL"
    NONE = "NONE"


class RiskGuard:
    """Risk checks scoped to one strategy instance."""

    def __init__(
        self,
        limits: RiskLimitsConfig | None = None,
        *,
        audit_capacity: int = DEFAULT_AUDIT_CAPACITY,
        sink: Callable[[RiskDecisionRecord], None] | None = None,
    ) -> None:
        if audit_capacity <= 0:
            raise ValueError("audit_capacity must be greater than zero")
        self.limits = limits or RiskLimitsConfig()
        self.audit_log: deque[RiskDecisionRecord] = deque(maxlen=audit_capacity)
        self._order_hash_cache: dict[str, float] = {}
        self.is_halted = False
        self.halt_reason: str | None = None
        self._sink = sink

    def record_decision(
        self,
        strategy_id: str | int,
        action_type: str,
        result: RiskGuardCheckResult,
    ) -> RiskDecisionRecord:
        record = RiskDecisionRecord(
            decision_id=f"RISK-DEC-{uuid.uuid4().hex[:16]}",
            created_at=datetime.now(UTC).isoformat(),
            strategy_id=strategy_id,
            action_type=action_type,
            result=result,
        )
        self.audit_log.append(record)
        if self._sink is not None:
            self._sink(record)
        return record

    def halt_trading(self, reason: str) -> None:
        if not reason.strip():
            raise ValueError("A halt reason is required")
        self.is_halted = True
        self.halt_reason = reason
        logger.critical("Risk guard halted strategy: %s", reason)

    def resume_trading(self) -> None:
        self.is_halted = False
        self.halt_reason = None

    def evaluate_order(
        self,
        *,
        strategy_id: str | int,
        instrument_id: str | int,
        symbol: str,
        side: str,
        quantity: float,
        price: float | None,
        available_capital: float,
        daily_realized_pnl: float,
        daily_unrealized_pnl: float,
        open_positions: Sequence[PositionRiskMetrics] = (),
        legs: Sequence[dict[str, Any]] = (),
        margin_estimate: MarginEstimate | None = None,
        underlying_spot: float | None = None,
        instrument_type: str = "equity",
        option_type: str | None = None,
        strike: float | None = None,
        quote_timestamp: datetime | str | None = None,
        bid_price: float | None = None,
        ask_price: float | None = None,
        stop_loss: float | None = None,
        order_fingerprint: str | None = None,
        current_time: datetime | None = None,
    ) -> RiskGuardCheckResult:
        now = current_time or datetime.now(UTC)
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("current_time must be timezone-aware")
        errors: list[str] = []
        if not _is_finite_number(price) or price <= 0:
            errors.append("Order price must be explicitly supplied and greater than zero")
        if not _is_finite_number(quantity) or quantity <= 0:
            errors.append("Order quantity must be finite and greater than zero")
        if not _is_finite_number(available_capital) or available_capital < 0:
            errors.append("available_capital must be finite and non-negative")
        if not _is_finite_number(daily_realized_pnl) or not _is_finite_number(daily_unrealized_pnl):
            errors.append("Daily realized and unrealized PnL must be finite")
        for index, leg in enumerate(legs):
            leg_price = leg.get(
                "entry_fill_price",
                leg.get("price", leg.get("entry_price", leg.get("entry_premium"))),
            )
            if not _is_finite_number(leg_price) or leg_price <= 0:
                errors.append(f"Risk leg {index} price must be explicitly supplied and greater than zero")
        side_normalized = side.upper()
        if side_normalized not in {"BUY", "SELL", "LONG", "SHORT"}:
            errors.append(f"Unsupported order side: {side}")

        if self.is_halted:
            errors.append(f"Trading is HALTED: {self.halt_reason}")
            status = RiskGuardStatus.HALTED
        else:
            status = RiskGuardStatus.REJECTED

        fingerprint = order_fingerprint or f"{strategy_id}:{symbol}:{side}:{quantity}:{price}"
        now_ts = now.timestamp()
        expiry = now_ts - self.limits.duplicate_order_window_seconds
        self._order_hash_cache = {
            key: timestamp
            for key, timestamp in self._order_hash_cache.items()
            if timestamp > expiry
        }
        last_seen = self._order_hash_cache.get(fingerprint)
        if last_seen is not None and now_ts - last_seen < self.limits.duplicate_order_window_seconds:
            errors.append(
                f"Duplicate order detected within {self.limits.duplicate_order_window_seconds:g}s window"
            )

        safe_price = float(price) if _is_finite_number(price) else 0.0
        safe_quantity = float(quantity) if _is_finite_number(quantity) else 0.0
        safe_capital = float(available_capital) if _is_finite_number(available_capital) else 0.0
        daily_pnl = (
            float(daily_realized_pnl) + float(daily_unrealized_pnl)
            if _is_finite_number(daily_realized_pnl)
            and _is_finite_number(daily_unrealized_pnl)
            else 0.0
        )
        if daily_pnl <= -abs(self.limits.max_daily_loss):
            errors.append(
                f"Daily loss limit breached: current daily PnL {daily_pnl:.2f} "
                f"<= -{abs(self.limits.max_daily_loss):.2f}"
            )
        if len(open_positions) >= self.limits.max_open_trades:
            errors.append(
                f"Maximum open positions limit reached: {len(open_positions)} >= {self.limits.max_open_trades}"
            )

        if quote_timestamp is not None:
            try:
                quote_time = (
                    datetime.fromisoformat(quote_timestamp)
                    if isinstance(quote_timestamp, str)
                    else quote_timestamp
                )
                if quote_time.tzinfo is None or quote_time.utcoffset() is None:
                    errors.append("Quote timestamp must be timezone-aware")
                else:
                    age = (now - quote_time.astimezone(UTC)).total_seconds()
                    if age < 0 or age > self.limits.stale_feed_timeout_seconds:
                        errors.append(
                            f"Market quote is stale or from the future ({age:.1f}s; "
                            f"max {self.limits.stale_feed_timeout_seconds:g}s)"
                        )
            except (TypeError, ValueError):
                errors.append("Quote timestamp is invalid")

        errors.extend(
            _spread_errors(
                bid_price,
                ask_price,
                maximum_spread_pct=self.limits.max_spread_pct,
                label="Bid-Ask",
            )
        )
        for index, leg in enumerate(legs):
            errors.extend(
                _spread_errors(
                    leg.get("bid", leg.get("bid_price")),
                    leg.get("ask", leg.get("ask_price")),
                    maximum_spread_pct=self.limits.max_spread_pct,
                    label=f"Risk leg {index} bid-ask",
                )
            )

        estimated_margin: MarginEstimate | None = margin_estimate
        if not errors and estimated_margin is None:
            effective_legs = list(legs) if legs else [
                {
                    "instrument_type": instrument_type,
                    "side": side_normalized,
                    "quantity": quantity,
                    "price": price,
                    "option_type": option_type,
                    "strike": strike,
                    "entry_fill_price": price,
                }
            ]
            spot = underlying_spot or (price if instrument_type == "equity" else None)
            if spot is None or spot <= 0:
                errors.append("A positive underlying_spot is required to estimate derivative margin")
            else:
                try:
                    estimated_margin = MarginCalculator.estimate_margin(
                        effective_legs,
                        underlying=symbol,
                        effective_date=now.date(),
                        available_capital=available_capital,
                        underlying_spot=spot,
                    )
                except MarginParameterUnavailable as exc:
                    errors.append(f"Margin estimate unavailable: {exc}")
        if estimated_margin is not None:
            if estimated_margin.required > safe_capital:
                errors.append(
                    f"Insufficient margin: required {estimated_margin.required:.2f}, "
                    f"available {safe_capital:.2f}"
                )
            if safe_capital > 0 and (
                estimated_margin.required / safe_capital * 100
                > self.limits.max_capital_utilization_pct
            ):
                errors.append(
                    f"Capital utilization exceeds {self.limits.max_capital_utilization_pct:g}%"
                )

        if stop_loss is not None and safe_price > 0:
            if not _is_finite_number(stop_loss) or stop_loss <= 0:
                errors.append("stop_loss must be positive and finite")
            else:
                risk = abs(safe_price - stop_loss) * safe_quantity
                if risk > self.limits.max_loss_per_trade:
                    errors.append(
                        f"Stop-loss risk {risk:.2f} exceeds per-trade limit "
                        f"{self.limits.max_loss_per_trade:.2f}"
                    )

        current_exposure = sum(position.notional_exposure for position in open_positions)
        new_exposure = 0.0
        exposure_legs = list(legs) if legs else [{
            "instrument_type": instrument_type,
            "quantity": safe_quantity,
            "price": safe_price,
            "underlying_spot": underlying_spot,
        }]
        for index, leg in enumerate(exposure_legs):
            kind = str(leg.get("instrument_type", instrument_type)).lower()
            leg_quantity = abs(float(leg.get("quantity", leg.get("qty", safe_quantity)) or 0))
            if kind in {"option", "future", "futures"}:
                spot = leg.get("underlying_spot", underlying_spot)
                if not _is_finite_number(spot) or spot <= 0:
                    errors.append(
                        f"Underlying spot is required to calculate notional for risk leg {index}"
                    )
                    continue
                leg_notional = float(spot) * leg_quantity
            else:
                entry_price = leg.get(
                    "price", leg.get("entry_fill_price", leg.get("entry_price", safe_price))
                )
                if not _is_finite_number(entry_price) or entry_price < 0:
                    errors.append(f"Risk leg {index} requires a valid price for notional")
                    continue
                leg_notional = float(entry_price) * leg_quantity
            new_exposure += leg_notional
        if current_exposure + new_exposure > self.limits.max_position_exposure:
            errors.append(
                f"Portfolio exposure {current_exposure + new_exposure:.2f} exceeds "
                f"{self.limits.max_position_exposure:.2f}"
            )

        approved = not errors
        if approved:
            self._order_hash_cache[fingerprint] = now_ts
            status = RiskGuardStatus.APPROVED
        elif status != RiskGuardStatus.HALTED:
            status = RiskGuardStatus.REJECTED
        result = RiskGuardCheckResult(
            timestamp=now.isoformat(),
            status=status,
            approved=approved,
            rejection_reasons=errors,
            input_snapshot={
                "strategy_id": strategy_id,
                "instrument_id": instrument_id,
                "symbol": symbol,
                "side": side,
                "quantity": quantity,
                "price": price if _is_finite_number(price) else None,
                "available_capital": safe_capital,
                "daily_realized_pnl": daily_realized_pnl,
                "daily_unrealized_pnl": daily_unrealized_pnl,
            },
            evaluated_metrics={
                "required_margin": estimated_margin.required if estimated_margin else None,
                "premium_component": estimated_margin.premium_component if estimated_margin else None,
                "cash_component": estimated_margin.cash_component if estimated_margin else None,
                "hedge_benefit": estimated_margin.hedge_benefit if estimated_margin else None,
                "margin_basis": estimated_margin.basis if estimated_margin else None,
                "current_open_count": len(open_positions),
                "current_exposure": current_exposure,
                "new_exposure": new_exposure,
            },
        )
        self.record_decision(strategy_id, "ENTRY", result)
        return result

    def evaluate_in_trade(
        self,
        portfolio_metrics: PortfolioRiskMetrics,
        daily_pnl: float,
    ) -> list[RiskAction]:
        if not math.isfinite(daily_pnl):
            raise ValueError("daily_pnl must be finite")
        actions: list[RiskAction] = []
        if portfolio_metrics.current_drawdown_pct >= self.limits.emergency_drawdown_pct:
            self.halt_trading(
                f"Emergency drawdown {portfolio_metrics.current_drawdown_pct:.2f}% "
                f">= limit {self.limits.emergency_drawdown_pct:.2f}%"
            )
            actions.extend((RiskAction.HALT, RiskAction.FORCE_EXIT_ALL))
        elif daily_pnl <= -abs(self.limits.max_daily_loss):
            self.halt_trading(
                f"Daily loss {daily_pnl:.2f} <= limit -{abs(self.limits.max_daily_loss):.2f}"
            )
            actions.append(RiskAction.HALT)
        else:
            actions.append(RiskAction.NONE)
        return actions

    def evaluate_emergency_exit(
        self,
        portfolio_metrics: PortfolioRiskMetrics,
    ) -> tuple[bool, str | None]:
        actions = self.evaluate_in_trade(portfolio_metrics, portfolio_metrics.total_daily_pnl)
        return (
            RiskAction.FORCE_EXIT_ALL in actions,
            self.halt_reason if RiskAction.HALT in actions else None,
        )

    def to_dict(self) -> dict[str, Any]:
        return {"is_halted": self.is_halted, "halt_reason": self.halt_reason}

    @classmethod
    def from_dict(
        cls,
        state: dict[str, Any],
        *,
        limits: RiskLimitsConfig | None = None,
        audit_capacity: int = DEFAULT_AUDIT_CAPACITY,
        sink: Callable[[RiskDecisionRecord], None] | None = None,
    ) -> RiskGuard:
        if not isinstance(state, dict) or not isinstance(state.get("is_halted"), bool):
            raise TypeError("Risk guard state requires a boolean is_halted value")
        reason = state.get("halt_reason")
        if reason is not None and not isinstance(reason, str):
            raise ValueError("halt_reason must be a string or null")
        if state["is_halted"] and not reason:
            raise ValueError("A halted risk guard requires a halt_reason")
        guard = cls(limits, audit_capacity=audit_capacity, sink=sink)
        guard.is_halted = state["is_halted"]
        guard.halt_reason = reason
        return guard


class RiskGuardRegistry:
    """Owns an isolated risk guard for each strategy instance."""

    def __init__(
        self,
        *,
        audit_capacity: int = DEFAULT_AUDIT_CAPACITY,
        sink: Callable[[RiskDecisionRecord], None] | None = None,
    ) -> None:
        if audit_capacity <= 0:
            raise ValueError("audit_capacity must be greater than zero")
        self.audit_capacity = audit_capacity
        self.sink = sink
        self._guards: dict[str | int, RiskGuard] = {}

    def get(
        self,
        strategy_instance_id: str | int,
        limits: RiskLimitsConfig | None = None,
    ) -> RiskGuard:
        if strategy_instance_id not in self._guards:
            self._guards[strategy_instance_id] = RiskGuard(
                limits,
                audit_capacity=self.audit_capacity,
                sink=self.sink,
            )
        elif limits is not None and self._guards[strategy_instance_id].limits != limits:
            raise ValueError("Risk limits cannot be changed for an existing strategy instance")
        return self._guards[strategy_instance_id]
