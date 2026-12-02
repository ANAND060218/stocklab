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

from .models import (
    RiskLimitsConfig,
    RiskDecisionRecord,
    PositionRiskMetrics,
    PortfolioRiskMetrics,
    MarginRequirement,
    LegMarginDetail,
    ChargeBreakdown,
    RiskGuardCheckResult,
    RiskGuardStatus,
)
from .risk_calculator import RiskCalculator
from .margin_calculator import MarginCalculator
from .charge_calculator import ChargeCalculator
from .risk_guard import RiskGuard

# Provide backward-compatibility aliases
RiskLimits = RiskLimitsConfig
RiskManager = RiskGuard

__all__ = [
    "RiskLimitsConfig",
    "RiskDecisionRecord",
    "PositionRiskMetrics",
    "PortfolioRiskMetrics",
    "MarginRequirement",
    "LegMarginDetail",
    "ChargeBreakdown",
    "RiskGuardCheckResult",
    "RiskGuardStatus",
    "RiskCalculator",
    "MarginCalculator",
    "ChargeCalculator",
    "RiskGuard",
    "RiskLimits",
    "RiskManager",
]
