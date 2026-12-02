import pandas as pd

from backend.app.market_data.upstox_paginated import normalize_historical_timestamps


def test_historical_timestamp_normalization_removes_weekend_provider_rows():
    frame = pd.DataFrame({
        "timestamp": [
            "2026-11-08T14:20:00+05:30",  # Sunday
            "2026-11-09T09:15:00+05:30",  # Monday
        ],
        "close": [100.0, 101.0],
    })

    normalized = normalize_historical_timestamps(frame)

    assert len(normalized) == 1
    assert normalized.iloc[0]["close"] == 101.0
    assert str(normalized.iloc[0]["timestamp"].tz) == "Asia/Kolkata"
