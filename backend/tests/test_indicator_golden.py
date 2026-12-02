"""Optional comparison harness for owner-provided TradingView exports."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from backend.app.indicators import calculate_indicator_series

REFERENCE_PATH = Path(__file__).parent / "golden" / "indicators_reference.csv"
REQUIRED_COLUMNS = {
    "timestamp",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "indicator_type",
    "indicator_config_json",
    "output_column",
    "expected_value",
    "warmup_bars",
}


def test_tradingview_indicator_reference_export():
    if not REFERENCE_PATH.exists():
        pytest.skip("provide tradingview export")
    reference = pd.read_csv(REFERENCE_PATH)
    missing = REQUIRED_COLUMNS - set(reference.columns)
    assert not missing, f"Reference CSV is missing columns: {sorted(missing)}"

    group_columns = ("indicator_type", "indicator_config_json", "output_column")
    for (indicator_type, config_json, output_column), rows in reference.groupby(
        list(group_columns),
        sort=False,
    ):
        config = json.loads(config_json)
        assert config["type"].upper() == str(indicator_type).upper()
        candles = rows.drop_duplicates("timestamp").copy()
        candles["timestamp"] = pd.to_datetime(candles["timestamp"], utc=True)
        candles = candles.set_index("timestamp").sort_index()
        frame = candles[["open", "high", "low", "close", "volume"]].apply(
            pd.to_numeric,
            errors="raise",
        )
        values = calculate_indicator_series(
            frame,
            [config],
            include_defaults=False,
        )
        assert output_column in values, f"Missing output column {output_column!r}"
        expected = (
            rows.assign(timestamp=pd.to_datetime(rows["timestamp"], utc=True))
            .set_index("timestamp")
            .sort_index()["expected_value"]
            .astype(float)
        )
        expected = expected.reindex(frame.index)
        warmup = int(rows["warmup_bars"].iloc[0])
        actual_values = values[output_column].iloc[warmup:].to_numpy(dtype=float)
        expected_values = expected.iloc[warmup:].to_numpy(dtype=float)
        valid = np.isfinite(actual_values) & np.isfinite(expected_values)
        assert valid.any(), f"No comparable post-warmup values for {output_column!r}"
        max_error = float(np.max(np.abs(actual_values[valid] - expected_values[valid])))
        assert max_error < 1e-6, (
            f"{output_column} differs from TradingView by {max_error:.9g}"
        )
