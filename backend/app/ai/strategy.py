"""Runtime-derived Algoverse strategy schema and validation."""

from __future__ import annotations

from typing import Any

from backend.app.indicators import (
    indicator_registry,
)
from backend.app.strategies.condition_registry import (
    canonical_condition_operator,
    case_field_schemas,
    condition_field_schemas,
    condition_operator_metadata,
    condition_value_field_schemas,
    leg_field_schemas,
    strategy_field_schemas,
)
from backend.app.strategies.canonical_schema import (
    capability_registry,
    strategy_json_schema as canonical_json_schema,
    validate_canonical_strategy,
)


def _condition_valid(condition: Any, indicator_names: set[str], path: str, errors: list[str]) -> None:
    if not isinstance(condition, dict):
        errors.append(f"{path} must be an object.")
        return
    unknown = set(condition) - set(condition_field_schemas())
    if unknown:
        errors.append(f"{path} has unsupported fields: {', '.join(sorted(unknown))}.")
    nested = condition.get("conditions", condition.get("children"))
    if nested is not None:
        if not isinstance(nested, list) or not nested:
            errors.append(f"{path}.conditions must be a non-empty list.")
        else:
            for index, item in enumerate(nested):
                _condition_valid(item, indicator_names, f"{path}.conditions[{index}]", errors)
        return
    lhs = condition.get("lhs") or condition.get("indicator")
    if not isinstance(lhs, str) or not lhs.strip():
        errors.append(f"{path}.lhs is required.")
    elif (
        "TIME" not in lhs.upper()
        and "DAY" not in lhs.upper()
        and lhs not in indicator_names
        and lhs not in condition_value_field_schemas()
    ):
        errors.append(f"{path}.lhs '{lhs}' is not a configured indicator or supported candle field.")
    operator = str(condition.get("op") or condition.get("operator") or "")
    canonical = canonical_condition_operator(operator)
    if canonical is None:
        errors.append(f"{path}.op '{operator.upper()}' is not supported.")
        return
    supported_operators = condition_operator_metadata()
    rhs_type = condition.get("rhs_type", "value")
    if rhs_type not in supported_operators[canonical]["rhs"]:
        errors.append(f"{path}.rhs_type '{rhs_type}' is unsupported for {canonical}.")
    if rhs_type == "indicator" and condition.get("rhs_indicator") not in indicator_names:
        errors.append(f"{path}.rhs_indicator must reference an output of a configured indicator.")
    if canonical in {"BETWEEN", "OUTSIDE"}:
        try:
            float(condition["rhs_value"])
            float(condition["rhs_upper_value"])
        except (KeyError, TypeError, ValueError):
            errors.append(f"{path} requires numeric rhs_value and rhs_upper_value.")
    elif canonical not in {"RISING", "FALLING"} and rhs_type != "indicator":
        value = condition.get("rhs_value", condition.get("value"))
        if "TIME" not in str(lhs).upper() and "DAY" not in str(lhs).upper():
            try:
                float(value)
            except (TypeError, ValueError):
                errors.append(f"{path}.rhs_value must be numeric.")
    if condition.get("join", "AND") not in {"AND", "OR"}:
        errors.append(f"{path}.join must be AND or OR.")
    for key in ("lhs_offset", "rhs_offset", "lookback"):
        if key in condition and (not isinstance(condition[key], int) or condition[key] < 0):
            errors.append(f"{path}.{key} must be a non-negative integer.")


def strategy_json_schema() -> dict[str, Any]:
    """Return a versioned JSON schema describing fields consumed by Algoverse."""
    supported_operators = condition_operator_metadata()
    condition_properties = condition_field_schemas()
    condition_properties.update({
        "lhs": {
            "type": "string",
            "minLength": 1,
            "description": "A registered indicator output or alias, configured indicator output, or supported candle/time field.",
        },
        "op": {"type": "string", "enum": sorted(supported_operators)},
        "rhs_type": {"type": "string", "enum": ["value", "indicator"]},
        "rhs_indicator": {"type": "string"},
        "rhs_upper_value": {"type": "number"},
        "join": {"type": "string", "enum": ["AND", "OR"]},
        "lhs_offset": {"type": "integer", "minimum": 0},
        "rhs_offset": {"type": "integer", "minimum": 0},
        "lookback": {"type": "integer", "minimum": 0},
        "conditions": {"type": "array", "items": {"$ref": "#/$defs/condition"}},
        "children": {"type": "array", "items": {"$ref": "#/$defs/condition"}},
    })
    properties = strategy_field_schemas()
    case_properties = case_field_schemas()
    case_properties.update({
        "entry_when": {"type": "array", "items": {"$ref": "#/$defs/condition"}},
        "exit_when": {"type": "array", "items": {"$ref": "#/$defs/condition"}},
        "legs": {"type": "array", "items": {
            "type": "object",
            "properties": leg_field_schemas(),
            "additionalProperties": False,
        }},
    })
    properties["cases"] = {
        **properties["cases"],
        "items": {
            "type": "object",
            "required": ["entry_when", "exit_when", "legs"],
            "properties": case_properties,
            "additionalProperties": False,
        },
    }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "Algoverse Strategy Configuration",
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": ["instrument", "timeframe", "cases"],
        "$defs": {
            "condition": {
                "type": "object",
                "properties": condition_properties,
                "required": ["lhs", "op"],
                "additionalProperties": False,
            },
        },
    }


def validate_strategy_config(config: Any) -> dict[str, Any]:
    result = validate_canonical_strategy(config)
    errors = [
        f"{issue['field_path']}: {issue['description']} ({issue['error_code']})"
        for issue in result.get("issues", [])
    ]
    return {
        "valid": result["valid"],
        "errors": errors,
        "issues": result.get("issues", []),
        "warnings": result.get("warnings", []),
        "normalized_config": result.get("normalized_config"),
        "schema_version": result.get("schema_version", 1),
    }


def strategy_capabilities() -> dict[str, Any]:
    return {
        "schema_version": "1",
        "schema": strategy_json_schema(),
        "canonical_schema": canonical_json_schema(),
        "capability_registry": capability_registry(),
        "operators": condition_operator_metadata(),
        "condition_fields": sorted(condition_value_field_schemas()),
        "leg_fields": sorted(leg_field_schemas()),
        "indicators": indicator_registry(),
    }
