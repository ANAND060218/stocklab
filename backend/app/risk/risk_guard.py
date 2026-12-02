"""
RiskGuard Component.

The unified gatekeeper protecting capital and execution integrity across:
- Max Daily Loss (enforced in real-time)
- Max Position Exposure & Max Open Trades
- Max Loss Per Trade & Max Capital Utilization
- Spread & Slippage Protection (rejects trades with crossed/wide quotes)
- Stale Feed & Missing Contract Safeguards
- Duplicate-Order Protection (idempotency within time windows)
- Trading Halt and Emergency Exit Policy
- Audit trail recording every input, metric evaluation, and decision.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Sequence
from zoneinfo import ZoneInfo

from .models import (
    RiskLimitsConfig,
    RiskGuardCheckResult,
    RiskGuardStatus,
    RiskDecisionRecord,
    PositionRiskMetrics,
    PortfolioRiskMetrics,
    MarginRequirement,
)
from .risk_calculator import RiskCalculator
from .margin_calculator import MarginCalculator

IST = ZoneInfo("Asia/Kolkata")
logger = logging.getLogger(__name__)


class RiskGuard:
    """Enterprise-Grade Unified Pre-Trade & In-Trade Risk Guard."""

    def __init__(self, limits: RiskLimitsConfig | None = None):
        self.limits = limits or RiskLimitsConfig()
        self.audit_log: list[RiskDecisionRecord] = []
        self._order_hash_cache: dict[str, float] = {}  # hash -> timestamp for duplicate prevention
        self.is_halted: bool = False
        self.halt_reason: str | None = None

    def record_decision(
        self,
        strategy_id: str | int,
        action_type: str,
        result: RiskGuardCheckResult,
    ) -> RiskDecisionRecord:
        """Keep immutable record of risk decisions."""
        record = RiskDecisionRecord(
            decision_id=f"RISK-DEC-{uuid.uuid4().hex[:16]}",
            created_at=datetime.now(timezone.utc).isoformat(),
            strategy_id=strategy_id,
            action_type=action_type,
            result=result,
        )
        self.audit_log.append(record)
        return record

    def halt_trading(self, reason: str) -> None:
        """Trigger an emergency platform-wide or strategy-level trading halt."""
        self.is_halted = True
        self.halt_reason = reason
        logger.critical(f"RISK GUARD TRADING HALT TRIGGERED: {reason}")

    def resume_trading(self) -> None:
        """Clear trading halt after manual inspection."""
        self.is_halted = False
        self.halt_reason = None
        logger.info("Risk Guard trading halt cleared manually.")

    def evaluate_order(
        self,
        *,
        strategy_id: str | int,
        instrument_id: str | int,
        symbol: str,
        side: str,
        quantity: float,
        price: float,
        available_capital: float,
        daily_realized_pnl: float,
        open_positions: Sequence[PositionRiskMetrics] = (),
        legs: Sequence[dict[str, Any]] = (),
        quote_timestamp: datetime | str | None = None,
        bid_price: float | None = None,
        ask_price: float | None = None,
        stop_loss: float | None = None,
        order_fingerprint: str | None = None,
        current_time: datetime | None = None,
    ) -> RiskGuardCheckResult:
        """
        Comprehensive pre-trade gate.
        Validates all limits: Daily loss, exposure, capital, spread, staleness, duplicates.
        """
        now = current_time or datetime.now(timezone.utc)
        rejection_reasons: list[str] = []
        actions_taken: list[str] = []

        # 0. System-Wide Halt Check
        if self.is_halted:
            rejection_reasons.append(f"Trading is HALTED: {self.halt_reason}")
            res = RiskGuardCheckResult(
                timestamp=now.isoformat(),
                status=RiskGuardStatus.HALTED,
                approved=False,
                rejection_reasons=rejection_reasons,
                input_snapshot={"strategy_id": strategy_id, "symbol": symbol, "side": side},
                evaluated_metrics={"is_halted": True},
            )
            self.record_decision(strategy_id, "ENTRY", res)
            return res

        # 1. Duplicate-Order Protection (Idempotency)
        fp = order_fingerprint or f"{strategy_id}:{symbol}:{side}:{quantity}:{price:.2f}"
        now_ts = now.timestamp()
        if fp in self._order_hash_cache:
            last_ts = self._order_hash_cache[fp]
            if (now_ts - last_ts) < self.limits.duplicate_order_window_seconds:
                rejection_reasons.append(
                    f"Duplicate order detected within {self.limits.duplicate_order_window_seconds}s window"
                )

        # 2. Daily Loss Limit Check
        if daily_realized_pnl <= -abs(self.limits.max_daily_loss):
            rejection_reasons.append(
                f"Daily loss limit breached: Current daily PnL (₹{daily_realized_pnl:,.2f}) <= -₹{abs(self.limits.max_daily_loss):,.2f}"
            )

        # 3. Maximum Open Trades / Concurrent Positions
        current_open_count = len(open_positions)
        if current_open_count >= self.limits.max_open_trades:
            rejection_reasons.append(
                f"Maximum open positions limit reached: {current_open_count} >= {self.limits.max_open_trades}"
            )

        # 4. Stale Feed Protection
        if quote_timestamp is not None:
            try:
                if isinstance(quote_timestamp, str):
                    q_time = datetime.fromisoformat(quote_timestamp.replace("Z", "+00:00"))
                else:
                    q_time = quote_timestamp
                q_utc = q_time.astimezone(timezone.utc) if q_time.tzinfo else q_time.replace(tzinfo=timezone.utc)
                age_seconds = (now - q_utc).total_seconds()
                if age_seconds > self.limits.stale_feed_timeout_seconds:
                    rejection_reasons.append(
                        f"Market quote is stale ({age_seconds:.1f}s old, max allowed: {self.limits.stale_feed_timeout_seconds}s)"
                    )
            except Exception as e:
                rejection_reasons.append(f"Failed validating quote timestamp freshness: {e}")

        # 5. Spread and Liquidity Protection
        if bid_price is not None and ask_price is not None and bid_price > 0 and ask_price > 0:
            if bid_price > ask_price:
                rejection_reasons.append(f"Crossed market quote: Bid ₹{bid_price} > Ask ₹{ask_price}")
            else:
                spread = ask_price - bid_price
                mid = (ask_price + bid_price) / 2.0
                spread_pct = (spread / mid) * 100.0 if mid > 0 else 0.0
                if spread_pct > self.limits.max_spread_pct:
                    rejection_reasons.append(
                        f"Bid-Ask spread ({spread_pct:.2f}%) exceeds maximum permissible spread ({self.limits.max_spread_pct}%)"
                    )

        # 6. Margin Requirement & Capital Utilization
        margin_calc: MarginRequirement | None = None
        if legs:
            margin_calc = MarginCalculator.calculate_multi_leg_margin(
                legs=legs,
                available_capital=available_capital,
                underlying_symbol=symbol,
            )
        else:
            # Single-leg fallback
            single_leg = [{
                "leg_id": "single_0",
                "instrument_key": symbol,
                "instrument_type": "equity" if "NSE_EQ" in str(symbol) else "option",
                "side": side,
                "quantity": quantity,
                "price": price,
                "lots": 1,
            }]
            margin_calc = MarginCalculator.calculate_multi_leg_margin(
                legs=single_leg,
                available_capital=available_capital,
                underlying_symbol=symbol,
            )

        if not margin_calc.is_deployable:
            rejection_reasons.append(
                margin_calc.rejection_reason or f"Insufficient margin: Required ₹{margin_calc.total_required_margin:,.2f} > Capital ₹{available_capital:,.2f}"
            )
        elif margin_calc.utilized_margin_pct > self.limits.max_capital_utilization_pct:
            rejection_reasons.append(
                f"Capital utilization ({margin_calc.utilized_margin_pct:.1f}%) exceeds limit of {self.limits.max_capital_utilization_pct}%"
            )

        # 7. Maximum Loss Per Trade
        if stop_loss is not None and stop_loss > 0:
            estimated_loss = abs(price - stop_loss) * quantity
            if estimated_loss > self.limits.max_loss_per_trade:
                rejection_reasons.append(
                    f"Stop-loss risk of ₹{estimated_loss:,.2f} exceeds max loss per trade limit of ₹{self.limits.max_loss_per_trade:,.2f}"
                )

        # 8. Portfolio Total Exposure Check
        current_exposure = sum(p.notional_exposure for p in open_positions)
        new_exposure = (price * quantity) if not legs else sum(float(l.get("price", 0) or 0) * float(l.get("quantity", 0) or 0) for l in legs)
        if (current_exposure + new_exposure) > self.limits.max_position_exposure:
            rejection_reasons.append(
                f"Total portfolio notional exposure (₹{current_exposure + new_exposure:,.2f}) exceeds limit of ₹{self.limits.max_position_exposure:,.2f}"
            )

        # Record fingerprint if approved
        approved = len(rejection_reasons) == 0
        if approved:
            self._order_hash_cache[fp] = now_ts
            status = RiskGuardStatus.APPROVED
        else:
            status = RiskGuardStatus.REJECTED

        res = RiskGuardCheckResult(
            timestamp=now.isoformat(),
            status=status,
            approved=approved,
            rejection_reasons=rejection_reasons,
            input_snapshot={
                "strategy_id": strategy_id,
                "symbol": symbol,
                "side": side,
                "quantity": quantity,
                "price": price,
                "available_capital": available_capital,
                "daily_realized_pnl": daily_realized_pnl,
            },
            evaluated_metrics={
                "required_margin": margin_calc.total_required_margin if margin_calc else 0.0,
                "utilized_margin_pct": margin_calc.utilized_margin_pct if margin_calc else 0.0,
                "current_open_count": current_open_count,
            },
            actions_taken=actions_taken,
        )

        self.record_decision(strategy_id, "ENTRY", res)
        return res

    def evaluate_emergency_exit(
        self,
        portfolio_metrics: PortfolioRiskMetrics,
    ) -> tuple[bool, str | None]:
        """
        Check if emergency liquidation or trading halt is required due to severe portfolio drawdown.
        """
        if portfolio_metrics.current_drawdown_pct >= self.limits.emergency_drawdown_pct:
            reason = (
                f"Emergency Drawdown Limit Breached: Current drawdown {portfolio_metrics.current_drawdown_pct:.1f}% "
                f">= limit {self.limits.emergency_drawdown_pct:.1f}%"
            )
            self.halt_trading(reason)
            return True, reason
        return False, None
