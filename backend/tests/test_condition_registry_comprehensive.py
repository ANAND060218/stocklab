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
        ("==", {"current_lhs": 2, "current_rhs": 2.0000005}, True),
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
        "IS_TRUE", "IS_FALSE",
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


def test_D27_equal_uses_absolute_tolerance_around_zero():
    assert evaluate_condition_operator("==", {
        "current_lhs": 0.0,
        "current_rhs": 5e-7,
    }) is True
    assert evaluate_condition_operator("!=", {
        "current_lhs": 0.0,
        "current_rhs": 2e-6,
    }) is True


def test_between_without_upper_bound_is_not_a_runtime_exception():
    assert evaluate_condition_operator("BETWEEN", {
        "current_lhs": 5,
        "current_rhs": 1,
        "condition": {},
    }) is False


def test_crosses_accept_numeric_rhs_and_boolean_indicators_have_explicit_ops():
    assert evaluate_condition_operator("CROSSES_ABOVE", {
        "previous_lhs": 29,
        "previous_rhs": 30,
        "current_lhs": 31,
        "current_rhs": 30,
    }) is True
    assert evaluate_condition_operator("IS_TRUE", {"current_lhs": 1}) is True
    assert evaluate_condition_operator("IS_FALSE", {"current_lhs": 0}) is True
    assert set(condition_operator_metadata()) >= {"IS_TRUE", "IS_FALSE"}


def test_rising_and_falling_are_strict_by_default_with_explicit_nonstrict_mode():
    assert evaluate_condition_operator("RISING", {
        "lhs_history": [1, 1, 2],
        "condition": {"strict": False},
    }) is True
    assert evaluate_condition_operator("RISING", {
        "lhs_history": [1, 1, 2],
        "condition": {"strict": True},
    }) is False
