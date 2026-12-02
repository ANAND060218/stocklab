import math

import pytest

from backend.app.strategies.condition_registry import (
    condition_operator_metadata,
    evaluate_condition_operator,
)


@pytest.mark.parametrize(
    ("operator", "values", "expected"),
    [
        (">", {"current_lhs": 2, "current_rhs": 1}, True),
        ("<", {"current_lhs": 1, "current_rhs": 2}, True),
        (">=", {"current_lhs": 2, "current_rhs": 2}, True),
        ("<=", {"current_lhs": 2, "current_rhs": 2}, True),
        ("==", {"current_lhs": 2, "current_rhs": 2.0001}, True),
        ("!=", {"current_lhs": 2, "current_rhs": 3}, True),
        (
            "CROSSES_ABOVE",
            {"previous_lhs": 1, "previous_rhs": 2, "current_lhs": 3, "current_rhs": 2},
            True,
        ),
        (
            "CROSSES_BELOW",
            {"previous_lhs": 3, "previous_rhs": 2, "current_lhs": 1, "current_rhs": 2},
            True,
        ),
        (
            "BETWEEN",
            {
                "current_lhs": 5,
                "current_rhs": 1,
                "condition": {"rhs_upper_value": 10},
            },
            True,
        ),
        (
            "OUTSIDE",
            {
                "current_lhs": 15,
                "current_rhs": 1,
                "condition": {"rhs_upper_value": 10},
            },
            True,
        ),
        ("RISING", {"current_lhs": 3, "current_rhs": 0, "lhs_history": [1, 2, 3]}, True),
        ("FALLING", {"current_lhs": 1, "current_rhs": 0, "lhs_history": [3, 2, 1]}, True),
    ],
)
def test_each_supported_operator_evaluates_expected_result(operator, values, expected):
    assert evaluate_condition_operator(operator, values) is expected


def test_operator_metadata_exposes_all_supported_operators():
    assert set(condition_operator_metadata()) == {
        ">", "<", ">=", "<=", "==", "!=", "CROSSES_ABOVE",
        "CROSSES_BELOW", "BETWEEN", "OUTSIDE", "RISING", "FALLING",
    }


@pytest.mark.parametrize("operator", [">", "<", "==", "!=", "RISING", "FALLING"])
def test_nan_never_becomes_a_true_condition(operator):
    values = {
        "current_lhs": math.nan,
        "current_rhs": 1,
        "lhs_history": [1, math.nan, 3],
    }
    assert evaluate_condition_operator(operator, values) is False


def test_unknown_operator_returns_unavailable_not_true():
    assert evaluate_condition_operator("NOT_A_REAL_OPERATOR", {
        "current_lhs": 1,
        "current_rhs": 0,
    }) is None
