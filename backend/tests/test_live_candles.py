from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
import pandas as pd

from backend.app.market_data.live_candles import (
    LiveCandleBuilder,
    _bucket_start,
    candle_close_time,
    is_market_session_open,
    keep_completed_candles,
)

IST = ZoneInfo("Asia/Kolkata")


@pytest.mark.parametrize(
    ("timestamp", "timeframe", "expected"),
    [
        ("2026-11-12 09:15:12", "5m", "2026-11-12 09:15:00"),
        ("2026-11-12 09:24:59", "10m", "2026-11-12 09:15:00"),
        ("2026-11-12 09:25:00", "10m", "2026-11-12 09:25:00"),
        ("2026-11-12 10:15:00", "1h", "2026-11-12 10:15:00"),
        ("2026-11-12 15:29:00", "1h", "2026-11-12 15:15:00"),
    ],
)
def test_live_candle_buckets_align_to_market_open(timestamp, timeframe, expected):
    value = datetime.strptime(timestamp, "%Y-%m-%d %H:%M:%S").replace(tzinfo=IST)
    assert _bucket_start(value, timeframe).strftime("%Y-%m-%d %H:%M:%S") == expected


def test_live_candle_updates_ohlc_and_deduplicates_trade_volume():
    builder = LiveCandleBuilder(("1m",))
    first_time = datetime(2026, 11, 12, 9, 15, 1, tzinfo=IST)
    second_time = datetime(2026, 11, 12, 9, 15, 2, tzinfo=IST)

    builder.update("RELIANCE", 100, first_time, 5, 1_731_411_000_000)
    result = builder.update("RELIANCE", 102, second_time, 5, 1_731_411_000_000)

    candle = result["1m"]
    assert (candle["open"], candle["high"], candle["low"], candle["close"]) == (
        100,
        102,
        100,
        102,
    )
    assert candle["volume"] == 5
    assert candle["is_complete"] is False


def test_live_candle_marks_old_bar_complete_after_bucket_changes():
    builder = LiveCandleBuilder(("1m",))
    builder.update("NIFTY 50", 100, datetime(2026, 11, 12, 9, 15, tzinfo=IST))

    updated = builder.update("NIFTY 50", 101, datetime(2026, 11, 12, 9, 16, tzinfo=IST))

    assert updated["1m"]["time"] == int(
        datetime(2026, 11, 12, 9, 16, tzinfo=IST).timestamp()
    )
    assert builder.get_candle(
        "NIFTY 50", "1m", datetime(2026, 11, 12, 9, 16, tzinfo=IST)
    )["is_complete"] is False


def test_live_candle_ignores_out_of_order_tick():
    builder = LiveCandleBuilder(("1m",))
    builder.update("TCS", 100, datetime(2026, 11, 12, 9, 15, 2, tzinfo=IST))

    candle = builder.update(
        "TCS", 90, datetime(2026, 11, 12, 9, 15, 1, tzinfo=IST)
    )["1m"]

    assert candle["close"] == 100


def test_missing_ticks_do_not_create_synthetic_candles():
    builder = LiveCandleBuilder(("1m",))
    builder.update("TCS", 100, datetime(2026, 11, 12, 9, 15, tzinfo=IST))

    update = builder.update(
        "TCS", 105, datetime(2026, 11, 12, 9, 20, tzinfo=IST)
    )["1m"]

    assert update["time"] == int(
        datetime(2026, 11, 12, 9, 20, tzinfo=IST).timestamp()
    )
    assert update["completed_candle"]["time"] == int(
        datetime(2026, 11, 12, 9, 15, tzinfo=IST).timestamp()
    )


def test_daily_and_final_hourly_candles_close_at_market_close():
    date = datetime(2026, 11, 12, 0, 0, tzinfo=IST)
    final_hour = datetime(2026, 11, 12, 15, 15, tzinfo=IST)

    assert candle_close_time(date, "1d") == datetime(2026, 11, 12, 15, 30, tzinfo=IST)
    assert candle_close_time(final_hour, "1h") == datetime(2026, 11, 12, 15, 30, tzinfo=IST)


@pytest.mark.parametrize(
    ("timestamp", "expected"),
    [
        ("2026-11-20 09:15:00", True),
        ("2026-11-20 15:29:59", True),
        ("2026-11-20 15:30:00", False),
        ("2026-11-20 17:57:00", False),
        ("2026-11-21 10:00:00", False),
    ],
)
def test_market_session_open_uses_ist_weekday_and_exchange_hours(timestamp, expected):
    as_of = datetime.strptime(timestamp, "%Y-%m-%d %H:%M:%S").replace(tzinfo=IST)
    assert is_market_session_open(as_of) is expected


def test_keep_completed_candles_excludes_the_current_partial_bar():
    index = pd.DatetimeIndex(
        [
            datetime(2026, 11, 12, 9, 55, tzinfo=IST),
            datetime(2026, 11, 12, 10, 0, tzinfo=IST),
        ]
    )
    frame = pd.DataFrame(
        [{"close": 100}, {"close": 101}],
        index=index,
    )

    completed = keep_completed_candles(
        frame,
        "5m",
        datetime(2026, 11, 12, 10, 0, 30, tzinfo=IST),
    )

    assert list(completed.index) == [index[0]]
    assert candle_close_time(completed.index[-1], "5m") == datetime(
        2026, 11, 12, 10, 0, tzinfo=IST
    )
