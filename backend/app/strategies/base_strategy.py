"""
Base Strategy - Abstract interface for all trading strategies
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Dict, Any, Optional, List
import logging

logger = logging.getLogger(__name__)


class SignalType(Enum):
    LONG = "LONG"
    SHORT = "SHORT"
    EXIT_LONG = "EXIT_LONG"
    EXIT_SHORT = "EXIT_SHORT"
    NEUTRAL = "NEUTRAL"


@dataclass
class StrategySignal:
    """Generated signal from a strategy."""
    strategy_id: str
    instrument_id: int
    signal_type: SignalType
    price: float
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    
    # Entry parameters
    stop_loss: Optional[float] = None
    target: Optional[float] = None
    trailing_sl: Optional[Dict[str, Any]] = None
    
    # Signal metadata
    reason: str = ""
    indicators: Dict[str, float] = field(default_factory=dict)
    confidence: float = 1.0


@dataclass  
class MarketData:
    """Market data passed to strategy."""
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    oi: Optional[float] = None
    
    # For options
    iv: Optional[float] = None
    delta: Optional[float] = None
    gamma: Optional[float] = None
    theta: Optional[float] = None
    vega: Optional[float] = None


@dataclass
class Position:
    """Current position state."""
    instrument_id: int
    side: str  # LONG or SHORT
    quantity: float
    entry_price: float
    current_price: float
    unrealized_pnl: float
    stop_loss: Optional[float] = None
    target: Optional[float] = None
    entry_time: datetime = None
    
    @property
    def pnl_pct(self) -> float:
        if self.entry_price > 0:
            return (self.current_price - self.entry_price) / self.entry_price * 100 * (1 if self.side == "LONG" else -1)
        return 0


class BaseStrategy(ABC):
    """
    Abstract base class for all trading strategies.
    
    All strategies must implement:
    - initialize(): Set up indicators and parameters
    - on_candle(): Process new candle data
    - on_tick(): Process tick updates (optional)
    - generate_signals(): Return list of signals
    - manage_position(): Manage existing positions
    """
    
    def __init__(self, config: Dict[str, Any]):
        self.config = config
        self.strategy_id = config.get('strategy_id', 'unknown')
        self.is_running = False
        self.position: Optional[Position] = None
        self.indicator_values: Dict[str, Any] = {}
        self.signals_generated: int = 0
        self.trades_completed: int = 0
        
    @abstractmethod
    def initialize(self) -> None:
        """Initialize strategy indicators and parameters."""
        pass
    
    @abstractmethod
    def on_candle(self, candle: MarketData) -> None:
        """Process new candle data."""
        pass
    
    @abstractmethod
    def generate_signals(self) -> List[StrategySignal]:
        """Generate trading signals based on current state."""
        pass
    
    def on_tick(self, price: float, volume: float, timestamp: datetime) -> None:
        """Process tick data (optional override)."""
        pass
    
    def manage_position(self, current_price: float) -> Optional[StrategySignal]:
        """
        Manage existing position - check SL, target, trailing.
        Override for custom position management.
        """
        if not self.position:
            return None
        
        # Check stop loss
        if self.position.stop_loss:
            if self.position.side == "LONG" and current_price <= self.position.stop_loss:
                return StrategySignal(
                    strategy_id=self.strategy_id,
                    instrument_id=self.position.instrument_id,
                    signal_type=SignalType.EXIT_LONG,
                    price=current_price,
                    reason="Stop loss triggered"
                )
            elif self.position.side == "SHORT" and current_price >= self.position.stop_loss:
                return StrategySignal(
                    strategy_id=self.strategy_id,
                    instrument_id=self.position.instrument_id,
                    signal_type=SignalType.EXIT_SHORT,
                    price=current_price,
                    reason="Stop loss triggered"
                )
        
        # Check target
        if self.position.target:
            if self.position.side == "LONG" and current_price >= self.position.target:
                return StrategySignal(
                    strategy_id=self.strategy_id,
                    instrument_id=self.position.instrument_id,
                    signal_type=SignalType.EXIT_LONG,
                    price=current_price,
                    reason="Target reached"
                )
            elif self.position.side == "SHORT" and current_price <= self.position.target:
                return StrategySignal(
                    strategy_id=self.strategy_id,
                    instrument_id=self.position.instrument_id,
                    signal_type=SignalType.EXIT_SHORT,
                    price=current_price,
                    reason="Target reached"
                )
        
        return None
    
    def start(self) -> None:
        """Start strategy execution."""
        self.is_running = True
        self.initialize()
        logger.info(f"Strategy {self.strategy_id} started")
    
    def stop(self) -> None:
        """Stop strategy execution."""
        self.is_running = False
        logger.info(f"Strategy {self.strategy_id} stopped")
    
    def update_position(self, position: Optional[Position]) -> None:
        """Update current position."""
        self.position = position
