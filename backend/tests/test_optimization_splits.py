import pandas as pd
import pytest

from backend.app.optimization.splits import (
    build_session_split_plan,
    normalize_split_config,
    segment_evidence,
    select_session_frame,
)


def _session_candles(session_count: int) -> pd.DataFrame:
    timestamps = [
        pd.Timestamp(f"2026-01-{day:02d} 09:15", tz="Asia/Kolkata")
        for day in range(1, session_count + 1)
    ]
    return pd.DataFrame(
        {
            "open": range(session_count),
            "high": range(session_count),
            "low": range(session_count),
            "close": range(session_count),
            "volume": range(session_count),
        },
        index=pd.DatetimeIndex(timestamps, name="timestamp"),
    )


def test_chronological_split_assigns_observed_sessions_without_overlap():
    frame = _session_candles(10)
    plan = build_session_split_plan(
        frame,
        {
            "train_fraction": 0.5,
            "validation_fraction": 0.3,
            "test_fraction": 0.2,
        },
    )

    segments = plan["segments"]
    assert [segment["session_count"] for segment in segments] == [5, 3, 2]
    assert segments[0]["to_date"] < segments[1]["from_date"]
    assert segments[1]["to_date"] < segments[2]["from_date"]
    assert [
        len(select_session_frame(frame, segment["sessions"]))
        for segment in segments
    ] == [5, 3, 2]


def test_walk_forward_split_records_rolling_train_and_forward_test_windows():
    frame = _session_candles(12)
    plan = build_session_split_plan(
        frame,
        {
            "mode": "walk_forward",
            "walk_forward_train_sessions": 4,
            "walk_forward_validation_sessions": 2,
            "walk_forward_test_sessions": 2,
            "walk_forward_step_sessions": 2,
        },
    )

    assert len(plan["segments"]) == 9
    first_train, first_validation, first_test = plan["segments"][:3]
    second_train, second_validation, second_test = plan["segments"][3:6]
    assert first_train["session_count"] == 4
    assert first_validation["from_date"] > first_train["to_date"]
    assert first_test["from_date"] > first_validation["to_date"]
    assert second_train["from_date"] > first_train["from_date"]
    assert second_test["from_date"] > first_test["from_date"]


def test_split_evidence_marks_low_sessions_or_trades_insufficient():
    config = normalize_split_config({})
    evidence = segment_evidence(
        session_count=4,
        trade_count=8,
        config=config,
        executed=True,
    )

    assert evidence["status"] == "INSUFFICIENT_EVIDENCE"
    assert evidence["sufficient"] is False
    assert len(evidence["reasons"]) == 2


def test_invalid_split_fractions_and_unknown_fields_are_rejected():
    with pytest.raises(ValueError, match="sum to exactly 1"):
        normalize_split_config({
            "train_fraction": 0.6,
            "validation_fraction": 0.3,
            "test_fraction": 0.3,
        })
    with pytest.raises(ValueError, match="Unsupported split_config"):
        normalize_split_config({"ignored": True})
