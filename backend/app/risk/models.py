"""
Unified Risk, Margin, and Charge Data Models and Records.

Every risk decision, margin requirement, and fee computation is strictly typed,
serializable, and preserved for auditability and compliance across Backtest, Paper, and Live.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Literal
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


class RiskGuardStatus(str, Enum):
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    HALTED = "HALTED"
    EMERGENCY_EXIT_TRIGGERED = "EMERGENCY_EXIT_TRIGGERED"
    UNCONFIGURED = "UNCONFIGURED"


@dataclass(frozen=True)
class RiskLimitsConfig:
    """Configurable limits for the unified RiskGuard."""
    max_daily_loss: float = 10000.0  # Max loss allowed per calendar day in INR
    max_loss_per_trade: float = 5000.0  # Max risk/loss allowed on a single trade
    max_position_exposure: float = 500000.0  # Maximum notional portfolio exposure
    max_open_trades: int = 5  # Maximum concurrent open positions/strategies
    max_capital_utilization_pct: float = 85.0  # Max margin utilization % (e.g. 85%)
    max_spread_pct: float = 5.0  # Max allowed bid-ask spread % before rejecting fill
    max_slippage_pct: float = 1.0  # Max allowed slippage % before rejecting/alarming
    stale_feed_timeout_seconds: float = 60.0  # Max age of quote before considering it stale
    duplicate_order_window_seconds: float = 2.0  # Window to detect identical duplicate orders
    emergency_drawdown_pct: float = 20.0  # Portfolio drawdown % that triggers trading halt
    consecutive_loss_limit: int = 5  # Number of back-to-back losses before cool-off

    def __post_init__(self) -> None:
        numeric_limits = (
            "max_daily_loss",
            "max_loss_per_trade",
            "max_position_exposure",
            "max_capital_utilization_pct",
            "max_spread_pct",
            "max_slippage_pct",
            "stale_feed_timeout_seconds",
            "duplicate_order_window_seconds",
            "emergency_drawdown_pct",
        )
        for name in numeric_limits:
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise TypeError(f"{name} must be numeric")
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and non-negative")
        if self.max_daily_loss == 0:
            raise ValueError("max_daily_loss is a positive loss magnitude")
        if type(self.max_open_trades) is not int or self.max_open_trades <= 0:
            raise ValueError("max_open_trades must be a positive integer")
        if type(self.consecutive_loss_limit) is not int or self.consecutive_loss_limit <= 0:
            raise ValueError("consecutive_loss_limit must be a positive integer")


@dataclass
class PositionRiskMetrics:
    """Risk metrics for a single leg or combined position."""
    position_id: str
    symbol: str
    instrument_type: str
    side: str
    quantity: float
    entry_price: float
    current_price: float
    stop_loss: float | None = None
    take_profit: float | None = None
    max_possible_loss: float | None = 0.0
    max_possible_profit: float | None = 0.0
    current_unrealized_pnl: float = 0.0
    current_realized_pnl: float = 0.0
    risk_to_reward_ratio: float | None = None
    notional_exposure: float = 0.0
    is_defined_risk: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PortfolioRiskMetrics:
    """Portfolio-level risk and exposure metrics."""
    total_capital: float
    utilized_margin: float
    available_margin: float
    margin_utilization_pct: float
    total_notional_exposure: float
    daily_realized_pnl: float
    daily_unrealized_pnl: float
    total_daily_pnl: float
    peak_equity: float
    current_equity: float
    current_drawdown_amount: float
    current_drawdown_pct: float
    max_drawdown_pct: float
    open_positions_count: int
    open_risk_amount: float | None
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class LegMarginDetail:
    """Margin requirement breakdown for an individual leg."""
    leg_id: str
    instrument_key: str
    instrument_type: str  # equity, futures, option
    side: str  # BUY, SELL
    option_type: str | None  # CE, PE
    strike: float | None
    quantity: float
    price: float
    notional: float
    required_margin: float
    margin_type: str  # PREMIUM_PAID, SPAN_ESTIMATE, EXPOSURE_MARGIN, VALUE_AT_RISK
    is_hedged: bool = False
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MarginRequirement:
    """Aggregate margin calculation result across multi-leg strategies."""
    total_required_margin: float
    total_premium_paid: float
    total_premium_received: float  # NEVER used to offset required margin!
    initial_margin: float  # Pure exchange initial / SPAN estimate
    exposure_margin: float  # Additional exposure margin (e.g. 2-3% on futures/short options)
    spread_benefit_discount: float  # Margin relief for defined risk spreads
    available_capital: float
    utilized_margin_pct: float
    is_deployable: bool
    status: Literal["ESTABLISHED", "INSUFFICIENT_FUNDS", "UNCONFIGURED_DERIVATIVE"]
    leg_details: list[LegMarginDetail] = field(default_factory=list)
    rejection_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class MarginEstimate:
    required: float
    span_component: float
    exposure_component: float
    premium_component: float
    hedge_benefit: float
    basis: Literal["APPROX_SCENARIO", "PROVIDER_CURRENT", "PREMIUM_ONLY"]
    cash_component: float = 0.0
    warnings: tuple[str, ...] = ()
    available_capital: float = 0.0
    is_deployable: bool = False
    estimated_required: float | None = None
    provider_difference: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ChargeBreakdown:
    """Date-effective statutory and brokerage fee breakdown."""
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
    gross_pnl: float = 0.0
    net_pnl: float = 0.0
    effective_stt_schedule: str = ""
    effective_exchange_schedule: str = ""
    effective_date: str = ""
    cost_basis: str = "UNCONFIGURED"
    data_verification: str = "UNVERIFIED"
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RiskGuardCheckResult:
    """Immutable audit record of a risk guard evaluation."""
    timestamp: str
    status: RiskGuardStatus
    approved: bool
    rejection_reasons: list[str] = field(default_factory=list)
    input_snapshot: dict[str, Any] = field(default_factory=dict)
    evaluated_metrics: dict[str, Any] = field(default_factory=dict)
    actions_taken: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RiskDecisionRecord:
    """Historic record kept in memory/db for audits."""
    decision_id: str
    created_at: str
    strategy_id: str | int
    action_type: str  # ENTRY, EXIT, REBALANCE, HALT
    result: RiskGuardCheckResult

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
