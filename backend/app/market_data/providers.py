"""
Market Data Providers - Upstox V2 (with EC2 Gateway) & Yahoo Finance fallback
"""

import asyncio
import logging
import os
from datetime import datetime, timezone
from typing import Dict, List, Optional, Any
import httpx

from .engine import Instrument, Tick, Candle
from backend.app.core.config import settings

logger = logging.getLogger(__name__)

UPSTOX_GATEWAY_URL = os.getenv("UPSTOX_GATEWAY_URL", settings.UPSTOX_GATEWAY_URL)
if not UPSTOX_GATEWAY_URL.endswith("/upstox") and not "upstox" in UPSTOX_GATEWAY_URL:
    UPSTOX_GATEWAY_URL = f"{UPSTOX_GATEWAY_URL.rstrip('/')}/upstox"


class UpstoxProvider:
    """Upstox V2 API provider via AWS EC2 Static IP Gateway."""

    def __init__(self, gateway_url: str = UPSTOX_GATEWAY_URL):
        self.gateway_url = gateway_url.rstrip("/")
        self._client = httpx.AsyncClient(timeout=25.0)
        self._connected = False

    async def connect(self) -> bool:
        """Check connection to Upstox Gateway."""
        try:
            resp = await self._client.get(f"{self.gateway_url}/health")
            if resp.status_code == 200 and resp.json().get("status") == "online":
                self._connected = True
                logger.info(f"Connected to Upstox Gateway at {self.gateway_url}")
                return True
        except Exception as e:
            logger.warning(f"Upstox Gateway check failed: {e}")
        return False

    async def get_quote(self, symbol: str) -> Optional[Dict[str, Any]]:
        """Get real-time market quote."""
        try:
            resp = await self._client.get(f"{self.gateway_url}/quote", params={"symbol": symbol})
            if resp.status_code == 200:
                return resp.json()
        except Exception as e:
            logger.error(f"Error fetching Upstox quote for {symbol}: {e}")
        return None

    async def get_market_depth(self, symbol: str) -> Optional[Dict[str, Any]]:
        """Return the broker quote payload, including depth when Upstox provides it."""
        return await self.get_quote(symbol)

    async def get_option_chain(self, symbol: str, expiry_date: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Get full option chain with strikes, OI, IV, PCR and Greeks."""
        try:
            params = {"symbol": symbol}
            if expiry_date:
                params["expiry_date"] = expiry_date
            resp = await self._client.get(f"{self.gateway_url}/option-chain", params=params)
            if resp.status_code == 200:
                return resp.json()
        except Exception as e:
            logger.error(f"Error fetching Upstox option chain for {symbol}: {e}")
        return None

    async def get_candles(self, symbol: str, interval: str = "1minute") -> Optional[List[List[Any]]]:
        """Get intraday candles with native IST timestamps."""
        try:
            resp = await self._client.get(f"{self.gateway_url}/candles", params={"symbol": symbol, "interval": interval})
            if resp.status_code == 200:
                return resp.json().get("data", {}).get("candles", [])
        except Exception as e:
            logger.error(f"Error fetching Upstox candles for {symbol}: {e}")
        return None

    async def close(self):
        await self._client.aclose()
        self._connected = False


class GrowwProvider:
    """Groww API integration for market data (Legacy)."""
    
    def __init__(self, api_key: str = "", access_token: str = ""):
        self.api_key = api_key
        self.access_token = access_token
        self._client = httpx.AsyncClient(timeout=30.0)
        self._connected = False
    
    async def connect(self) -> bool:
        return True
    
    async def close(self):
        await self._client.aclose()


class YFinanceProvider:
    """Yahoo Finance provider for deep historical backtests."""
    
    async def get_historical(self, symbol: str, period: str = "1mo", 
                             interval: str = "1m") -> List[Dict]:
        """Get historical data."""
        try:
            import yfinance as yf
            ticker = yf.Ticker(symbol)
            hist = ticker.history(period=period, interval=interval)
            
            candles = []
            for idx, row in hist.iterrows():
                candles.append({
                    'timestamp': idx.to_pydatetime(),
                    'open': row['Open'],
                    'high': row['High'],
                    'low': row['Low'],
                    'close': row['Close'],
                    'volume': row['Volume']
                })
            return candles
        except Exception as e:
            logger.error(f"YFinance error: {e}")
            return []
