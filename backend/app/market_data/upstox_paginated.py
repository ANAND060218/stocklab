"""
Upstox Paginated Historical Data Engine
Fetches multi-year continuous intraday (1m, 3m, 5m, 15m, 30m, 1h, 1d) candles
directly from Upstox API using calendar month-by-month pagination looping.
Covers January 2022 to present day without 60-day limits.
"""

import calendar
import logging
import time
import urllib.parse
import urllib.request
import json
from datetime import date, datetime, timedelta
from typing import Optional, List, Tuple
import pandas as pd
from zoneinfo import ZoneInfo

from backend.app.core.config import settings

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")

UPSTOX_KEYS = {
    "NIFTY 50": "NSE_INDEX|Nifty 50",
    "NIFTY": "NSE_INDEX|Nifty 50",
    "^NSEI": "NSE_INDEX|Nifty 50",
    "BANKNIFTY": "NSE_INDEX|Nifty Bank",
    "BANK NIFTY": "NSE_INDEX|Nifty Bank",
    "^NSEBANK": "NSE_INDEX|Nifty Bank",
    "FINNIFTY": "NSE_INDEX|Nifty Fin Service",
    "SENSEX": "BSE_INDEX|SENSEX",
    "MIDCPNIFTY": "NSE_INDEX|NIFTY MID SELECT",
    "RELIANCE": "NSE_EQ|INE002A01018",
    "TCS": "NSE_EQ|INE467B01029",
    "INFY": "NSE_EQ|INE009A01021",
    "HDFCBANK": "NSE_EQ|INE040A01034",
    "ICICIBANK": "NSE_EQ|INE090A01021",
    "SBIN": "NSE_EQ|INE062A01020",
    "AXISBANK": "NSE_EQ|INE238A01034",
    "LT": "NSE_EQ|INE018A01030",
    "ITC": "NSE_EQ|INE154A01025",
    "MARUTI": "NSE_EQ|INE585B01010",
    "TITAN": "NSE_EQ|INE280A01028",
    "SUNPHARMA": "NSE_EQ|INE044A01036",
    "TATASTEEL": "NSE_EQ|INE081A01020",
}


def get_month_ranges(start_date: date, end_date: date) -> List[Tuple[date, date]]:
    """Divides any time interval into month-by-month chunk tuples."""
    ranges = []
    curr = start_date
    while curr <= end_date:
        last_day = calendar.monthrange(curr.year, curr.month)[1]
        chunk_end = min(date(curr.year, curr.month, last_day), end_date)
        ranges.append((curr, chunk_end))
        if chunk_end.month == 12:
            curr = date(chunk_end.year + 1, 1, 1)
        else:
            curr = date(chunk_end.year, chunk_end.month + 1, 1)
    return ranges


def normalize_historical_timestamps(frame: pd.DataFrame) -> pd.DataFrame:
    """Normalize provider timestamps to IST and remove non-trading weekdays."""
    if frame.empty or "timestamp" not in frame.columns:
        return frame.copy()
    result = frame.copy()
    parsed_timestamps = pd.to_datetime(result["timestamp"], errors="coerce")
    if parsed_timestamps.dt.tz is None:
        parsed_timestamps = parsed_timestamps.dt.tz_localize(IST)
    else:
        parsed_timestamps = parsed_timestamps.dt.tz_convert(IST)
    result["timestamp"] = parsed_timestamps
    result = result.dropna(subset=["timestamp"])
    return result.loc[result["timestamp"].dt.dayofweek < 5].copy()


