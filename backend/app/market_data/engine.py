"""
Market Data Engine - Core market data management
"""

import asyncio
import logging
from datetime import datetime, timezone
from typing import Dict, Any, Optional, List, Callable, Set, Literal
from dataclasses import dataclass, field
from enum import Enum

logger = logging.getLogger(__name__)


class DataFeed(Enum):
    GROWW = "groww"
    YFINANCE = "yfinance"
    SIMULATED = "simulated"


class MarketDataSourceType(str, Enum):
    OHLCV = "OHLCV"
    TRADES = "TRADES"
    ORDER_BOOK = "ORDER_BOOK"


@dataclass(frozen=True)
class DataProvenance:
    source_type: MarketDataSourceType
    provider: str
    received_at: datetime
    session_id: Optional[str] = None
    is_approximation: bool = False


@dataclass(frozen=True)
class TradePrint:
    instrument_id: str
    timestamp: datetime
    price: float
    quantity: float
    aggressor_side: Optional[Literal["BUY", "SELL"]] = None
    provenance: Optional[DataProvenance] = None


@dataclass(frozen=True)
class OrderBookLevel:
    price: float
    bid_quantity: float
    ask_quantity: float


@dataclass(frozen=True)
class OrderBookSnapshot:
    instrument_id: str
    timestamp: datetime
    bids: List[OrderBookLevel]
    asks: List[OrderBookLevel]
    provenance: DataProvenance


@dataclass
class Instrument:
    """Instrument definition."""
    token: str
    symbol: str
    name: str
    instrument_type: str
    exchange: str
    lot_size: int = 1
    strike: Optional[float] = None
    expiry: Optional[datetime] = None
    option_type: Optional[str] = None


@dataclass
class Tick:
    """Real-time tick data."""
    token: str
    ltp: float
    change: float = 0.0
    volume: float = 0.0
    oi: float = 0.0
    bid: float = 0.0
    ask: float = 0.0
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass
class Candle:
    """OHLCV candle."""
    instrument_id: int
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    oi: Optional[float] = None


class MarketDataEngine:
    """Central market data management."""
    
    def __init__(self):
        self.instruments: Dict[str, Instrument] = {}
        self.subscriptions: Set[str] = set()
        self._running = False
        self._tick_callbacks: List[Callable] = []
    
    async def start(self):
        self._running = True
        logger.info("Market data engine started")
    
    async def stop(self):
        self._running = False
        logger.info("Market data engine stopped")
    
    def add_instrument(self, instrument: Instrument):
        self.instruments[instrument.token] = instrument
    
    async def subscribe(self, tokens: List[str]):
        self.subscriptions.update(tokens)
    
    def on_tick(self, callback: Callable):
        self._tick_callbacks.append(callback)
    
    async def process_tick(self, tick: Tick):
        for callback in self._tick_callbacks:
            try:
                await callback(tick)
            except Exception as e:
                logger.error(f"Callback error: {e}")
