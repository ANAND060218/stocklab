from __future__ import annotations

from datetime import datetime
from time import perf_counter

import numpy as np
import pandas as pd
import pytest


def _frame(index: pd.DatetimeIndex, close: list[float]) -> pd.DataFrame:
    series = pd.Series(close, index=index, dtype=float)
    return pd.DataFrame({
        "open": series,
        "high": series + 1,
        "low": series - 1,
        "close": series,
        "volume": pd.Series(10.0, index=index),
    })


def test_D24_legacy_lists_use_standard_precedence_and_warn_with_ids():
    from backend.app.strategies.conditions.tree import legacy_conditions_to_tree

    tree, warnings = legacy_conditions_to_tree([
        {"id": "A", "lhs": "close", "op": ">", "rhs_value": 1, "join": "OR"},
        {"id": "B", "lhs": "close", "op": ">", "rhs_value": 2, "join": "AND"},
        {"id": "C", "lhs": "close", "op": ">", "rhs_value": 3},
    ])

    assert tree == {
        "op": "OR",
        "children": [
            {"id": "A", "lhs": "close", "op": ">", "rhs_value": 1, "join": "OR"},
            {
                "op": "AND",
                "children": [
                    {"id": "B", "lhs": "close", "op": ">", "rhs_value": 2, "join": "AND"},
                    {"id": "C", "lhs": "close", "op": ">", "rhs_value": 3},
                ],
            },
        ],
    }
    assert warnings
    assert all(condition_id in warnings[0] for condition_id in ("A", "B", "C"))


def test_D03_windowed_cross_below_compares_the_current_right_operand():
    from backend.app.strategies.conditions.evaluator import ConditionEvaluator

    index = pd.date_range("2026-01-05 09:15", periods=3, freq="5min", tz="Asia/Kolkata")
    frame = _frame(index, [0.0, 15.0, 15.0])
    frame["signal"] = [0.0, 10.0, 20.0]
    evaluator = ConditionEvaluator({
        "lhs": "close",
        "op": "CROSSES_BELOW",
        "rhs_type": "indicator",
        "rhs_indicator": "signal",
        "lookback": 2,
    })

    result = evaluator.evaluate(frame)

    assert result.mask.tolist() == [False, False, True]
    assert evaluator.evaluate_at(2) is True


def test_crossovers_handle_equal_prior_values_offsets_and_nan_gaps():
    from backend.app.strategies.conditions.evaluator import ConditionEvaluator

    index = pd.date_range("2026-01-05 09:15", periods=5, freq="5min", tz="UTC")
    frame = _frame(index, [1.0, 2.0, np.nan, 3.0, 4.0])
    frame["signal"] = 1.0
    crossing = ConditionEvaluator({
        "lhs": "close",
        "op": "CROSSES_ABOVE",
        "rhs_type": "indicator",
        "rhs_indicator": "signal",
        "lookback": 2,
    })

    assert crossing.evaluate(frame).mask.tolist() == [False, True, False, False, False]

    offset_frame = _frame(index[:3], [0.0, 2.0, 2.0])
    offset_frame["signal"] = 1.0
    offset_crossing = ConditionEvaluator({
        "lhs": "close",
        "op": "CROSSES_ABOVE",
        "rhs_type": "indicator",
        "rhs_indicator": "signal",
        "lhs_offset": 1,
    })
    assert offset_crossing.evaluate(offset_frame).mask.tolist() == [False, False, True]


def test_D04_time_and_day_operands_are_typed_and_use_index_timezone():
    from backend.app.strategies.conditions.evaluator import ConditionEvaluator

    index = pd.DatetimeIndex([
        "2026-01-05 09:15:00+05:30",
        "2026-01-06 09:20:00+05:30",
    ])
    frame = _frame(index, [100.0, 101.0])
    evaluator = ConditionEvaluator([
        {"lhs": "Time", "op": ">=", "rhs_value": "09:20", "join": "AND"},
        {"lhs": "Day of Week", "op": "==", "rhs_value": "Tuesday"},
    ])

    assert evaluator.evaluate(frame).mask.tolist() == [False, True]
    assert datetime.fromisoformat(str(index[0])).utcoffset() is not None


def test_D30_ambiguous_bare_indicator_alias_is_rejected_with_candidates():
    from backend.app.strategies.conditions.operands import (
        AmbiguousAliasError,
        resolve_operand,
    )

    indicators = [
        {"type": "RSI", "period": 7, "enabled": True},
        {"type": "RSI", "period": 14, "enabled": True},
    ]
    with pytest.raises(AmbiguousAliasError) as error:
        resolve_operand(
            "RSI",
            available_columns={"RSI (7)", "RSI (14)"},
            indicator_config=indicators,
        )

    assert "RSI (7)" in str(error.value)
    assert "RSI (14)" in str(error.value)


def test_condition_validation_requires_between_upper_bound():
    from backend.app.strategies.conditions.validation import validate_conditions

    issues = validate_conditions(
        [{"entry_when": [{
            "id": "between-close",
            "lhs": "close",
            "op": "BETWEEN",
            "rhs_value": 10,
        }]}],
        available_columns={"open", "high", "low", "close", "volume"},
    )

    assert any(
        issue["code"] == "MISSING_UPPER_BOUND"
        and "entry_when" in issue["path"]
        and "between-close" in issue["path"]
        for issue in issues
    )


