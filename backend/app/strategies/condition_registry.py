"""Shared strategy and condition capabilities used by the evaluator and AI context."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any


OperatorEvaluator = Callable[[dict[str, Any]], bool]

_operators: dict[str, dict[str, Any]] = {}
_aliases: dict[str, str] = {}
_strategy_fields: dict[str, dict[str, Any]] = {}
_condition_fields: dict[str, dict[str, Any]] = {}
_condition_value_fields: dict[str, dict[str, Any]] = {}
_leg_fields: dict[str, dict[str, Any]] = {}
_case_fields: dict[str, dict[str, Any]] = {}


def register_condition_operator(
    name: str,
    aliases: tuple[str, ...],
    rhs_types: tuple[str, ...],
    evaluator: OperatorEvaluator,
) -> None:
    canonical = name.strip().upper()
    if not canonical:
        raise ValueError("A condition operator must have a name.")
    normalized_aliases = {canonical, *(alias.strip().upper() for alias in aliases)}
    for alias in normalized_aliases:
        existing = _aliases.get(alias)
        if existing and existing != canonical:
            raise ValueError(f"Condition operator alias '{alias}' is already registered.")
    _operators[canonical] = {
        "aliases": sorted(normalized_aliases),
        "rhs": list(rhs_types),
        "evaluator": evaluator,
    }
    for alias in normalized_aliases:
        _aliases[alias] = canonical


def canonical_condition_operator(value: Any) -> str | None:
    return _aliases.get(str(value or "").strip().upper())


def condition_operator_metadata() -> dict[str, dict[str, Any]]:
    return {
        name: {"aliases": item["aliases"], "rhs": item["rhs"]}
        for name, item in sorted(_operators.items())
    }


def evaluate_condition_operator(name: str, values: dict[str, Any]) -> bool | None:
    canonical = canonical_condition_operator(name)
    if canonical is None:
        return None
    return bool(_operators[canonical]["evaluator"](values))


def register_strategy_field(name: str, schema: dict[str, Any]) -> None:
    _strategy_fields[name] = dict(schema)


def register_condition_field(name: str, schema: dict[str, Any] | None = None) -> None:
    _condition_fields[name] = dict(schema or {})


def register_condition_value_field(name: str, schema: dict[str, Any] | None = None) -> None:
    _condition_value_fields[name] = dict(schema or {"type": "string"})


def register_leg_field(name: str, schema: dict[str, Any] | None = None) -> None:
    _leg_fields[name] = dict(schema or {})


def register_case_field(name: str, schema: dict[str, Any] | None = None) -> None:
    _case_fields[name] = dict(schema or {})


def strategy_field_schemas() -> dict[str, dict[str, Any]]:
    return {name: dict(schema) for name, schema in _strategy_fields.items()}


def condition_field_schemas() -> dict[str, dict[str, Any]]:
    return {name: dict(schema) for name, schema in _condition_fields.items()}


def condition_value_field_schemas() -> dict[str, dict[str, Any]]:
    return {name: dict(schema) for name, schema in _condition_value_fields.items()}


def leg_field_schemas() -> dict[str, dict[str, Any]]:
    return {name: dict(schema) for name, schema in _leg_fields.items()}


def case_field_schemas() -> dict[str, dict[str, Any]]:
    return {name: dict(schema) for name, schema in _case_fields.items()}


def _compare(operator: str) -> OperatorEvaluator:
    def evaluate(values: dict[str, Any]) -> bool:
        left, right = values["current_lhs"], values["current_rhs"]
        if not math.isfinite(float(left)) or not math.isfinite(float(right)):
            return False
        if operator == "CROSSES_ABOVE":
            return (
                math.isfinite(float(values["previous_lhs"]))
                and math.isfinite(float(values["previous_rhs"]))
                and values["previous_lhs"] <= values["previous_rhs"]
                and left > right
            )
        if operator == "CROSSES_BELOW":
            return (
                math.isfinite(float(values["previous_lhs"]))
                and math.isfinite(float(values["previous_rhs"]))
                and values["previous_lhs"] >= values["previous_rhs"]
                and left < right
            )
        if operator == ">":
            return left > right
        if operator == "<":
            return left < right
        if operator == ">=":
            return left >= right
        if operator == "<=":
            return left <= right
        if operator == "==":
            return math.isclose(left, right, rel_tol=1e-3)
        if operator == "!=":
            return not math.isclose(left, right, rel_tol=1e-3)
        if operator == "BETWEEN":
            upper = float(values["condition"]["rhs_upper_value"])
            return min(right, upper) <= left <= max(right, upper)
        if operator == "OUTSIDE":
            upper = float(values["condition"]["rhs_upper_value"])
            return left < min(right, upper) or left > max(right, upper)
        history = values.get("lhs_history", [])
        if operator == "RISING":
            return (
                len(history) > 1
                and all(math.isfinite(float(value)) for value in history)
                and all(a < b for a, b in zip(history, history[1:]))
            )
        if operator == "FALLING":
            return (
                len(history) > 1
                and all(math.isfinite(float(value)) for value in history)
                and all(a > b for a, b in zip(history, history[1:]))
            )
        return False
    return evaluate


for _name, _operator_aliases, _rhs in (
    ("CROSSES_ABOVE", ("Crosses Above",), ("indicator",)),
    ("CROSSES_BELOW", ("Crosses Below",), ("indicator",)),
    (">", ("ABOVE", "GREATER_THAN", "IS_GREATER_THAN", "IS ABOVE (>)"), ("value", "indicator")),
    ("<", ("BELOW", "LESS_THAN", "IS_LESS_THAN", "IS BELOW (<)"), ("value", "indicator")),
    (">=", ("GREATER_OR_EQUAL", "GREATER_EQUAL", "IS_GREATER_THAN_OR_EQUAL"), ("value", "indicator")),
    ("<=", ("LESS_OR_EQUAL", "LESS_EQUAL", "IS_LESS_THAN_OR_EQUAL"), ("value", "indicator")),
    ("==", ("=", "EQUALS", "IS_EQUAL_TO"), ("value", "indicator")),
    ("!=", ("<>", "NOT_EQUAL", "IS_NOT_EQUAL_TO"), ("value", "indicator")),
    ("RISING", ("INCREASING",), ("value",)),
    ("FALLING", ("DECREASING",), ("value",)),
    ("BETWEEN", (), ("value",)),
    ("OUTSIDE", ("OUTSIDE_RANGE",), ("value",)),
):
    register_condition_operator(_name, _operator_aliases, _rhs, _compare(_name))

for _name, _schema in {
    "id": {"type": "string"},
    "name": {"type": "string"},
    "description": {"type": "string"},
    "run_name": {"type": "string"},
    "folder": {"type": "string"},
    "instrument": {"type": "string"},
    "strategy_type": {"type": "string", "enum": ["intraday", "positional"]},
    "mode": {"type": "string", "enum": ["backtest", "paper", "live"]},
    "timeframe": {"type": "string", "enum": ["1m", "3m", "5m", "10m", "15m", "30m", "1h", "1d"]},
    "pricing_mode": {
        "type": "string",
        "enum": [
            "historical",
            "historical_with_synthetic_fallback",
            "live_quotes",
        ],
    },
    "fill_timing": {"type": "object"},
    "engine_version": {"type": "string"},
    "schema_version": {"type": "integer", "minimum": 2, "maximum": 2},
    "from_date": {"type": "string", "format": "date"},
    "to_date": {"type": "string", "format": "date"},
    "days": {"type": "integer", "minimum": 1, "maximum": 3650},
    "capital": {"type": "number", "exclusiveMinimum": 0},
    "slippage": {"type": "object"},
    "features": {"type": "object"},
    "trading_window": {"type": "object", "required": ["start_time", "end_time"]},
    "exit_rules": {"type": "object"},
    "position_sizing": {"type": "object"},
    "risk_management": {"type": "object"},
    "transaction_costs": {"type": "object"},
    "margin_model": {"type": "object"},
    "reentry_policy": {"type": "object"},
    "cases": {"type": "array", "minItems": 1},
    "indicator_config": {"type": "array", "items": {"type": "object"}},
    "strategy_metadata": {"type": "object"},
}.items():
    register_strategy_field(_name, _schema)

for _name in (
    "id", "lhs", "indicator", "op", "operator", "rhs_type", "rhs_value", "value",
    "rhs_indicator", "rhs_upper_value", "lhs_offset", "rhs_offset", "lookback", "join",
    "conditions", "children",
):
    register_condition_field(_name)

for _name in (
    "leg_id", "segment", "action", "expiry", "strike_selection", "option_type",
    "strike_selector", "lots", "quantity", "sl_type", "stop_loss_pct",
    "stop_loss_pts", "tp_type", "take_profit_pct", "take_profit_pts",
):
    register_leg_field(_name)

for _name, _schema in {
    "case_id": {"type": "integer"},
    "name": {"type": "string"},
    "entry_when": {"type": "array"},
    "exit_when": {"type": "array"},
    "legs": {"type": "array"},
    "sl_type": {"type": "string", "enum": ["pct", "pts"]},
    "stop_loss_pct": {"type": "number"},
    "stop_loss_pts": {"type": "number"},
    "tp_type": {"type": "string", "enum": ["pct", "pts"]},
    "take_profit_pct": {"type": "number"},
    "take_profit_pts": {"type": "number"},
}.items():
    register_case_field(_name, _schema)

for _name in (
    "Current Candle Open", "Current Candle High", "Current Candle Low",
    "Current Candle Close", "Previous Candle Close", "Previous Candle High",
    "Previous Candle Low", "HL2", "HLC3", "OHLC4", "Time", "Day of Week",
):
    register_condition_value_field(_name)
