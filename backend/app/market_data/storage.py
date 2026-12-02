"""
Candle Storage - Store and retrieve candles from SQLite + Parquet
"""

import logging
from datetime import datetime, timezone
from typing import Dict, List, Optional
import pandas as pd
import os

logger = logging.getLogger(__name__)


class CandleStorage:
    """
    Store candles in SQLite for recent data and Parquet for historical.
    """
    
    def __init__(self, data_dir: str = "./data"):
        self.data_dir = data_dir
        os.makedirs(data_dir, exist_ok=True)
        
        self._recent_candles: Dict[str, List[dict]] = {}  # In-memory recent
        self._max_recent = 1000  # Keep in memory
    
    async def store_candle(self, instrument_id: int, candle_data: dict):
        """Store a candle."""
        key = f"{instrument_id}_{candle_data.get('timeframe', '1m')}"
        
        if key not in self._recent_candles:
            self._recent_candles[key] = []
        
        self._recent_candles[key].append(candle_data)
        
        # Trim in-memory
        if len(self._recent_candles[key]) > self._max_recent:
            self._recent_candles[key] = self._recent_candles[key][-self._max_recent:]
    
    async def get_candles(self, instrument_id: int, timeframe: str, 
                          from_time: datetime, to_time: datetime) -> List[dict]:
        """Get candles for backtesting."""
        key = f"{instrument_id}_{timeframe}"
        candles = self._recent_candles.get(key, [])
        
        # Filter by time
        filtered = [
            c for c in candles
            if from_time <= datetime.fromisoformat(c['timestamp']) <= to_time
        ]
        
        return filtered
    
    async def save_to_parquet(self, instrument_id: int, timeframe: str):
        """Save candles to Parquet file."""
        key = f"{instrument_id}_{timeframe}"
        candles = self._recent_candles.get(key, [])
        
        if not candles:
            return
        
        df = pd.DataFrame(candles)
        filename = f"{self.data_dir}/candles_{instrument_id}_{timeframe}.parquet"
        
        # Append to existing or create new
        if os.path.exists(filename):
            existing = pd.read_parquet(filename)
            df = pd.concat([existing, df]).drop_duplicates(subset=['timestamp'])
        
        df.to_parquet(filename, index=False)
        logger.info(f"Saved {len(df)} candles to {filename}")
    
    async def load_from_parquet(self, instrument_id: int, timeframe: str) -> List[dict]:
        """Load candles from Parquet."""
        filename = f"{self.data_dir}/candles_{instrument_id}_{timeframe}.parquet"
        
        if not os.path.exists(filename):
            return []
        
        df = pd.read_parquet(filename)
        return df.to_dict('records')