def _gateway_candles(
    symbol: str,
    from_date_str: str,
    to_date_str: str,
    interval: str,
) -> list:
    gateway = settings.UPSTOX_GATEWAY_URL.rstrip("/")
    if not gateway.endswith("/upstox") and "/upstox/" not in gateway:
        gateway = f"{gateway}/upstox"
    query = urllib.parse.urlencode({
        "symbol": symbol,
        "from_date": from_date_str,
        "to_date": to_date_str,
        "interval": interval,
    })
    request = urllib.request.Request(
        f"{gateway}/historical-candles?{query}",
        headers={"Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return payload.get("data", {}).get("candles", [])


def fetch_upstox_paginated(symbol: str, from_date_str: str, to_date_str: str, interval: str = "5m") -> pd.DataFrame:
    """
    Fetches continuous multi-year candles using month-by-month pagination loop.
    Returns standard clean DataFrame indexed by IST timestamp with columns:
    [open, high, low, close, volume, oi].
    """
    if not settings.UPSTOX_ACCESS_TOKEN:
        raise RuntimeError("UPSTOX_ACCESS_TOKEN is not configured.")

    clean_sym = symbol.upper().replace("%20", " ")
    instrument_key = UPSTOX_KEYS.get(clean_sym)
    if not instrument_key:
        for k, v in UPSTOX_KEYS.items():
            if k in clean_sym or clean_sym in k:
                instrument_key = v
                break

    if not instrument_key:
        raise ValueError(f"No Upstox instrument key is configured for {symbol}.")

    start_d = datetime.strptime(from_date_str, "%Y-%m-%d").date()
    end_d = datetime.strptime(to_date_str, "%Y-%m-%d").date()

    # Safety clamp: Upstox history starts Jan 2022
    min_date = date(2022, 1, 1)
    if start_d < min_date:
        start_d = min_date

    ranges = get_month_ranges(start_d, end_d)
    all_candles = []

    gateway_failed = False
    # Route through the static-IP gateway first. Analytics-token account/data
    # access is restricted by source IP; the gateway owns the whitelisted IP.
    for f, t in ranges:
        try:
            all_candles.extend(
                _gateway_candles(
                    clean_sym,
                    f.strftime("%Y-%m-%d"),
                    t.strftime("%Y-%m-%d"),
                    "1d" if interval in {"1d", "day", "daily"} else interval,
                )
            )
        except Exception as exc:
            gateway_failed = True
            logger.warning(
                "Upstox gateway historical fetch failed for %s to %s: %s",
                f,
                t,
                exc,
            )
            break

    if all_candles:
        pass
    # If the gateway is unavailable, retain the direct-provider fallback for
    # deployments that use a standard non-IP-restricted OAuth token.
    elif gateway_failed and interval in ["1d", "day", "daily"]:
        url = f"https://api.upstox.com/v2/historical-candle/{urllib.parse.quote(instrument_key)}/day/{to_date_str}/{from_date_str}"
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "Accept": "application/json",
                    "Authorization": f"Bearer {settings.UPSTOX_ACCESS_TOKEN}",
                    "User-Agent": "StockLab",
                },
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                all_candles = data.get("data", {}).get("candles", [])
        except Exception as e:
            logger.warning(f"Direct Upstox daily fetch failed: {e}")
    elif gateway_failed:
        # Intraday: paginate 1-minute chunks month-by-month
        for f, t in ranges:
            f_str = f.strftime("%Y-%m-%d")
            t_str = t.strftime("%Y-%m-%d")
            url = f"https://api.upstox.com/v2/historical-candle/{urllib.parse.quote(instrument_key)}/1minute/{t_str}/{f_str}"
            try:
                req = urllib.request.Request(
                    url,
                    headers={
                        "Accept": "application/json",
                        "Authorization": f"Bearer {settings.UPSTOX_ACCESS_TOKEN}",
                        "User-Agent": "StockLab",
                    },
                )
                with urllib.request.urlopen(req, timeout=10) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    c = data.get("data", {}).get("candles", [])
                    all_candles.extend(c)
            except Exception as e:
                logger.warning(f"Upstox chunk {f_str} to {t_str} failed: {e}")
            time.sleep(0.015)

    if not all_candles:
        return pd.DataFrame()

    df = pd.DataFrame(all_candles, columns=["timestamp", "open", "high", "low", "close", "volume", "oi"])
    # Exchange candles cannot exist on weekends. Remove any provider padding
    # before resampling so Sunday timestamps never reach derivative pricing.
    df = normalize_historical_timestamps(df)
    if df.empty:
        return pd.DataFrame()
    df = df.drop_duplicates(subset=["timestamp"]).sort_values("timestamp").set_index("timestamp")

    # Resample to target interval if needed
    rule_map = {
        "3m": "3min",
        "5m": "5min",
        "10m": "10min",
        "15m": "15min",
        "30m": "30min",
        "1h": "60min"
    }
    if interval in rule_map:
        rule = rule_map[interval]
        df = df.resample(
            rule,
            origin="start_day",
            offset="9h15min",
            label="left",
            closed="left",
        ).agg({
            "open": "first",
            "high": "max",
            "low": "min",
            "close": "last",
            "volume": "sum",
            "oi": "last"
        }).dropna()
    return df
