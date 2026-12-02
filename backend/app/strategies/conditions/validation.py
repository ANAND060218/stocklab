"""Save-time validation for typed strategy conditions."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from typing import Any

from backend.app.strategies.condition_registry import (
    canonical_condition_operator,
    condition_operator_metadata,
)

from .operands import (
    AmbiguousAliasError,
    OperandKind,
    ResolvedOperand,
    UnknownOperandError,
    resolve_operand,
)
from .tree import ConditionTreeError, legacy_conditions_to_tree

ConditionValidator = Callable[[Any, Iterable[str]], list[dict[str, Any]]]
_condition_validator: ConditionValidator | None = None


def register_condition_validator(validator: ConditionValidator) -> None:
    """Register condition validation for a schema loader that owns strategy parsing."""
    global _condition_validator
    _condition_validator = validator


def registered_condition_validator() -> ConditionValidator | None:
    """Return the validator hook, if a schema loader has registered one."""
    return _condition_validator


def _issue(
    path: str,
    code: str,
    message: str,
    *,
    severity: str = "error",
) -> dict[str, Any]:
    return {
        "path": path,
        "code": code,
        "message": message,
        "severity": severity,
    }


def _is_finite_number(value: Any) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _condition_groups(case: dict[str, Any], index: int):
    for group_name in ("entry_when", "exit_when"):
        if case.get(group_name) is not None:
            yield f"cases[{index}].{group_name}", case[group_name]
    for group_name in ("conditions", "children"):
        if case.get(group_name) is not None:
            yield f"cases[{index}].{group_name}", case[group_name]


def _validate_tree(
    node: Any,
    *,
    path: str,
    available_columns: set[str],
    indicator_config: list[dict[str, Any]] | None,
    issues: list[dict[str, Any]],
) -> None:
    if isinstance(node, list):
        for index, child in enumerate(node):
            _validate_tree(
                child,
                path=f"{path}[{index}]",
                available_columns=available_columns,
                indicator_config=indicator_config,
                issues=issues,
            )
        return
    if not isinstance(node, dict):
        issues.append(_issue(path, "INVALID_CONDITION", "Condition must be an object."))
        return

    logical_operator = str(node.get("op", "")).strip().upper()
    if logical_operator in {"AND", "OR", "NOT"}:
        children = node.get("children")
        if not isinstance(children, list):
            issues.append(_issue(path, "INVALID_TREE", f"{logical_operator} requires children."))
            return
        if logical_operator == "NOT" and len(children) != 1:
            issues.append(_issue(path, "INVALID_TREE", "NOT requires exactly one child."))
        for index, child in enumerate(children):
            _validate_tree(
                child,
                path=f"{path}.children[{index}]",
                available_columns=available_columns,
                indicator_config=indicator_config,
                issues=issues,
            )
        return

    nested = node.get("children", node.get("conditions"))
    if nested is not None:
        _validate_tree(
            nested,
            path=f"{path}.children",
            available_columns=available_columns,
            indicator_config=indicator_config,
            issues=issues,
        )
        return

    if node.get("id") is not None:
        path = f"{path}[id={node['id']}]"
    operator = canonical_condition_operator(node.get("op", node.get("operator")))
    if operator is None:
        issues.append(_issue(path, "UNKNOWN_OPERATOR", "Condition operator is not registered."))
        return
    operator_metadata = condition_operator_metadata()[operator]
    rhs_type = str(node.get("rhs_type", "value")).strip().casefold()
    rhs_types = operator_metadata["rhs"]
    if (
        (rhs_types and rhs_type not in rhs_types)
        or (not rhs_types and rhs_type != "value")
    ):
        issues.append(_issue(
            f"{path}.rhs_type",
            "INVALID_RHS_TYPE",
            f"{operator} requires rhs_type in {operator_metadata['rhs']}.",
        ))

    if operator in {"BETWEEN", "OUTSIDE"}:
        upper = node.get("rhs_upper_value")
        if upper is None:
            issues.append(_issue(
                f"{path}.rhs_upper_value",
                "MISSING_UPPER_BOUND",
                f"{operator} requires rhs_upper_value.",
            ))
        elif not _is_finite_number(upper):
            issues.append(_issue(
                f"{path}.rhs_upper_value",
                "INVALID_UPPER_BOUND",
                "rhs_upper_value must be finite and numeric.",
            ))
    if operator in {"RISING", "FALLING"}:
        lookback = node.get("lookback")
        if type(lookback) is not int or lookback < 1:
            issues.append(_issue(
                f"{path}.lookback",
                "INVALID_LOOKBACK",
                f"{operator} requires lookback >= 1.",
            ))
    for tolerance_name, default in (("rel_tol", 1e-9), ("abs_tol", 1e-6)):
        if tolerance_name in node:
            tolerance = node[tolerance_name]
            if not _is_finite_number(tolerance) or float(tolerance) < 0:
                issues.append(_issue(
                    f"{path}.{tolerance_name}",
                    "INVALID_TOLERANCE",
                    f"{tolerance_name} must be finite and non-negative (default {default:g}).",
                ))
    if "strict" in node and not isinstance(node["strict"], bool):
        issues.append(_issue(
            f"{path}.strict",
            "INVALID_STRICT_FLAG",
            "strict must be a boolean.",
        ))
    for offset_name in ("lhs_offset", "rhs_offset"):
        if offset_name in node and (
            type(node[offset_name]) is not int or node[offset_name] < 0
        ):
            issues.append(_issue(
                f"{path}.{offset_name}",
                "INVALID_OFFSET",
                f"{offset_name} must be a non-negative integer.",
            ))

    lhs_value = node.get("lhs", node.get("indicator"))
    try:
        lhs = resolve_operand(
            lhs_value,
            available_columns=available_columns,
            indicator_config=indicator_config,
        )
    except AmbiguousAliasError as exc:
        issues.append(_issue(f"{path}.lhs", "AMBIGUOUS_ALIAS", str(exc)))
        return
    except UnknownOperandError as exc:
        issues.append(_issue(f"{path}.lhs", "UNKNOWN_OPERAND", str(exc)))
        return
    if lhs.is_lookahead:
        issues.append(_issue(
            f"{path}.lhs",
            "LOOKAHEAD_INDICATOR",
            "Ichimoku Chikou is plotted backward and cannot be used in conditions.",
        ))

    rhs: ResolvedOperand | None = None
    if rhs_type == "indicator":
        rhs_value = node.get("rhs_indicator")
        if not rhs_value:
            issues.append(_issue(
                f"{path}.rhs_indicator",
                "MISSING_INDICATOR",
                "rhs_indicator is required when rhs_type is indicator.",
            ))
        else:
            try:
                rhs = resolve_operand(
                    rhs_value,
                    available_columns=available_columns,
                    indicator_config=indicator_config,
                    operand_type="indicator",
                )
            except AmbiguousAliasError as exc:
                issues.append(_issue(f"{path}.rhs_indicator", "AMBIGUOUS_ALIAS", str(exc)))
            except UnknownOperandError as exc:
                issues.append(_issue(f"{path}.rhs_indicator", "UNKNOWN_OPERAND", str(exc)))
            if rhs is not None and rhs.is_lookahead:
                issues.append(_issue(
                    f"{path}.rhs_indicator",
                    "LOOKAHEAD_INDICATOR",
                    "Ichimoku Chikou is plotted backward and cannot be used in conditions.",
                ))
    elif rhs_type == "value" and operator not in {"RISING", "FALLING"}:
        rhs_value = node.get("rhs_value", node.get("value"))
        if rhs_value is None:
            issues.append(_issue(f"{path}.rhs_value", "MISSING_VALUE", "rhs_value is required."))
        else:
            try:
                rhs = resolve_operand(
                    rhs_value,
                    available_columns=available_columns,
                    indicator_config=indicator_config,
                    operand_type=(
                        "time_of_day" if lhs.kind is OperandKind.TIME_OF_DAY
                        else "day_of_week" if lhs.kind is OperandKind.DAY_OF_WEEK
                        else "number"
                    ),
                )
            except UnknownOperandError as exc:
                issues.append(_issue(f"{path}.rhs_value", "INVALID_VALUE", str(exc)))

    vwap_operand = lhs if lhs.indicator_type == "VWAP" else rhs if rhs and rhs.indicator_type == "VWAP" else None
    other_operand = rhs if vwap_operand is lhs else lhs
    if vwap_operand is not None and other_operand is not None:
        is_close = (
            other_operand.kind is OperandKind.CANDLE_FIELD
            and other_operand.column == "close"
        )
        if not is_close and other_operand.indicator_type != "VWAP":
            issues.append(_issue(
                path,
                "VWAP_PRICE_BASIS_MISMATCH",
                "Futures-based VWAP is compared with a spot-based operand.",
                severity="warning",
            ))


def validate_conditions(
    cases: Any,
    available_columns: Iterable[str],
    *,
    indicator_config: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Validate all condition trees and return path-addressed issues."""
    columns = {str(column) for column in available_columns}
    if isinstance(cases, dict) and "cases" in cases:
        cases = cases["cases"]
    if isinstance(cases, dict):
        cases = [cases]
    if not isinstance(cases, list):
        return [_issue("cases", "INVALID_CASES", "Cases must be a list.")]

    issues: list[dict[str, Any]] = []
    for index, case in enumerate(cases):
        if not isinstance(case, dict):
            issues.append(_issue(f"cases[{index}]", "INVALID_CASE", "Case must be an object."))
            continue
        groups = list(_condition_groups(case, index))
        if not groups and ("lhs" in case or "indicator" in case):
            groups = [(f"cases[{index}]", case)]
        for path, group in groups:
            try:
                tree, _ = legacy_conditions_to_tree(group)
            except ConditionTreeError as exc:
                issues.append(_issue(path, "INVALID_TREE", str(exc)))
                continue
            _validate_tree(
                tree,
                path=path,
                available_columns=columns,
                indicator_config=indicator_config,
                issues=issues,
            )
    return issues