def test_D27_equality_tolerance_and_missing_between_bound():
    from backend.app.strategies.condition_registry import evaluate_condition_operator
    from backend.app.strategies.conditions.evaluator import ConditionEvaluator
    from backend.app.strategies.conditions.validation import validate_conditions

    frame = _frame(
        pd.date_range("2026-01-05 09:15", periods=1, freq="5min", tz="UTC"),
        [5e-7],
    )
    equality = ConditionEvaluator({
        "lhs": "close",
        "op": "==",
        "rhs_value": 0,
    })
    assert equality.evaluate(frame).mask.tolist() == [True]

    missing_bound = {
        "id": "missing-upper",
        "lhs": "close",
        "op": "BETWEEN",
        "rhs_value": 1,
    }
    issues = validate_conditions(
        [{"entry_when": [missing_bound]}],
        available_columns={"open", "high", "low", "close", "volume"},
    )
    assert any(issue["code"] == "MISSING_UPPER_BOUND" for issue in issues)
    assert evaluate_condition_operator(
        "BETWEEN",
        {
            "condition": missing_bound,
            "current_lhs": 2,
            "current_rhs": 1,
        },
    ) is False


def test_D31_condition_cache_is_frame_fingerprint_scoped():
    from backend.app.strategies.conditions.evaluator import ConditionEvaluator

    index = pd.date_range("2026-01-05 09:15", periods=4, freq="5min", tz="Asia/Kolkata")
    first = _frame(index, [1.0, 2.0, 3.0, 4.0])
    second = _frame(index, [1.0, 2.0, 3.0, 0.0])
    condition = {"lhs": "close", "op": ">", "rhs_value": 2}
    evaluator = ConditionEvaluator(condition)

    assert evaluator.evaluate(first).mask.tolist() == [False, False, True, True]
    assert evaluator.evaluate(second).mask.tolist() == [False, False, True, False]


def test_condition_evaluator_scales_to_100k_bars_and_ten_leaves():
    from backend.app.strategies.conditions.evaluator import ConditionEvaluator

    count = 100_000
    index = pd.date_range("2026-01-05 09:15", periods=count, freq="min", tz="UTC")
    values = np.arange(count, dtype=float)
    frame = pd.DataFrame({
        "open": values,
        "high": values + 1,
        "low": values - 1,
        "close": values,
        "volume": values + 10,
    }, index=index)
    condition = {
        "op": "AND",
        "children": [
            {"lhs": "close", "op": ">", "rhs_value": threshold}
            for threshold in range(10)
        ],
    }
    evaluator = ConditionEvaluator(condition)

    start = perf_counter()
    result = evaluator.evaluate(frame)
    elapsed = perf_counter() - start

    assert result.mask.shape == (count,)
    assert result.mask[-1]
    assert elapsed < 2.0


def test_missing_volume_uses_tri_state_truth_tables():
    from backend.app.strategies.conditions.evaluator import ConditionEvaluator

    index = pd.date_range("2026-01-05 09:15", periods=2, freq="5min", tz="UTC")
    frame = _frame(index, [1.0, 1.0])
    condition = {"lhs": "volume", "op": ">", "rhs_value": 0}

    result = ConditionEvaluator(condition).evaluate(frame, volume_available=False)

    assert result.values.tolist() == [-1, -1]
    assert result.unknown_mask.tolist() == [True, True]


def test_condition_and_or_resolve_unknowns_when_an_operand_is_decisive():
    from backend.app.strategies.conditions.evaluator import ConditionEvaluator

    index = pd.date_range("2026-01-05 09:15", periods=1, freq="5min", tz="UTC")
    frame = _frame(index, [1.0])
    unknown = {"lhs": "volume", "op": ">", "rhs_value": 0}
    false = {"lhs": "close", "op": ">", "rhs_value": 10}
    true = {"lhs": "close", "op": ">", "rhs_value": 0}

    and_result = ConditionEvaluator({
        "op": "AND",
        "children": [unknown, false],
    }).evaluate(frame, volume_available=False)
    or_result = ConditionEvaluator({
        "op": "OR",
        "children": [unknown, true],
    }).evaluate(frame, volume_available=False)
    or_ignored = ConditionEvaluator({
        "op": "OR",
        "children": [unknown, false],
    }).evaluate(frame, volume_available=False)
    and_ignored = ConditionEvaluator({
        "op": "AND",
        "children": [unknown, true],
    }).evaluate(frame, volume_available=False)

    assert and_result.values.tolist() == [0]
    assert or_result.values.tolist() == [1]
    assert or_ignored.values.tolist() == [0]
    assert and_ignored.values.tolist() == [1]


def test_volume_detection_uses_exact_operands_and_configured_indicator_aliases():
    from backend.app.strategies.conditions import condition_uses_volume_data

    assert condition_uses_volume_data({"lhs": "Current Candle Volume"})
    assert condition_uses_volume_data(
        {"rhs_indicator": "MFI (14)"},
        [{"type": "MFI", "period": 14}],
    )
    assert not condition_uses_volume_data({"lhs": "NOT_A_VOLUME_INDICATOR"})
