"""
StockLab Database Models - Part 2: Strategy Models

Strategy configs, instances, and signals
"""

from datetime import datetime, timezone
from sqlalchemy import (
    Column, Integer, Float, String, Boolean, DateTime,
    ForeignKey, Text, JSON
)
from sqlalchemy.orm import relationship
from sqlalchemy import Enum as SQLEnum

from .models_base import Base, utc_now
from .enums import StrategyStatusEnum, SignalTypeEnum


class StrategyConfig(Base):
    """Saved strategy configurations."""
    __tablename__ = "sl_strategies"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    name = Column(String(100), unique=True, nullable=False)
    description = Column(Text, nullable=True)
    strategy_type = Column(String(50), default="trend")
    
    # Configuration
    config_json = Column(JSON, default=dict)
    indicators_config = Column(JSON, default=list)
    
    # Entry/Exit rules
    entry_long_conditions = Column(JSON, default=list)
    exit_long_conditions = Column(JSON, default=list)
    entry_short_conditions = Column(JSON, default=list)
    exit_short_conditions = Column(JSON, default=list)
    
    # Risk management
    stop_loss_config = Column(JSON, nullable=True)
    take_profit_config = Column(JSON, nullable=True)
    trailing_sl_config = Column(JSON, nullable=True)
    position_sizing_config = Column(JSON, default=dict)
    
    # Trading parameters
    default_instruments = Column(JSON, default=list)
    allowed_timeframes = Column(JSON, default=list)
    trade_start_time = Column(String(10), default="09:15")
    trade_end_time = Column(String(10), default="15:00")
    
    # Capital allocation
    virtual_capital = Column(Float, default=100000.0)
    max_risk_per_trade = Column(Float, default=1.0)
    max_positions = Column(Integer, default=5)
    max_daily_loss = Column(Float, default=5000.0)
    
    status = Column(SQLEnum(StrategyStatusEnum), default=StrategyStatusEnum.STOPPED)
    
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    instances = relationship("StrategyInstance", back_populates="strategy", cascade="all, delete-orphan")


class StrategyInstance(Base):
    """Running strategy instances for multi-strategy execution."""
    __tablename__ = "sl_strategy_instances"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    strategy_id = Column(Integer, ForeignKey("sl_strategies.id", ondelete="CASCADE"), nullable=False)
    
    instance_name = Column(String(100), nullable=False)
    allocated_capital = Column(Float, default=100000.0)
    
    # Current state
    current_position = Column(String(20), default="FLAT")
    position_qty = Column(Float, default=0.0)
    avg_entry_price = Column(Float, default=0.0)
    
    # P&L tracking
    unrealized_pnl = Column(Float, default=0.0)
    realized_pnl = Column(Float, default=0.0)
    total_trades = Column(Integer, default=0)
    winning_trades = Column(Integer, default=0)
    
    # Current signals
    last_signal = Column(SQLEnum(SignalTypeEnum), nullable=True)
    last_signal_time = Column(DateTime(timezone=True), nullable=True)
    last_signal_price = Column(Float, nullable=True)
    
    # Risk state
    current_sl = Column(Float, nullable=True)
    current_tp = Column(Float, nullable=True)
    trailing_sl_activated = Column(Boolean, default=False)
    highest_profit_price = Column(Float, nullable=True)
    
    status = Column(SQLEnum(StrategyStatusEnum), default=StrategyStatusEnum.STOPPED)
    started_at = Column(DateTime(timezone=True), nullable=True)
    stopped_at = Column(DateTime(timezone=True), nullable=True)
    
    # Stats
    max_drawdown = Column(Float, default=0.0)
    max_profit = Column(Float, default=0.0)
    
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    strategy = relationship("StrategyConfig", back_populates="instances")
    orders = relationship("PaperOrder", back_populates="strategy_instance", cascade="all, delete-orphan")
    broker_orders = relationship("BrokerOrder", back_populates="strategy_instance", cascade="all, delete-orphan")
    broker_trades = relationship("BrokerTrade", back_populates="strategy_instance", cascade="all, delete-orphan")
    positions = relationship("PaperPosition", back_populates="strategy_instance", cascade="all, delete-orphan")
    trades = relationship("PaperTrade", back_populates="strategy_instance", cascade="all, delete-orphan")
    signals = relationship("StrategySignal", back_populates="strategy_instance", cascade="all, delete-orphan")


class StrategySignal(Base):
    """Signal history for all strategies."""
    __tablename__ = "sl_strategy_signals"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    instance_id = Column(Integer, ForeignKey("sl_strategy_instances.id", ondelete="CASCADE"), nullable=False)
    
    signal_type = Column(SQLEnum(SignalTypeEnum), nullable=False)
    instrument_id = Column(Integer, ForeignKey("sl_instruments.id", ondelete="CASCADE"), nullable=True)
    
    price = Column(Float, nullable=False)
    timestamp = Column(DateTime(timezone=True), default=utc_now, index=True)
    
    conditions_met = Column(JSON, default=list)
    indicators_snapshot = Column(JSON, nullable=True)
    
    was_executed = Column(Boolean, default=False)
    execution_price = Column(Float, nullable=True)
    execution_time = Column(DateTime(timezone=True), nullable=True)
    
    notes = Column(Text, nullable=True)

    strategy_instance = relationship("StrategyInstance", back_populates="signals")
