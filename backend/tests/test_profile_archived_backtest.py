import pandas as pd
import pytest

from backend.profile_archived_backtest import _prepare_underlying_candles


def test_minute_source_aggregation_keeps_only_complete_strategy_bars():
    index = pd.date_range(
        "2026-08-14 09:15",
        periods=8,
        freq="1min",
        tz="Asia/Kolkata",
        name="timestamp",
    )
    frame = pd.DataFrame(
        {
            "open": range(100, 108),
            "high": range(101, 109),
            "low": range(99, 107),
            "close": range(100, 108),
            "volume": [10] * 8,
        },
        index=index,
    )

    candles, report = _prepare_underlying_candles(frame, timeframe="5m")

    assert len(candles) == 1
    assert candles.index[0] == pd.Timestamp("2026-08-14 09:20", tz="Asia/Kolkata")
    assert candles.iloc[0].to_dict() == {
        "open": 100,
        "high": 105,
        "low": 99,
        "close": 104,
        "volume": 50,
    }
    assert report == {
        "source_interval_minutes": 1,
        "aggregation": "1m_to_5m",
        "dropped_incomplete_buckets": 1,
        "dropped_empty_buckets": 0,
    }


def test_profile_rejects_unrecognized_source_interval():
    index = pd.date_range(
        "2026-08-14 09:15",
        periods=3,
        freq="2min",
        tz="Asia/Kolkata",
        name="timestamp",
    )
    frame = pd.DataFrame(
        {
            "open": [100, 100, 100],
            "high": [101, 101, 101],
            "low": [99, 99, 99],
            "close": [100, 100, 100],
        },
        index=index,
    )

    with pytest.raises(ValueError, match="source interval is 2 minutes"):
        _prepare_underlying_candles(frame, timeframe="5m")
