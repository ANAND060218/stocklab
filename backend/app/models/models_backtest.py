"""
StockLab Database Models - Part 5: Risk, Portfolio, and Backtesting
"""

from datetime import datetime, timezone
from sqlalchemy import (
    Column, Integer, Float, String, Boolean, DateTime,
    ForeignKey, Text, JSON
)
from sqlalchemy.orm import relationship

from .models_base import Base, utc_now


class RiskEvent(Base):
    """Risk limit breaches and warnings."""
    __tablename__ = "sl_risk_events"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    event_type = Column(String(50), nullable=False)
    severity = Column(String(20), default="warning")
    
    strategy_instance_id = Column(Integer, ForeignKey("sl_strategy_instances.id", ondelete="SET NULL"), nullable=True)
    
    message = Column(Text, nullable=False)
    details = Column(JSON, nullable=True)
    
    action_taken = Column(String(100), nullable=True)
    action_details = Column(JSON, nullable=True)
    
    is_resolved = Column(Boolean, default=False)
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    
    timestamp = Column(DateTime(timezone=True), default=utc_now, index=True)


class PortfolioState(Base):
    """Portfolio-level state tracking."""
    __tablename__ = "sl_portfolio_state"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    snapshot_time = Column(DateTime(timezone=True), default=utc_now, index=True)
    
    total_capital = Column(Float, default=500000.0)
    allocated_capital = Column(Float, default=0.0)
    available_capital = Column(Float, default=500000.0)
    used_margin = Column(Float, default=0.0)
    
    unrealized_pnl = Column(Float, default=0.0)
    realized_pnl_today = Column(Float, default=0.0)
    realized_pnl_total = Column(Float, default=0.0)
    
    open_positions = Column(Integer, default=0)
    long_positions = Column(Integer, default=0)
    short_positions = Column(Integer, default=0)
    
    current_drawdown = Column(Float, default=0.0)
    max_drawdown = Column(Float, default=0.0)
    daily_pnl = Column(Float, default=0.0)
    
    active_strategies = Column(Integer, default=0)
    total_strategies = Column(Integer, default=0)


class BacktestRun(Base):
    """Backtest execution records."""
    __tablename__ = "sl_backtest_runs"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    
    strategy_id = Column(Integer, ForeignKey("sl_strategies.id", ondelete="CASCADE"), nullable=False, index=True)
    instrument_id = Column(Integer, ForeignKey("sl_instruments.id", ondelete="CASCADE"), nullable=False, index=True)
    
    params_used = Column(JSON, default=dict)
    timeframe = Column(String(10), nullable=False)
    start_date = Column(DateTime(timezone=True), nullable=False)
    end_date = Column(DateTime(timezone=True), nullable=False)
    
    status = Column(String(20), default="PENDING")
    progress_pct = Column(Float, default=0.0)
    error_message = Column(Text, nullable=True)
    
    total_trades = Column(Integer, default=0)
    winning_trades = Column(Integer, default=0)
    losing_trades = Column(Integer, default=0)
    
    total_return = Column(Float, nullable=True)
    cagr = Column(Float, nullable=True)
    sharpe_ratio = Column(Float, nullable=True)
    max_drawdown = Column(Float, nullable=True)
    win_rate = Column(Float, nullable=True)
    profit_factor = Column(Float, nullable=True)
    
    created_at = Column(DateTime(timezone=True), default=utc_now)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    
    trades = relationship("BacktestTrade", back_populates="backtest_run", cascade="all, delete-orphan")


class BacktestTrade(Base):
    """Individual trades from backtest."""
    __tablename__ = "sl_backtest_trades"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    backtest_run_id = Column(Integer, ForeignKey("sl_backtest_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    
    entry_time = Column(DateTime(timezone=True), nullable=False)
    entry_price = Column(Float, nullable=False)
    exit_time = Column(DateTime(timezone=True), nullable=False)
    exit_price = Column(Float, nullable=False)
    
    side = Column(String(10), nullable=False)
    quantity = Column(Float, nullable=False)
    
    pnl = Column(Float, nullable=False)
    pnl_pct = Column(Float, nullable=False)
    holding_bars = Column(Integer, default=0)
    exit_reason = Column(String(50), nullable=True)

    backtest_run = relationship("BacktestRun", back_populates="trades")
