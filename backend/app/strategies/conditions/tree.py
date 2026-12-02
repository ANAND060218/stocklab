"""Canonical condition tree conversion and legacy precedence reporting."""

from __future__ import annotations

from typing import Any


class ConditionTreeError(ValueError):
    """Raised when a condition tree is malformed or too deeply nested."""


LOGICAL_OPERATORS = {"AND", "OR", "NOT"}
MAX_CONDITION_DEPTH = 8


def _leaf_id(node: dict[str, Any], index: int) -> str:
    return str(node.get("id") or f"condition[{index}]")


def _combine(operator: str, left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    children: list[dict[str, Any]] = []
    if left.get("op") == operator and isinstance(left.get("children"), list):
        children.extend(left["children"])
    else:
        children.append(left)
    if right.get("op") == operator and isinstance(right.get("children"), list):
        children.extend(right["children"])
    else:
        children.append(right)
    return {"op": operator, "children": children}


def _normalise_node(node: Any, *, depth: int) -> tuple[dict[str, Any], list[str]]:
    if depth > MAX_CONDITION_DEPTH:
        raise ConditionTreeError(
            f"Condition nesting exceeds the maximum depth of {MAX_CONDITION_DEPTH}."
        )
    if isinstance(node, list):
        return legacy_conditions_to_tree(node, _depth=depth)
    if not isinstance(node, dict):
        raise ConditionTreeError("A condition node must be an object.")

    operator = str(node.get("op", "")).strip().upper()
    children = node.get("children")
    if operator in LOGICAL_OPERATORS:
        if not isinstance(children, list):
            raise ConditionTreeError(f"{operator} requires a children list.")
        if operator == "NOT" and len(children) != 1:
            raise ConditionTreeError("NOT requires exactly one child.")
        normalized_children = []
        warnings: list[str] = []
        for child in children:
            normalized, child_warnings = _normalise_node(child, depth=depth + 1)
            normalized_children.append(normalized)
            warnings.extend(child_warnings)
        return {"op": operator, "children": normalized_children}, warnings

    nested = node.get("conditions")
    if children is not None or nested is not None:
        nested_value = children if children is not None else nested
        normalized, warnings = _normalise_node(nested_value, depth=depth + 1)
        return normalized, warnings

    return dict(node), []


def legacy_conditions_to_tree(
    conditions: list[dict[str, Any]] | dict[str, Any],
    *,
    _depth: int = 0,
) -> tuple[dict[str, Any], list[str]]:
    """Convert legacy join lists using AND-before-OR precedence."""
    if isinstance(conditions, dict):
        return _normalise_node(conditions, depth=_depth)
    if not isinstance(conditions, list):
        raise ConditionTreeError("Conditions must be a node object or a list.")
    if not conditions:
        return {"op": "AND", "children": []}, []

    leaves: list[dict[str, Any]] = []
    warnings: list[str] = []
    for item in conditions:
        normalized, child_warnings = _normalise_node(item, depth=_depth + 1)
        leaves.append(normalized)
        warnings.extend(child_warnings)
    if len(leaves) == 1:
        return leaves[0], warnings

    connectors: list[str] = []
    for item in conditions[:-1]:
        connector = str(item.get("join", "AND")).strip().upper()
        if connector not in {"AND", "OR"}:
            raise ConditionTreeError(f"Unknown legacy condition join {connector!r}.")
        connectors.append(connector)

    groups: list[list[dict[str, Any]]] = []
    current = [leaves[0]]
    for connector, leaf in zip(connectors, leaves[1:]):
        if connector == "AND":
            current.append(leaf)
        else:
            groups.append(current)
            current = [leaf]
    groups.append(current)

    precedence_children = [
        group[0] if len(group) == 1 else {"op": "AND", "children": group}
        for group in groups
    ]
    precedence_tree = (
        precedence_children[0]
        if len(precedence_children) == 1
        else {"op": "OR", "children": precedence_children}
    )

    left_to_right = leaves[0]
    for connector, leaf in zip(connectors, leaves[1:]):
        left_to_right = _combine(connector, left_to_right, leaf)
    if left_to_right != precedence_tree:
        identifiers = ", ".join(
            _leaf_id(item, index)
            for index, item in enumerate(conditions)
        )
        warnings.append(
            "Legacy flat-list left-to-right semantics differ from AND-before-OR "
            f"precedence for condition ids: {identifiers}."
        )
    return precedence_tree, warnings
