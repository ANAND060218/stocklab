"""
StockLab Database Models - Part 3: Paper Trading Models (Orders and Fills)
"""

from datetime import datetime, timezone
from sqlalchemy import (
    Column, Integer, Float, String, Boolean, DateTime,
    ForeignKey, Text, JSON
)
from sqlalchemy.orm import relationship
from sqlalchemy import Enum as SQLEnum

from .models_base import Base, utc_now
from .enums import OrderSideEnum, OrderTypeEnum, OrderStatusEnum


class PaperOrder(Base):
    """Paper trading orders."""
    __tablename__ = "sl_paper_orders"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    order_id = Column(String(50), unique=True, nullable=False)
    parent_order_id = Column(String(50), nullable=True, index=True)
    leg_id = Column(String(50), nullable=True)
    
    strategy_instance_id = Column(Integer, ForeignKey("sl_strategy_instances.id", ondelete="CASCADE"), nullable=True, index=True)
    instrument_id = Column(Integer, ForeignKey("sl_instruments.id", ondelete="CASCADE"), nullable=False, index=True)
    
    instrument_key = Column(String(100), nullable=True)
    trading_symbol = Column(String(100), nullable=True)
    expiry = Column(String(30), nullable=True)
    strike = Column(Float, nullable=True)
    option_type = Column(String(10), nullable=True)
    lots = Column(Integer, nullable=True)
    lot_size = Column(Integer, nullable=True)
    
    side = Column(SQLEnum(OrderSideEnum), nullable=False)
    order_type = Column(SQLEnum(OrderTypeEnum), default=OrderTypeEnum.MARKET)
    quantity = Column(Float, nullable=False)
    filled_quantity = Column(Float, default=0.0)
    remaining_quantity = Column(Float, default=0.0)
    
    price = Column(Float, nullable=True)
    trigger_price = Column(Float, nullable=True)
    avg_fill_price = Column(Float, nullable=True)
    market_price = Column(Float, nullable=True)
    bid_at_order = Column(Float, nullable=True)
    ask_at_order = Column(Float, nullable=True)
    slippage = Column(Float, default=0.0)
    pricing_provenance = Column(String(50), nullable=True)
    rejection_reason = Column(Text, nullable=True)
    
    stop_loss = Column(Float, nullable=True)
    take_profit = Column(Float, nullable=True)
    trailing_sl_pct = Column(Float, nullable=True)
    trailing_sl_points = Column(Float, nullable=True)
    
    status = Column(SQLEnum(OrderStatusEnum), default=OrderStatusEnum.CREATED)
    
    created_at = Column(DateTime(timezone=True), default=utc_now)
    submitted_at = Column(DateTime(timezone=True), nullable=True)
    filled_at = Column(DateTime(timezone=True), nullable=True)
    
    signal_id = Column(Integer, ForeignKey("sl_strategy_signals.id"), nullable=True)
    notes = Column(Text, nullable=True)
    meta = Column(JSON, nullable=True)

    strategy_instance = relationship("StrategyInstance", back_populates="orders")
    instrument = relationship("Instrument", back_populates="paper_orders")
    fills = relationship("PaperOrderFill", back_populates="order", cascade="all, delete-orphan")


class PaperOrderFill(Base):
    """Individual fills for paper orders."""
    __tablename__ = "sl_paper_order_fills"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    fill_id = Column(String(50), nullable=True, unique=True, index=True)
    order_id = Column(Integer, ForeignKey("sl_paper_orders.id", ondelete="CASCADE"), nullable=False)
    parent_order_id = Column(String(50), nullable=True)
    leg_id = Column(String(50), nullable=True)
    
    fill_quantity = Column(Float, nullable=False)
    fill_price = Column(Float, nullable=False)
    fill_timestamp = Column(DateTime(timezone=True), default=utc_now)
    
    bid_at_fill = Column(Float, nullable=True)
    ask_at_fill = Column(Float, nullable=True)
    spread_at_fill = Column(Float, nullable=True)
    slippage = Column(Float, default=0.0)
    pricing_provenance = Column(String(50), nullable=True)
    notes = Column(Text, nullable=True)

    order = relationship("PaperOrder", back_populates="fills")


class BrokerOrder(Base):
    """Order submitted to Upstox by a live strategy instance."""
    __tablename__ = "sl_broker_orders"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    intent_id = Column(String(80), unique=True, nullable=True, index=True)
    broker_order_id = Column(String(100), unique=True, nullable=True, index=True)
    client_order_id = Column(String(80), unique=True, nullable=False, index=True)
    strategy_instance_id = Column(
        Integer,
        ForeignKey("sl_strategy_instances.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    instrument_id = Column(
        Integer,
        ForeignKey("sl_instruments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    side = Column(String(8), nullable=False)
    order_type = Column(String(20), default="MARKET")
    quantity = Column(Integer, nullable=False)
    filled_quantity = Column(Integer, default=0)
    avg_fill_price = Column(Float, nullable=True)
    price = Column(Float, nullable=True)
    trigger_price = Column(Float, nullable=True)
    product = Column(String(20), default="I")
    exchange = Column(String(10), default="NSE")
    status = Column(String(32), default="CREATED")
    broker_status = Column(String(32), nullable=True)
    message = Column(Text, nullable=True)
    reconciliation_status = Column(String(32), default="SYNCED")
    last_reconciled_at = Column(DateTime(timezone=True), nullable=True)
    fills_json = Column(JSON, nullable=True)
    meta = Column(JSON, nullable=True)
    submitted_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    strategy_instance = relationship("StrategyInstance", back_populates="broker_orders")


class BrokerTrade(Base):
    """Completed live trades reconciled from Upstox fills."""
    __tablename__ = "sl_broker_trades"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    trade_id = Column(String(80), unique=True, nullable=False, index=True)
    strategy_instance_id = Column(
        Integer,
        ForeignKey("sl_strategy_instances.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    instrument_id = Column(
        Integer,
        ForeignKey("sl_instruments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    entry_order_id = Column(Integer, ForeignKey("sl_broker_orders.id"), nullable=True)
    exit_order_id = Column(Integer, ForeignKey("sl_broker_orders.id"), nullable=True)
    entry_time = Column(DateTime(timezone=True), nullable=False)
    exit_time = Column(DateTime(timezone=True), nullable=False)
    side = Column(String(8), nullable=False)
    quantity = Column(Integer, nullable=False)
    entry_price = Column(Float, nullable=False)
    exit_price = Column(Float, nullable=False)
    gross_pnl = Column(Float, default=0.0)
    total_charges = Column(Float, default=0.0)
    brokerage = Column(Float, default=0.0)
    stt = Column(Float, default=0.0)
    exchange_charges = Column(Float, default=0.0)
    gst = Column(Float, default=0.0)
    stamp_duty = Column(Float, default=0.0)
    sebi_charges = Column(Float, default=0.0)
    ipft_charges = Column(Float, default=0.0)
    charges_breakdown = Column(JSON, nullable=True)
    net_pnl = Column(Float, default=0.0)
    exit_reason = Column(String(100), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)

    strategy_instance = relationship("StrategyInstance", back_populates="broker_trades")
