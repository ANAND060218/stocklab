"""Build session-aligned OHLCV candles from live market ticks."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

IST = ZoneInfo("Asia/Kolkata")
SESSION_OPEN = time(9, 15)
SESSION_CLOSE = time(15, 30)
TIMEFRAME_DURATIONS = {
    "1m": timedelta(minutes=1),
    "3m": timedelta(minutes=3),
    "5m": timedelta(minutes=5),
    "10m": timedelta(minutes=10),
    "15m": timedelta(minutes=15),
    "30m": timedelta(minutes=30),
    "1h": timedelta(hours=1),
    "1d": timedelta(days=1),
}


@dataclass
class _Candle:
    time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    last_tick_at: datetime

    def as_dict(self, complete: bool) -> dict[str, Any]:
        return {
            "time": int(self.time.timestamp()),
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "volume": self.volume,
            "is_complete": complete,
        }


def _bucket_start(timestamp: datetime, timeframe: str) -> datetime:
    duration = TIMEFRAME_DURATIONS.get(timeframe)
    if duration is None:
        raise ValueError(f"Unsupported live candle timeframe: {timeframe}.")

    local_time = timestamp.astimezone(IST)
    session_start = datetime.combine(local_time.date(), SESSION_OPEN, tzinfo=IST)
    elapsed = local_time - session_start
    if timeframe == "1d" or elapsed.total_seconds() < 0:
        return session_start
    duration_seconds = duration.total_seconds()
    bucket_number = int(elapsed.total_seconds() // duration_seconds)
    return session_start + timedelta(seconds=bucket_number * duration_seconds)


def _candle_end(timestamp: Any, timeframe: str) -> datetime:
    duration = TIMEFRAME_DURATIONS.get(timeframe)
    if duration is None:
        raise ValueError(f"Unsupported candle timeframe: {timeframe}.")
    candle_time = pd.Timestamp(timestamp)
    candle_time = (
        candle_time.tz_localize(IST)
        if candle_time.tzinfo is None
        else candle_time.tz_convert(IST)
    )
    session_close = datetime.combine(candle_time.date(), SESSION_CLOSE, tzinfo=IST)
    nominal_end = candle_time.to_pydatetime() + duration
    if timeframe == "1d" or (
        candle_time.time() < SESSION_CLOSE and nominal_end > session_close
    ):
        return session_close
    return nominal_end


def keep_completed_candles(
    frame: pd.DataFrame, timeframe: str, as_of: datetime | None = None
) -> pd.DataFrame:
    if timeframe not in TIMEFRAME_DURATIONS:
        raise ValueError(f"Unsupported candle timeframe: {timeframe}.")
    if frame.empty:
        return frame.copy()

    index = pd.DatetimeIndex(frame.index)
    index = index.tz_localize(IST) if index.tz is None else index.tz_convert(IST)
    boundary = pd.Timestamp(as_of or datetime.now(IST))
    boundary = boundary.tz_localize(IST) if boundary.tzinfo is None else boundary.tz_convert(IST)
    completed = [_candle_end(timestamp, timeframe) <= boundary.to_pydatetime() for timestamp in index]
    return frame.loc[completed].copy()


def candle_close_time(timestamp: Any, timeframe: str) -> datetime:
    return _candle_end(timestamp, timeframe)


def is_market_session_open(as_of: datetime | None = None) -> bool:
    timestamp = pd.Timestamp(as_of or datetime.now(IST))
    timestamp = timestamp.tz_localize(IST) if timestamp.tzinfo is None else timestamp.tz_convert(IST)
    local_time = timestamp.to_pydatetime()
    return (
        local_time.weekday() < 5
        and SESSION_OPEN <= local_time.time() < SESSION_CLOSE
    )


class LiveCandleBuilder:
    """Keep the current candle per symbol/timeframe without filling missing ticks."""

    def __init__(self, timeframes: tuple[str, ...] = tuple(TIMEFRAME_DURATIONS)) -> None:
        unknown = set(timeframes) - set(TIMEFRAME_DURATIONS)
        if unknown:
            raise ValueError(f"Unsupported live candle timeframe(s): {', '.join(sorted(unknown))}.")
        self._timeframes = timeframes
        self._candles: dict[tuple[str, str], _Candle] = {}
        self._last_trade_timestamp: dict[str, int | None] = {}

    def update(
        self,
        symbol: str,
        price: float,
        timestamp: datetime,
        trade_quantity: float = 0.0,
        trade_timestamp: int | None = None,
    ) -> dict[str, dict[str, Any]]:
        if price <= 0:
            raise ValueError("A live candle price must be positive.")
        if timestamp.tzinfo is None:
            raise ValueError("A live tick timestamp must include a timezone.")

        normalized_symbol = symbol.strip().upper()
        event_time = timestamp.astimezone(IST)
        if not SESSION_OPEN <= event_time.timetz().replace(tzinfo=None) < SESSION_CLOSE:
            return {}
        volume_delta = 0.0
        if trade_timestamp is not None and trade_quantity > 0:
            if self._last_trade_timestamp.get(normalized_symbol) != trade_timestamp:
                volume_delta = trade_quantity
                self._last_trade_timestamp[normalized_symbol] = trade_timestamp

        result: dict[str, dict[str, Any]] = {}
        for timeframe in self._timeframes:
            key = (normalized_symbol, timeframe)
            bucket_time = _bucket_start(event_time, timeframe)
            current = self._candles.get(key)
            completed = None
            if current is None or bucket_time > current.time:
                if current is not None:
                    completed = current.as_dict(complete=True)
                current = _Candle(
                    time=bucket_time,
                    open=price,
                    high=price,
                    low=price,
                    close=price,
                    volume=volume_delta,
                    last_tick_at=event_time,
                )
                self._candles[key] = current
            elif bucket_time == current.time and event_time >= current.last_tick_at:
                current.high = max(current.high, price)
                current.low = min(current.low, price)
                current.close = price
                current.volume += volume_delta
                current.last_tick_at = event_time
            result[timeframe] = {
                **current.as_dict(
                    complete=_candle_end(bucket_time, timeframe) <= event_time
                ),
                "completed_candle": completed,
            }
        return result

    def get_candle(
        self, symbol: str, timeframe: str, now: datetime | None = None
    ) -> dict[str, Any] | None:
        current = self._candles.get((symbol.strip().upper(), timeframe))
        if current is None:
            return None
        current_time = (now or datetime.now(IST)).astimezone(IST)
        return current.as_dict(
            complete=_candle_end(current.time, timeframe) <= current_time
        )

    def current_frame(self, symbol: str, timeframe: str) -> pd.DataFrame:
        candle = self.get_candle(symbol, timeframe)
        if candle is None:
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
        timestamp = pd.Timestamp(candle["time"], unit="s", tz="UTC").tz_convert(IST)
        frame = pd.DataFrame(
            [{key: candle[key] for key in ("open", "high", "low", "close", "volume")}],
            index=pd.DatetimeIndex([timestamp]),
        )
        frame.attrs["is_complete"] = candle["is_complete"]
        return frame

