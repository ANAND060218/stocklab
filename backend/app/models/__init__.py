"""
StockLab Database Models

All models are defined in separate files for organization.
Import them all here for easy access.
"""

from .enums import *
from .models_base import Base, utc_now, Instrument, Candle, MarketTick
from .models_strategy import StrategyConfig, StrategyInstance, StrategySignal
from .models_trading import PaperOrder, PaperOrderFill, BrokerOrder, BrokerTrade
from .models_positions import PaperPosition, PaperTrade
from .models_backtest import RiskEvent, PortfolioState, BacktestRun, BacktestTrade
from .models_options import OptionChainSnapshot, OptionStrikeData
from .models_ai import AISettings, AIConversation, AIMessage, AIToolAudit, AIResearchJob, AIStrategyDraft, AIApproval
from .models_optimization import (
    OptimizationBatch,
    OptimizationVariantResult,
    OptimizationJob,
    OptimizationTrial,
    StrategyVersion,
)

__all__ = [
    # Base
    "Base", "utc_now",
    
    # Enums
    "ExchangeEnum", "InstrumentTypeEnum", "TimeframeEnum", "DataSourceEnum",
    "OrderSideEnum", "OrderTypeEnum", "OrderStatusEnum", "PositionStatusEnum",
    "StrategyStatusEnum", "SignalTypeEnum", "ExitReasonEnum",
    
    # Core models
    "Instrument", "Candle", "MarketTick",
    
    # Strategy models
    "StrategyConfig", "StrategyInstance", "StrategySignal",
    
    # Trading models
    "PaperOrder", "PaperOrderFill", "PaperPosition", "PaperTrade",
    "BrokerOrder", "BrokerTrade",
    
    # Risk and backtest
    "RiskEvent", "PortfolioState", "BacktestRun", "BacktestTrade",
    
    # Options
    "OptionChainSnapshot", "OptionStrikeData",
    "AISettings", "AIConversation", "AIMessage", "AIToolAudit", "AIResearchJob",
    "AIStrategyDraft", "AIApproval",
    "OptimizationBatch", "OptimizationVariantResult",
    "OptimizationJob", "OptimizationTrial",
    "StrategyVersion",
]