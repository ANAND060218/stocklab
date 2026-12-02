import numpy as np
import pandas as pd
import pytest

from backend.app.indicators import (
    calculate_indicator_series,
    indicator_data_status,
    indicator_registry,
)


def _ohlcv_frame():
    index = pd.date_range("2026-01-01", periods=64, freq="5min", tz="Asia/Kolkata")
    close = np.linspace(100, 120, len(index))
    return pd.DataFrame(
        {
            "open": close - 0.25,
            "high": close + 1,
            "low": close - 1,
            "close": close,
            "volume": np.arange(1, len(index) + 1, dtype=float),
        },
        index=index,
    )


def test_every_registered_indicator_has_complete_metadata():
    registry = indicator_registry()
    assert registry
    for name, metadata in registry.items():
        assert metadata["outputs"], name
        assert metadata["status"] in {
            "available", "approximate", "unsupported", "live_only", "rule_based",
        }, name
        for parameter, bounds in metadata.get("parameters", {}).items():
            assert len(bounds) == 2, f"{name}.{parameter}"
            assert bounds[0] <= bounds[1], f"{name}.{parameter}"


def test_live_only_and_unsupported_indicators_are_explicitly_classified():
    registry = indicator_registry()
    assert registry["CVD"]["status"] == "unsupported"
    assert registry["CVD"]["data_quality"] == "TRADE_DATA_REQUIRED"
    assert registry["BID_ASK_IMBALANCE"]["status"] == "live_only"
    assert registry["BID_ASK_IMBALANCE"]["data_quality"] == "LIVE_ORDER_BOOK_ONLY"


def test_indicator_data_status_reports_missing_volume_without_fabrication():
    status = indicator_data_status(
        [{"type": "VWAP"}],
        volume_warning="No underlying or futures volume is available.",
    )
    vwap = next(item for item in status if item["type"] == "VWAP")
    assert vwap["status"] == "unavailable"
    assert "futures OHLCV is unavailable" in vwap["message"]


def test_indicator_data_status_identifies_partial_futures_coverage():
    status = indicator_data_status(
        [{"type": "VWAP"}],
        volume_source="Upstox nearest monthly index futures OHLCV (partial)",
        volume_warning="Older contracts had no returned candles.",
    )
    vwap = next(item for item in status if item["type"] == "VWAP")
    assert vwap["status"] == "partial"
    assert "omitted where futures volume is missing" in vwap["message"]


def test_indicator_data_status_does_not_claim_unrequested_futures_volume():
    status = indicator_data_status(
        [{"type": "VWAP"}],
        volume_source="Not requested by strategy conditions",
    )
    vwap = next(item for item in status if item["type"] == "VWAP")
    assert vwap["status"] == "not_requested"
    assert vwap["source"] == "Not fetched"


@pytest.mark.parametrize("indicator_name", sorted(indicator_registry()))
def test_registered_indicator_default_configuration_has_explicit_runtime_behavior(
    indicator_name,
):
    metadata = indicator_registry()[indicator_name]
    settings = [{"type": indicator_name, **metadata["defaults"]}]
    status = indicator_data_status(settings)[0]["status"]

    if metadata["status"] in {"unsupported", "live_only"}:
        assert status in {"unsupported", "unavailable"}
        return

    values = calculate_indicator_series(_ohlcv_frame(), settings, include_defaults=False)
    assert values
    assert all(len(series) == len(_ohlcv_frame()) for series in values.values())
