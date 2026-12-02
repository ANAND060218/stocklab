"""
StockLab Database Models - Part 1: Base and Core Models

Instruments, Candles, and base setup
"""

from datetime import datetime, timezone
from sqlalchemy import (
    Column, Integer, Float, String, Boolean, DateTime,
    ForeignKey, Text, JSON, UniqueConstraint, Index
)
from sqlalchemy.orm import declarative_base, relationship
from sqlalchemy import Enum as SQLEnum
import enum

from .enums import (
    ExchangeEnum, InstrumentTypeEnum, TimeframeEnum, DataSourceEnum,
    OrderSideEnum, OrderTypeEnum, OrderStatusEnum, PositionStatusEnum,
    StrategyStatusEnum, SignalTypeEnum, ExitReasonEnum
)

Base = declarative_base()


def utc_now():
    return datetime.now(timezone.utc)


# ═══════════════════════════════════════════════════════════════════════════════
# INSTRUMENT MODELS
# ═══════════════════════════════════════════════════════════════════════════════

class Instrument(Base):
    """Master table for all tradeable instruments."""
    __tablename__ = "sl_instruments"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    symbol = Column(String(50), unique=True, index=True, nullable=False)
    exchange = Column(SQLEnum(ExchangeEnum), default=ExchangeEnum.NSE, nullable=False)
    name = Column(String(200), nullable=True)
    instrument_type = Column(SQLEnum(InstrumentTypeEnum), default=InstrumentTypeEnum.EQUITY)
    
    # Options-specific fields
    underlying = Column(String(50), nullable=True)
    strike = Column(Float, nullable=True)
    option_type = Column(String(2), nullable=True)
    expiry = Column(DateTime(timezone=True), nullable=True)
    lot_size = Column(Integer, default=1)
    tick_size = Column(Float, default=0.05)
    
    # External identifiers
    token = Column(String(50), nullable=True)
    trading_symbol = Column(String(100), nullable=True)
    
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    candles = relationship("Candle", back_populates="instrument", cascade="all, delete-orphan")
    paper_orders = relationship("PaperOrder", back_populates="instrument", cascade="all, delete-orphan")
    paper_positions = relationship("PaperPosition", back_populates="instrument", cascade="all, delete-orphan")
    ticks = relationship("MarketTick", back_populates="instrument", cascade="all, delete-orphan")


class Candle(Base):
    """OHLCV candles for all timeframes."""
    __tablename__ = "sl_candles"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    instrument_id = Column(Integer, ForeignKey("sl_instruments.id", ondelete="CASCADE"), nullable=False, index=True)
    timeframe = Column(SQLEnum(TimeframeEnum), default=TimeframeEnum.TF_1D, nullable=False, index=True)
    timestamp = Column(DateTime(timezone=True), nullable=False, index=True)

    open = Column(Float, nullable=False)
    high = Column(Float, nullable=False)
    low = Column(Float, nullable=False)
    close = Column(Float, nullable=False)
    volume = Column(Float, default=0.0)
    oi = Column(Float, nullable=True)

    source = Column(SQLEnum(DataSourceEnum), default=DataSourceEnum.YFINANCE)
    is_complete = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)

    instrument = relationship("Instrument", back_populates="candles")

    __table_args__ = (
        UniqueConstraint("instrument_id", "timeframe", "timestamp", name="uq_sl_candle"),
        Index("idx_sl_candle_lookup", "instrument_id", "timeframe", "timestamp"),
    )


class MarketTick(Base):
    """Live market tick data for candle building."""
    __tablename__ = "sl_market_ticks"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    instrument_id = Column(Integer, ForeignKey("sl_instruments.id", ondelete="CASCADE"), nullable=False, index=True)
    
    ltp = Column(Float, nullable=False)
    bid = Column(Float, nullable=True)
    ask = Column(Float, nullable=True)
    bid_size = Column(Float, nullable=True)
    ask_size = Column(Float, nullable=True)
    volume = Column(Float, nullable=True)
    oi = Column(Float, nullable=True)
    
    timestamp = Column(DateTime(timezone=True), default=utc_now, index=True)
    source = Column(String(20), default="groww")
    
    instrument = relationship("Instrument", back_populates="ticks")
