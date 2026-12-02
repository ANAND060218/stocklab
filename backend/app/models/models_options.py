"""
StockLab Database Models - Part 6: Option Chain Snapshots
"""

from datetime import datetime, timezone
from sqlalchemy import (
    Column, Integer, Float, String, DateTime, ForeignKey, JSON
)
from sqlalchemy.orm import relationship

from .models_base import Base, utc_now


class OptionChainSnapshot(Base):
    """Historical option chain snapshots."""
    __tablename__ = "sl_option_chain_snapshots"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    
    underlying = Column(String(20), nullable=False, index=True)
    expiry = Column(DateTime(timezone=True), nullable=False, index=True)
    timestamp = Column(DateTime(timezone=True), default=utc_now, index=True)
    
    spot_price = Column(Float, nullable=False)
    chain_data = Column(JSON, nullable=False)
    
    total_call_oi = Column(Float, nullable=True)
    total_put_oi = Column(Float, nullable=True)
    pcr = Column(Float, nullable=True)
    max_pain = Column(Float, nullable=True)
    
    source = Column(String(20), default="groww")


class OptionStrikeData(Base):
    """Individual strike data for faster querying."""
    __tablename__ = "sl_option_strike_data"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    snapshot_id = Column(Integer, ForeignKey("sl_option_chain_snapshots.id", ondelete="CASCADE"), nullable=False, index=True)
    
    strike = Column(Float, nullable=False, index=True)
    
    ce_ltp = Column(Float, nullable=True)
    ce_oi = Column(Float, nullable=True)
    ce_change_oi = Column(Float, nullable=True)
    ce_volume = Column(Float, nullable=True)
    ce_iv = Column(Float, nullable=True)
    
    pe_ltp = Column(Float, nullable=True)
    pe_oi = Column(Float, nullable=True)
    pe_change_oi = Column(Float, nullable=True)
    pe_volume = Column(Float, nullable=True)
    pe_iv = Column(Float, nullable=True)
