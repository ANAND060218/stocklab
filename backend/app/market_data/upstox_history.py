"""Historical OHLCV candles from Upstox API V3."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta
from urllib.parse import quote
from typing import Awaitable, Callable
from zoneinfo import ZoneInfo

import httpx
import pandas as pd

from backend.app.core.config import settings

IST = ZoneInfo("Asia/Kolkata")
UPSTOX_BASE_URL = "https://api.upstox.com"

INSTRUMENT_KEYS = {
    "NIFTY": "NSE_INDEX|Nifty 50",
    "NIFTY 50": "NSE_INDEX|Nifty 50",
    "^NSEI": "NSE_INDEX|Nifty 50",
    "BANKNIFTY": "NSE_INDEX|Nifty Bank",
    "BANK NIFTY": "NSE_INDEX|Nifty Bank",
    "^NSEBANK": "NSE_INDEX|Nifty Bank",
    "FINNIFTY": "NSE_INDEX|Nifty Fin Service",
    "FIN NIFTY": "NSE_INDEX|Nifty Fin Service",
    "MIDCPNIFTY": "NSE_INDEX|NIFTY MID SELECT",
    "SENSEX": "BSE_INDEX|SENSEX",
    "^BSESN": "BSE_INDEX|SENSEX",
    "RELIANCE": "NSE_EQ|INE002A01018",
    "TCS": "NSE_EQ|INE467B01029",
    "INFY": "NSE_EQ|INE009A01021",
    "HDFCBANK": "NSE_EQ|INE040A01034",
    "ICICIBANK": "NSE_EQ|INE090A01021",
    "SBIN": "NSE_EQ|INE062A01020",
    "BHARTIARTL": "NSE_EQ|INE397D01024",
    "LT": "NSE_EQ|INE018A01030",
    "AXISBANK": "NSE_EQ|INE238A01034",
    "KOTAKBANK": "NSE_EQ|INE237A01028",
    "BAJFINANCE": "NSE_EQ|INE296A01024",
    "MARUTI": "NSE_EQ|INE585B01010",
    "TITAN": "NSE_EQ|INE280A01028",
    "SUNPHARMA": "NSE_EQ|INE044A01036",
    "ITC": "NSE_EQ|INE154A01025",
    "TATASTEEL": "NSE_EQ|INE081A01020",
}

TIMEFRAME_UNITS = {
    "1m": ("minutes", 1),
    "3m": ("minutes", 3),
    "5m": ("minutes", 5),
    "10m": ("minutes", 10),
    "15m": ("minutes", 15),
    "30m": ("minutes", 30),
    "1h": ("hours", 1),
    "1d": ("days", 1),
}


def has_instrument_key(symbol: str) -> bool:
    return symbol.strip().upper() in INSTRUMENT_KEYS


class CandleFrameCache:
    """Share concurrent provider requests and retain immutable frame snapshots briefly."""

    MAX_ENTRIES = 128

    def __init__(self) -> None:
        self._values: dict[tuple[str, ...], tuple[float, pd.DataFrame]] = {}
        self._inflight: dict[tuple[str, ...], asyncio.Task[pd.DataFrame]] = {}
        self._lock = asyncio.Lock()

    async def get_or_load(
        self,
        key: tuple[str, ...],
        ttl_seconds: float,
        loader: Callable[[], Awaitable[pd.DataFrame]],
    ) -> pd.DataFrame:
        async with self._lock:
            cached = self._values.get(key)
            if cached and cached[0] > time.monotonic():
                return cached[1].copy(deep=True)
            task = self._inflight.get(key)
            if task is None:
                task = asyncio.create_task(loader())
                self._inflight[key] = task

        try:
            frame = await asyncio.shield(task)
        except BaseException:
            async with self._lock:
                if self._inflight.get(key) is task and task.done():
                    self._inflight.pop(key, None)
            raise

        async with self._lock:
            if key not in self._values and len(self._values) >= self.MAX_ENTRIES:
                self._values.pop(next(iter(self._values)))
            self._values[key] = (time.monotonic() + ttl_seconds, frame.copy(deep=True))
            if self._inflight.get(key) is task:
                self._inflight.pop(key, None)
        return frame.copy(deep=True)


_CANDLE_CACHE = CandleFrameCache()


async def _fetch_historical_candles(
    symbol: str, timeframe: str, days: int
) -> pd.DataFrame:
    if not settings.UPSTOX_ACCESS_TOKEN:
        raise RuntimeError("UPSTOX_ACCESS_TOKEN is not configured.")
    normalized_symbol = symbol.strip().upper()
    instrument_key = INSTRUMENT_KEYS.get(normalized_symbol)
    if not instrument_key:
        raise RuntimeError(f"No Upstox instrument key is configured for {symbol}.")
    if timeframe not in TIMEFRAME_UNITS:
        raise RuntimeError(f"Upstox historical candles do not support timeframe {timeframe}.")

    unit, interval = TIMEFRAME_UNITS[timeframe]
    today = datetime.now(IST).date()
    # Upstox V3 limits 1-15 minute requests to the latest month.
    requested_days = min(days, 30) if unit == "minutes" and interval <= 15 else days
    from_date = today - timedelta(days=requested_days)
    instrument_path = quote(instrument_key, safe="")
    path = (
        f"/v3/historical-candle/{instrument_path}/{unit}/{interval}/"
        f"{today.isoformat()}/{from_date.isoformat()}"
    )

    try:
        async with httpx.AsyncClient(
            base_url=UPSTOX_BASE_URL,
            timeout=30.0,
            headers={
                "Authorization": f"Bearer {settings.UPSTOX_ACCESS_TOKEN}",
                "Accept": "application/json",
            },
        ) as client:
            response = await client.get(path)
    except httpx.HTTPError as exc:
        raise RuntimeError("Could not connect to the Upstox historical-candle API.") from exc

    try:
        payload = response.json()
    except ValueError as exc:
        raise RuntimeError(
            f"Upstox returned a non-JSON candle response (HTTP {response.status_code})."
        ) from exc
    if response.status_code >= 400 or payload.get("status") != "success":
        detail = payload.get("errors") or payload.get("message") or payload.get("error")
        errors = detail if isinstance(detail, list) else []
        if any(
            isinstance(error, dict) and error.get("errorCode") == "UDAPI100050"
            for error in errors
        ):
            raise RuntimeError(
                "Upstox rejected the configured access token (UDAPI100050). Generate a fresh "
                "access token, replace UPSTOX_ACCESS_TOKEN in the StockLab root .env file, and restart "
                "the backend. Do not share the token."
            )
        raise RuntimeError(f"Upstox historical-candle request failed: {detail or response.status_code}")

    candles = (payload.get("data") or {}).get("candles", [])
    if not candles:
        raise RuntimeError(
            f"Upstox returned no {timeframe} candles for {symbol} from "
            f"{from_date.isoformat()} through {today.isoformat()}."
        )
    frame = pd.DataFrame(
        [candle[:6] for candle in candles],
        columns=["timestamp", "open", "high", "low", "close", "volume"],
    )
    timestamps = pd.to_datetime(frame["timestamp"], utc=True, errors="coerce")
    frame = frame.drop(columns=["timestamp"])
    frame.index = timestamps.dt.tz_convert(IST)
    frame = frame.loc[~frame.index.isna()]
    frame = frame.apply(pd.to_numeric, errors="coerce")
    frame = frame.dropna(subset=["open", "high", "low", "close"]).sort_index()
    if frame.empty:
        raise RuntimeError(f"Upstox returned no usable OHLC candles for {symbol}.")
    return frame


async def _fetch_intraday_candles(symbol: str, timeframe: str) -> pd.DataFrame:
    """Fetch current-session candles from Upstox's dedicated intraday V3 endpoint."""
    if not settings.UPSTOX_ACCESS_TOKEN:
        raise RuntimeError("UPSTOX_ACCESS_TOKEN is not configured.")
    normalized_symbol = symbol.strip().upper()
    instrument_key = INSTRUMENT_KEYS.get(normalized_symbol)
    if not instrument_key:
        raise RuntimeError(f"No Upstox instrument key is configured for {symbol}.")
    if timeframe not in TIMEFRAME_UNITS:
        raise RuntimeError(f"Upstox intraday candles do not support timeframe {timeframe}.")

    unit, interval = TIMEFRAME_UNITS[timeframe]
    instrument_path = quote(instrument_key, safe="")
    path = f"/v3/historical-candle/intraday/{instrument_path}/{unit}/{interval}"
    try:
        async with httpx.AsyncClient(
            base_url=UPSTOX_BASE_URL,
            timeout=30.0,
            headers={
                "Authorization": f"Bearer {settings.UPSTOX_ACCESS_TOKEN}",
                "Accept": "application/json",
            },
        ) as client:
            response = await client.get(path)
    except httpx.HTTPError as exc:
        raise RuntimeError("Could not connect to the Upstox intraday-candle API.") from exc

    try:
        payload = response.json()
    except ValueError as exc:
        raise RuntimeError(
            f"Upstox returned a non-JSON intraday-candle response (HTTP {response.status_code})."
        ) from exc
    if response.status_code >= 400 or payload.get("status") != "success":
        detail = payload.get("errors") or payload.get("message") or payload.get("error")
        raise RuntimeError(f"Upstox intraday-candle request failed: {detail or response.status_code}")

    candles = (payload.get("data") or {}).get("candles", [])
    if not candles:
        return pd.DataFrame(
            columns=["open", "high", "low", "close", "volume"],
            index=pd.DatetimeIndex([], tz=IST),
        )
    frame = pd.DataFrame(
        [candle[:6] for candle in candles],
        columns=["timestamp", "open", "high", "low", "close", "volume"],
    )
    timestamps = pd.to_datetime(frame["timestamp"], utc=True, errors="coerce")
    frame = frame.drop(columns=["timestamp"])
    frame.index = timestamps.dt.tz_convert(IST)
    frame = frame.loc[~frame.index.isna()]
    frame = frame.loc[frame.index.date == datetime.now(IST).date()]
    frame = frame.apply(pd.to_numeric, errors="coerce")
    frame = frame.dropna(subset=["open", "high", "low", "close"]).sort_index()
    return frame


async def get_historical_candles(
    symbol: str, timeframe: str, days: int
) -> pd.DataFrame:
    normalized_symbol = symbol.strip().upper()
    return await _CANDLE_CACHE.get_or_load(
        (
            "historical",
            INSTRUMENT_KEYS.get(normalized_symbol, normalized_symbol),
            timeframe,
            str(days),
        ),
        1800,
        lambda: _fetch_historical_candles(normalized_symbol, timeframe, days),
    )


async def get_intraday_candles(symbol: str, timeframe: str) -> pd.DataFrame:
    normalized_symbol = symbol.strip().upper()
    return await _CANDLE_CACHE.get_or_load(
        (
            "intraday",
            INSTRUMENT_KEYS.get(normalized_symbol, normalized_symbol),
            timeframe,
        ),
        5,
        lambda: _fetch_intraday_candles(normalized_symbol, timeframe),
    )
