"""
StockLab Unified Risk, Margin, and Transaction-Cost Engine.

Exports four core components:
1. RiskCalculator: Position-level & portfolio-level risk, payoff, max profit/loss, and drawdown metrics.
2. MarginCalculator: Exchange & broker margin models (SPAN/Exposure, buy premium, multi-leg spreads, utilization tracking).
3. ChargeCalculator: Date-effective statutory and brokerage calculations for all segments and sides.
4. RiskGuard: Comprehensive pre-trade safety checks, circuit breakers, duplicate order filtering, stale feed safeguards, and emergency exits.

All four components record immutable, structured decision/calculation logs.
Used uniformly across Backtesting, Paper Trading, and Live Execution.
"""

from .charge_calculator import ChargeCalculator
from .margin_calculator import MarginCalculator
from .models import (
    ChargeBreakdown,
    LegMarginDetail,
    MarginEstimate,
    MarginRequirement,
    PortfolioRiskMetrics,
    PositionRiskMetrics,
    RiskDecisionRecord,
    RiskGuardCheckResult,
    RiskGuardStatus,
    RiskLimitsConfig,
)
from .risk_calculator import RiskCalculator
from .risk_guard import RiskAction, RiskGuard, RiskGuardRegistry

# Provide backward-compatibility aliases
RiskLimits = RiskLimitsConfig
RiskManager = RiskGuard

__all__ = [
    "ChargeBreakdown",
    "ChargeCalculator",
    "LegMarginDetail",
    "MarginCalculator",
    "MarginEstimate",
    "MarginRequirement",
    "PortfolioRiskMetrics",
    "PositionRiskMetrics",
    "RiskAction",
    "RiskCalculator",
    "RiskDecisionRecord",
    "RiskGuard",
    "RiskGuardCheckResult",
    "RiskGuardRegistry",
    "RiskGuardStatus",
    "RiskLimits",
    "RiskLimitsConfig",
    "RiskManager",
]
