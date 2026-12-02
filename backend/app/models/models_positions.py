"""
StockLab Database Models - Part 4: Positions and Trades
"""

from datetime import datetime, timezone
from sqlalchemy import (
    Column, Integer, Float, String, Boolean, DateTime,
    ForeignKey, Text, JSON
)
from sqlalchemy.orm import relationship
from sqlalchemy import Enum as SQLEnum

from .models_base import Base, utc_now
from .enums import OrderSideEnum, PositionStatusEnum, ExitReasonEnum


class PaperPosition(Base):
    """Open positions from paper trading."""
    __tablename__ = "sl_paper_positions"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    position_id = Column(String(50), unique=True, nullable=False)
    parent_position_id = Column(String(50), nullable=True, index=True)
    leg_id = Column(String(50), nullable=True)
    
    strategy_instance_id = Column(Integer, ForeignKey("sl_strategy_instances.id", ondelete="CASCADE"), nullable=True, index=True)
    instrument_id = Column(Integer, ForeignKey("sl_instruments.id", ondelete="CASCADE"), nullable=False, index=True)
    
    instrument_key = Column(String(100), nullable=True)
    trading_symbol = Column(String(100), nullable=True)
    expiry = Column(String(30), nullable=True)
    strike = Column(Float, nullable=True)
    option_type = Column(String(10), nullable=True)
    
    side = Column(SQLEnum(OrderSideEnum), nullable=False)
    quantity = Column(Float, nullable=False)
    entry_price = Column(Float, nullable=False)
    current_price = Column(Float, default=0.0)
    pricing_provenance = Column(String(50), nullable=True)
    
    current_sl = Column(Float, nullable=True)
    current_tp = Column(Float, nullable=True)
    initial_sl = Column(Float, nullable=True)
    initial_tp = Column(Float, nullable=True)
    
    trailing_sl_active = Column(Boolean, default=False)
    trailing_sl_pct = Column(Float, nullable=True)
    high_since_entry = Column(Float, nullable=True)
    low_since_entry = Column(Float, nullable=True)
    
    unrealized_pnl = Column(Float, default=0.0)
    unrealized_pnl_pct = Column(Float, default=0.0)
    realized_pnl = Column(Float, default=0.0)
    total_charges = Column(Float, default=0.0)
    max_profit = Column(Float, default=0.0)
    max_loss = Column(Float, default=0.0)
    
    status = Column(SQLEnum(PositionStatusEnum), default=PositionStatusEnum.OPEN)
    opened_at = Column(DateTime(timezone=True), default=utc_now)
    closed_at = Column(DateTime(timezone=True), nullable=True)
    
    entry_order_id = Column(Integer, ForeignKey("sl_paper_orders.id"), nullable=True)
    meta = Column(JSON, nullable=True)

    strategy_instance = relationship("StrategyInstance", back_populates="positions")
    instrument = relationship("Instrument", back_populates="paper_positions")


class PaperTrade(Base):
    """Completed trades for analysis."""
    __tablename__ = "sl_paper_trades"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    trade_id = Column(String(50), unique=True, nullable=False)
    parent_trade_id = Column(String(50), nullable=True, index=True)
    leg_id = Column(String(50), nullable=True)
    
    strategy_instance_id = Column(Integer, ForeignKey("sl_strategy_instances.id", ondelete="CASCADE"), nullable=True, index=True)
    instrument_id = Column(Integer, ForeignKey("sl_instruments.id", ondelete="CASCADE"), nullable=False, index=True)
    
    instrument_key = Column(String(100), nullable=True)
    trading_symbol = Column(String(100), nullable=True)
    option_type = Column(String(10), nullable=True)
    strike = Column(Float, nullable=True)
    expiry = Column(String(30), nullable=True)
    
    entry_time = Column(DateTime(timezone=True), nullable=False, index=True)
    entry_price = Column(Float, nullable=False)
    entry_signal_id = Column(Integer, ForeignKey("sl_strategy_signals.id"), nullable=True)
    entry_reason = Column(String(100), nullable=True)
    
    exit_time = Column(DateTime(timezone=True), nullable=True)
    exit_price = Column(Float, nullable=True)
    exit_reason = Column(SQLEnum(ExitReasonEnum), nullable=True)
    
    side = Column(SQLEnum(OrderSideEnum), nullable=False)
    quantity = Column(Float, nullable=False)
    
    gross_pnl = Column(Float, default=0.0)
    total_charges = Column(Float, default=0.0)
    net_pnl = Column(Float, default=0.0)
    pnl_pct = Column(Float, default=0.0)
    
    brokerage = Column(Float, default=0.0)
    stt = Column(Float, default=0.0)
    exchange_charges = Column(Float, default=0.0)
    gst = Column(Float, default=0.0)
    stamp_duty = Column(Float, default=0.0)
    sebi_charges = Column(Float, default=0.0)
    ipft_charges = Column(Float, default=0.0)
    entry_slippage = Column(Float, default=0.0)
    exit_slippage = Column(Float, default=0.0)
    spread_cost = Column(Float, default=0.0)
    price_provenance = Column(String(50), nullable=True)
    charges_breakdown = Column(JSON, nullable=True)
    legs_data = Column(JSON, nullable=True)
    
    mfe = Column(Float, default=0.0)
    mae = Column(Float, default=0.0)
    holding_bars = Column(Integer, default=0)
    holding_seconds = Column(Integer, default=0)
    
    entry_indicators = Column(JSON, nullable=True)
    exit_indicators = Column(JSON, nullable=True)
    meta = Column(JSON, nullable=True)
    
    created_at = Column(DateTime(timezone=True), default=utc_now)

    strategy_instance = relationship("StrategyInstance", back_populates="trades")
