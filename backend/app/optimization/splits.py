"""Chronological trading-session splits for durable optimizer jobs."""

from __future__ import annotations

import math
from typing import Any

import pandas as pd


_DEFAULTS: dict[str, Any] = {
    "mode": "chronological",
    "train_fraction": 0.6,
    "validation_fraction": 0.2,
    "test_fraction": 0.2,
    "walk_forward_train_sessions": 20,
    "walk_forward_validation_sessions": 5,
    "walk_forward_test_sessions": 5,
    "walk_forward_step_sessions": 5,
    "min_sessions_per_segment": 5,
    "min_trades_per_segment": 10,
    "finalist_count": 5,
}


def normalize_split_config(config: dict[str, Any] | None) -> dict[str, Any]:
    if config is None:
        config = {}
    if not isinstance(config, dict):
        raise ValueError("split_config must be an object.")
    unknown = set(config) - set(_DEFAULTS)
    if unknown:
        raise ValueError(
            "Unsupported split_config field(s): " + ", ".join(sorted(unknown))
        )
    normalized = {**_DEFAULTS, **config}
    if normalized["mode"] not in {"chronological", "walk_forward"}:
        raise ValueError("split_config.mode must be chronological or walk_forward.")
    for key in (
        "min_sessions_per_segment",
        "min_trades_per_segment",
        "finalist_count",
    ):
        value = normalized[key]
        minimum = 1 if key == "finalist_count" else 0
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            raise ValueError(
                f"split_config.{key} must be an integer greater than or equal to {minimum}."
            )

    if normalized["mode"] == "chronological":
        fractions = []
        for key in ("train_fraction", "validation_fraction", "test_fraction"):
            value = normalized[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"split_config.{key} must be a number.")
            if value <= 0 or value >= 1:
                raise ValueError(f"split_config.{key} must be greater than 0 and less than 1.")
            fractions.append(float(value))
        if not math.isclose(sum(fractions), 1.0, rel_tol=0.0, abs_tol=1e-9):
            raise ValueError(
                "Chronological split fractions must sum to exactly 1."
            )
    else:
        for key in (
            "walk_forward_train_sessions",
            "walk_forward_validation_sessions",
            "walk_forward_test_sessions",
            "walk_forward_step_sessions",
        ):
            value = normalized[key]
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"split_config.{key} must be a positive integer.")
    return normalized


def _session_date(value: Any) -> str:
    timestamp = pd.Timestamp(value)
    if pd.isna(timestamp):
        raise ValueError("Archive candles contain an invalid timestamp.")
    return timestamp.date().isoformat()


def observed_sessions(frame: pd.DataFrame) -> list[str]:
    if not isinstance(frame.index, pd.DatetimeIndex):
        raise ValueError("Trading-session splits require a DatetimeIndex.")
    return sorted({_session_date(value) for value in frame.index})


def _segment(name: str, sessions: list[str]) -> dict[str, Any]:
    return {
        "name": name,
        "sessions": sessions,
        "from_date": sessions[0] if sessions else None,
        "to_date": sessions[-1] if sessions else None,
        "session_count": len(sessions),
    }


def build_session_split_plan(
    frame: pd.DataFrame,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    normalized = normalize_split_config(config)
    sessions = observed_sessions(frame)
    if normalized["mode"] == "chronological":
        count = len(sessions)
        if count == 0:
            raise ValueError("The base archive contains no observed trading sessions.")
        if count == 1:
            train_count, validation_count = 1, 0
        else:
            train_count = max(1, math.floor(count * normalized["train_fraction"]))
            validation_count = max(
                1,
                math.floor(count * normalized["validation_fraction"]),
            )
            if train_count + validation_count >= count and count >= 3:
                train_count = count - 2
                validation_count = 1
            elif train_count + validation_count > count:
                train_count = count - 1
                validation_count = 1
        train_end = train_count
        validation_end = min(count, train_end + validation_count)
        segments = [
            _segment("train", sessions[:train_end]),
            _segment("validation", sessions[train_end:validation_end]),
            _segment("test", sessions[validation_end:]),
        ]
    else:
        count = len(sessions)
        if count == 0:
            raise ValueError("The base archive contains no observed trading sessions.")
        train_count = min(
            normalized["walk_forward_train_sessions"],
            max(1, count - 2),
        )
        validation_count = min(
            normalized["walk_forward_validation_sessions"],
            max(0, count - train_count - 1),
        )
        test_count = min(
            normalized["walk_forward_test_sessions"],
            max(0, count - train_count - validation_count),
        )
        if count == 1:
            train_count, validation_count, test_count = 1, 0, 0
        elif count == 2:
            train_count, validation_count, test_count = 1, 0, 1
        elif test_count == 0:
            test_count = 1
            validation_count = max(0, count - train_count - test_count)

        window_size = train_count + validation_count + test_count
        step = normalized["walk_forward_step_sessions"]
        segments = []
        starts = (
            range(0, count - window_size + 1, step)
            if count >= window_size
            else (0,)
        )
        for window, start in enumerate(starts, start=1):
            window_sessions = sessions[start : start + window_size]
            train_end = min(len(window_sessions), train_count)
            validation_end = min(
                len(window_sessions),
                train_end + validation_count,
            )
            segments.extend(
                [
                    _segment(
                        f"walk_forward_{window:03d}_train",
                        window_sessions[:train_end],
                    ),
                    _segment(
                        f"walk_forward_{window:03d}_validation",
                        window_sessions[train_end:validation_end],
                    ),
                    _segment(
                        f"walk_forward_{window:03d}_test",
                        window_sessions[validation_end:],
                    ),
                ]
            )

    return {
        "mode": normalized["mode"],
        "config": normalized,
        "observed_sessions": sessions,
        "segments": segments,
    }


def select_session_frame(
    frame: pd.DataFrame,
    sessions: list[str],
) -> pd.DataFrame:
    if not sessions:
        return frame.iloc[0:0].copy()
    session_set = set(sessions)
    mask = [_session_date(value) in session_set for value in frame.index]
    return frame.loc[mask].copy()


def segment_evidence(
    session_count: int,
    trade_count: int,
    config: dict[str, Any],
    *,
    executed: bool,
    not_run_reason: str | None = None,
) -> dict[str, Any]:
    sufficient = (
        executed
        and session_count >= config["min_sessions_per_segment"]
        and trade_count >= config["min_trades_per_segment"]
    )
    reasons = []
    if not executed:
        reasons.append(not_run_reason or "The segment was not executed.")
    if session_count < config["min_sessions_per_segment"]:
        reasons.append(
            f"{session_count} sessions is below the "
            f"{config['min_sessions_per_segment']}-session minimum."
        )
    if trade_count < config["min_trades_per_segment"]:
        reasons.append(
            f"{trade_count} trades is below the "
            f"{config['min_trades_per_segment']}-trade minimum."
        )
    return {
        "session_count": session_count,
        "trade_count": trade_count,
        "sufficient": sufficient,
        "status": "SUFFICIENT_EVIDENCE" if sufficient else "INSUFFICIENT_EVIDENCE",
        "reasons": reasons,
    }
