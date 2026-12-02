"""
Candle Builder - Build candles from real-time ticks
"""

import asyncio
import logging
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional, Callable
from collections import defaultdict

from ..market_data.engine import Tick, Candle

logger = logging.getLogger(__name__)


class CandleBuilder:
    """
    Build OHLCV candles from tick data.
    
    Supports multiple timeframes: 1m, 3m, 5m, 15m, 30m, 1h, 1D
    """
    
    TIMEFRAMES = {
        '1m': timedelta(minutes=1),
        '3m': timedelta(minutes=3),
        '5m': timedelta(minutes=5),
        '15m': timedelta(minutes=15),
        '30m': timedelta(minutes=30),
        '1h': timedelta(hours=1),
        '1D': timedelta(days=1),
    }
    
    def __init__(self):
        self._active_candles: Dict[str, Dict[str, dict]] = defaultdict(lambda: {})
        self._completed_candles: Dict[str, Dict[str, List[Candle]]] = defaultdict(lambda: defaultdict(list))
        self._callbacks: List[Callable] = []
        self._max_history = 1000  # Max candles to keep in memory
    
    def on_candle_complete(self, callback: Callable):
        """Register callback for completed candles."""
        self._callbacks.append(callback)
    
    async def process_tick(self, tick: Tick):
        """Process incoming tick and update candles."""
        timestamp = tick.timestamp
        
        for tf_name, tf_delta in self.TIMEFRAMES.items():
            candle_key = self._get_candle_key(timestamp, tf_delta)
            
            # Get or create candle
            if candle_key not in self._active_candles[tick.token]:
                self._active_candles[tick.token][candle_key] = self._init_candle(
                    timestamp, tick.ltp, tf_name
                )
            
            candle = self._active_candles[tick.token][candle_key]
            
            # Update candle
            candle['high'] = max(candle['high'], tick.ltp)
            candle['low'] = min(candle['low'], tick.ltp)
            candle['close'] = tick.ltp
            candle['volume'] += tick.volume
            candle['oi'] = tick.oi
            candle['tick_count'] += 1
            
            # Check if candle is complete
            if self._is_candle_complete(timestamp, candle_key, tf_delta):
                completed = Candle(
                    instrument_id=0,  # Will be set by caller
                    timestamp=candle['open_time'],
                    open=candle['open'],
                    high=candle['high'],
                    low=candle['low'],
                    close=candle['close'],
                    volume=candle['volume'],
                    oi=candle['oi']
                )
                
                self._completed_candles[tick.token][tf_name].append(completed)
                
                # Trim history
                if len(self._completed_candles[tick.token][tf_name]) > self._max_history:
                    self._completed_candles[tick.token][tf_name] = \
                        self._completed_candles[tick.token][tf_name][-self._max_history:]
                
                # Notify callbacks
                for callback in self._callbacks:
                    try:
                        await callback(completed, tf_name, tick.token)
                    except Exception as e:
                        logger.error(f"Candle callback error: {e}")
                
                # Start new candle
                del self._active_candles[tick.token][candle_key]
    
    def _get_candle_key(self, timestamp: datetime, delta: timedelta) -> str:
        """Get candle key from timestamp."""
        candle_start = self._align_to_interval(timestamp, delta)
        return candle_start.isoformat()
    
    def _align_to_interval(self, timestamp: datetime, delta: timedelta) -> datetime:
        """Align timestamp to interval boundary."""
        if delta == timedelta(days=1):
            return timestamp.replace(hour=0, minute=0, second=0, microsecond=0)
        
        total_seconds = int(delta.total_seconds())
        ts_seconds = timestamp.hour * 3600 + timestamp.minute * 60 + timestamp.second
        aligned_seconds = (ts_seconds // total_seconds) * total_seconds
        
        return timestamp.replace(
            hour=aligned_seconds // 3600,
            minute=(aligned_seconds % 3600) // 60,
            second=0,
            microsecond=0
        )
    
    def _init_candle(self, timestamp: datetime, open_price: float, tf_name: str) -> dict:
        """Initialize new candle."""
        return {
            'open_time': self._align_to_interval(timestamp, self.TIMEFRAMES[tf_name]),
            'open': open_price,
            'high': open_price,
            'low': open_price,
            'close': open_price,
            'volume': 0,
            'oi': 0,
            'tick_count': 0
        }
    
    def _is_candle_complete(self, timestamp: datetime, candle_key: str, delta: timedelta) -> bool:
        """Check if candle interval is complete."""
        candle_start = datetime.fromisoformat(candle_key)
        candle_end = candle_start + delta
        return timestamp >= candle_end
    
    def get_candles(self, token: str, timeframe: str, count: int = 100) -> List[Candle]:
        """Get historical candles."""
        candles = self._completed_candles[token].get(timeframe, [])
        return candles[-count:]
