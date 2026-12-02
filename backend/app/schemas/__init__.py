"""Pydantic Schemas"""
from datetime import datetime, date
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field
from enum import Enum

class CandleResponse(BaseModel):
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    oi: Optional[float] = None

class QuoteResponse(BaseModel):
    token: str
    symbol: str
    ltp: float
    change: float
    change_pct: float
    volume: float
    timestamp: datetime

class StrategyConfig(BaseModel):
    name: str
    strategy_type: str
    instrument_id: int
    virtual_capital: float = 100000
    params: Dict[str, Any] = Field(default_factory=dict)

class StrategyResponse(BaseModel):
    id: str
    name: str
    status: str
    unrealized_pnl: float = 0
    realized_pnl: float = 0
    trades_count: int = 0

class OrderSide(str, Enum):
    BUY = "BUY"
    SELL = "SELL"

class OrderType(str, Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    SL = "SL"

class OrderRequest(BaseModel):
    instrument_id: int
    side: OrderSide
    order_type: OrderType = OrderType.MARKET
    quantity: int
    price: Optional[float] = None
    stop_loss: Optional[float] = None
    target: Optional[float] = None
    paper: bool = True

class PositionResponse(BaseModel):
    id: str
    strategy_id: str
    instrument_id: int
    side: str
    quantity: int
    entry_price: float
    current_price: float
    unrealized_pnl: float

class PortfolioSummary(BaseModel):
    virtual_capital: float
    unrealized_pnl: float = 0
    realized_pnl: float = 0
    total_pnl: float = 0
    open_positions: int = 0
