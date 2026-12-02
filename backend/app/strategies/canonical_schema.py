"""Canonical, versioned strategy contract shared by builder, AI, and runtimes."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from backend.app.indicators import (
    DEFAULT_INDICATORS,
    indicator_aliases,
    indicator_output_labels,
    indicator_registry,
    normalize_indicator_settings,
)
from backend.app.strategies.condition_registry import (
    canonical_condition_operator,
    condition_operator_metadata,
    condition_value_field_schemas,
)

CANONICAL_SCHEMA_VERSION = 2
SUPPORTED_TIMEFRAMES = ("1m", "3m", "5m", "10m", "15m", "30m", "1h", "1d")
OPTION_STRIKES = {
    "ATM", "OTM 1", "OTM 2", "OTM 3", "OTM 4", "OTM 5",
    "ITM 1", "ITM 2", "ITM 3", "ITM 4", "ITM 5",
}


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class ConditionNode(ContractModel):
    id: str | None = None
    lhs: str | None = None
    indicator: str | None = None
    op: str | None = None
    operator: str | None = None
    rhs_type: Literal["value", "indicator"] = "value"
    rhs_value: Any = None
    value: Any = None
    rhs_indicator: str | None = None
    rhs_upper_value: Any = None
    lhs_offset: int = Field(default=0, ge=0)
    rhs_offset: int = Field(default=0, ge=0)
    lookback: int = Field(default=0, ge=0)
    join: Literal["AND", "OR"] = "AND"
    conditions: list["ConditionNode"] | None = None
    children: list["ConditionNode"] | None = None

    @model_validator(mode="after")
    def require_expression_or_group(self) -> "ConditionNode":
        if self.conditions is None and self.children is None and not (self.lhs or self.indicator):
            raise ValueError("A condition requires lhs or a nested conditions/children group.")
        if self.conditions is not None and not self.conditions:
            raise ValueError("conditions must not be empty.")
        if self.children is not None and not self.children:
            raise ValueError("children must not be empty.")
        return self


class IndicatorDefinition(ContractModel):
    id: str | None = None
    type: str | None = None
    name: str | None = None
    enabled: bool = True
    parameters: dict[str, Any] = Field(default_factory=dict)
    timeframe: str | None = None
    output: str | None = None
    color: str | None = None


class StrikeSelectorDefinition(ContractModel):
    kind: Literal[
        "DISTANCE_POINTS",
        "PERCENT_UNDERLYING",
        "PREMIUM_NEAREST",
        "PREMIUM_RANGE",
        "DELTA_TARGET",
    ]
    distance_points: float | None = Field(default=None, gt=0)
    moneyness: Literal["OTM", "ITM"] | None = None
    percent: float | None = Field(default=None, gt=0, le=100)
    target_premium: float | None = Field(default=None, gt=0)
    minimum_premium: float | None = Field(default=None, gt=0)
    maximum_premium: float | None = Field(default=None, gt=0)
    target_delta: float | None = Field(default=None, ge=-1, le=1)

    @model_validator(mode="after")
    def validate_selector_fields(self) -> "StrikeSelectorDefinition":
        required_fields = {
            "DISTANCE_POINTS": {"distance_points", "moneyness"},
            "PERCENT_UNDERLYING": {"percent", "moneyness"},
            "PREMIUM_NEAREST": {"target_premium"},
            "PREMIUM_RANGE": {"minimum_premium", "maximum_premium"},
            "DELTA_TARGET": {"target_delta"},
        }[self.kind]
        supplied_fields = {
            field
            for field in (
                "distance_points",
                "moneyness",
                "percent",
                "target_premium",
                "minimum_premium",
                "maximum_premium",
                "target_delta",
            )
            if getattr(self, field) is not None
        }
        if supplied_fields != required_fields:
            raise ValueError(
                f"{self.kind} requires exactly: {', '.join(sorted(required_fields))}."
            )
        if (
            self.minimum_premium is not None
            and self.maximum_premium is not None
            and self.minimum_premium > self.maximum_premium
        ):
            raise ValueError("minimum_premium must not exceed maximum_premium.")
        return self


class LegDefinition(ContractModel):
    leg_id: int | str | None = None
    segment: Literal["Option", "Futures", "Equity", "Index"] = "Option"
    action: Literal["Buy", "Sell"]
    expiry: str | None = None
    strike_selection: str | None = None
    strike_selector: StrikeSelectorDefinition | None = None
    option_type: Literal["CE", "PE"] | None = None
    lots: int = Field(default=1, gt=0)
    quantity: int | None = Field(default=None, gt=0)
    stop_loss_pct: float | None = Field(default=None, ge=0)
    take_profit_pct: float | None = Field(default=None, ge=0)
    sl_type: Literal["pct", "pts"] | None = "pct"
    stop_loss_pts: float | None = Field(default=None, ge=0)
    tp_type: Literal["pct", "pts"] | None = "pct"
    take_profit_pts: float | None = Field(default=None, ge=0)


class CaseDefinition(ContractModel):
    case_id: int | str | None = None
    name: str | None = None
    priority: int = 0
    entry_when: list[ConditionNode] = Field(default_factory=list)
    exit_when: list[ConditionNode] = Field(default_factory=list)
    legs: list[LegDefinition]
    stop_loss_pct: float | None = Field(default=None, ge=0)
    take_profit_pct: float | None = Field(default=None, ge=0)
    sl_type: Literal["pct", "pts"] | None = "pct"
    stop_loss_pts: float | None = Field(default=None, ge=0)
    tp_type: Literal["pct", "pts"] | None = "pct"
    take_profit_pts: float | None = Field(default=None, ge=0)


class FixedTrailingStopDefinition(ContractModel):
    activation_points: float = Field(gt=0)
    step_points: float = Field(gt=0)
    break_even_offset_points: float = Field(default=0, ge=0)


class ExitRulesDefinition(ContractModel):
    stop_loss_points: float | None = Field(default=None, gt=0)
    take_profit_points: float | None = Field(default=None, gt=0)
    reward_to_risk: float | None = Field(default=None, gt=0)
    max_holding_candles: int | None = Field(default=None, gt=0)
    square_off_time: str | None = Field(
        default=None,
        pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$",
    )
    fixed_trailing_stop: FixedTrailingStopDefinition | None = None

    @model_validator(mode="after")
    def validate_point_exit_relationship(self) -> "ExitRulesDefinition":
        if self.reward_to_risk is not None and (
            self.stop_loss_points is None or self.take_profit_points is not None
        ):
            raise ValueError(
                "reward_to_risk requires stop_loss_points and excludes take_profit_points."
            )
        return self


class StrategyDefinition(ContractModel):
    schema_version: int = Field(default=CANONICAL_SCHEMA_VERSION, ge=1, le=CANONICAL_SCHEMA_VERSION)
    id: str | None = None
    name: str | None = None
    description: str | None = None
    run_name: str | None = None
    folder: str | None = None
    instrument: str
    segment: str | None = None
    strategy_type: Literal["intraday", "positional"] = "intraday"
    timeframe: str
    pricing_mode: Literal["historical"] = "historical"
    from_date: date | None = None
    to_date: date | None = None
    days: int | None = Field(default=None, ge=1, le=3650)
    capital: float | None = Field(default=None, gt=0)
    slippage: float = Field(default=0, ge=0)
    features: dict[str, Any] = Field(default_factory=dict)
    trading_window: dict[str, Any] = Field(default_factory=dict)
    risk_management: dict[str, Any] = Field(default_factory=dict)
    exit_rules: ExitRulesDefinition = Field(default_factory=ExitRulesDefinition)
    transaction_costs: dict[str, Any] = Field(default_factory=dict)
    margin_model: dict[str, Any] = Field(default_factory=dict)
    reentry_policy: dict[str, Any] = Field(default_factory=dict)
    execution_assumptions: dict[str, Any] = Field(default_factory=dict)
    data_requirements: dict[str, Any] = Field(default_factory=dict)
    position_sizing: dict[str, Any] = Field(default_factory=dict)
    indicator_config: list[dict[str, Any] | IndicatorDefinition] | None = None
    cases: list[CaseDefinition] = Field(min_length=1)
    strategy_metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_timeframe(self) -> "StrategyDefinition":
        if self.timeframe not in SUPPORTED_TIMEFRAMES:
            raise ValueError(f"Unsupported timeframe '{self.timeframe}'.")
        if self.from_date and self.to_date and self.from_date > self.to_date:
            raise ValueError("from_date must not be after to_date.")
        return self


ConditionNode.model_rebuild()


def strategy_json_schema() -> dict[str, Any]:
    """Return the canonical JSON Schema consumed by builder and AI clients."""
    schema = StrategyDefinition.model_json_schema()
    schema["$id"] = f"stocklab.strategy.v{CANONICAL_SCHEMA_VERSION}"
    schema["title"] = "StockLab Canonical Strategy Definition"
    return schema


def migrate_strategy_config(config: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Add only documented compatibility defaults; never discard unknown fields."""
    migrated = dict(config)
    warnings: list[str] = []
    if "schema_version" not in migrated:
        migrated["schema_version"] = CANONICAL_SCHEMA_VERSION
        warnings.append(
            "Legacy strategy had no schema_version; interpreted with backward-compatible defaults."
        )
    if "operator" in migrated and "op" not in migrated:
        migrated["op"] = migrated["operator"]
        warnings.append("Legacy operator alias was normalized to op.")
    if not migrated.get("reentry_policy"):
        features = migrated.get("features") or {}
        legacy_re_execute = bool(features.get("re_execute", False))
        migrated["reentry_policy"] = {
            "enabled": bool(features.get("re_entry", False) or legacy_re_execute),
            "max_reentries": features.get(
                "max_re_entries",
                1 if legacy_re_execute else 0,
            ),
            "cooldown_candles": features.get("re_execute_cooldown_candles", 0),
        }
        if legacy_re_execute:
            warnings.append(
                "Legacy re_execute is treated as re-entry after exit, subject to the "
                "daily transaction cap, configured re-entry limit, and no same-candle re-entry."
            )
        else:
            warnings.append("Legacy re-entry settings were normalized into reentry_policy.")
    return migrated, warnings


def _indicator_names(settings: list[dict[str, Any]]) -> set[str]:
    names: set[str] = set()
    for item in settings:
        if item.get("enabled", True):
            names.update(indicator_output_labels(item))
            names.update(indicator_aliases(item))
    return names


def _condition_errors(
    condition: ConditionNode,
    names: set[str],
    path: str,
    errors: list[dict[str, Any]],
) -> None:
    nested = condition.conditions if condition.conditions is not None else condition.children
    if nested is not None:
        for index, child in enumerate(nested):
            _condition_errors(child, names, f"{path}.conditions[{index}]", errors)
        return
    lhs = condition.lhs or condition.indicator
    if lhs and "TIME" not in lhs.upper() and "DAY" not in lhs.upper():
        if lhs not in names and lhs not in condition_value_field_schemas():
            errors.append(_issue(f"{path}.lhs", "UNKNOWN_REFERENCE", f"'{lhs}' is not a configured indicator or candle field."))
    operator = canonical_condition_operator(condition.op or condition.operator)
    if operator is None:
        errors.append(_issue(f"{path}.op", "UNSUPPORTED_OPERATOR", "Condition operator is not registered."))
        return
    if condition.rhs_type == "indicator" and condition.rhs_indicator not in names:
        errors.append(_issue(f"{path}.rhs_indicator", "UNKNOWN_REFERENCE", "rhs_indicator must reference a configured indicator output."))
    if operator in {"BETWEEN", "OUTSIDE"} and (condition.rhs_value is None or condition.rhs_upper_value is None):
        errors.append(_issue(path, "MISSING_BOUND", f"{operator} requires rhs_value and rhs_upper_value."))


def _issue(path: str, code: str, description: str, severity: str = "error", blocks: bool = True) -> dict[str, Any]:
    return {
        "field_path": path,
        "error_code": code,
        "description": description,
        "severity": severity,
        "suggested_correction": "Update the strategy field to a supported value.",
        "blocks_execution": blocks,
    }


def validate_canonical_strategy(config: Any) -> dict[str, Any]:
    """Run schema, semantic, capability, instrument, and data readiness checks."""
    issues: list[dict[str, Any]] = []
    if not isinstance(config, dict):
        return {"valid": False, "execution_ready": False, "issues": [_issue("$", "INVALID_TYPE", "Strategy must be a JSON object.")]}
    migrated, warnings = migrate_strategy_config(config)
    try:
        definition = StrategyDefinition.model_validate(migrated)
    except ValidationError as exc:
        for error in exc.errors():
            path = ".".join(str(item) for item in error["loc"]) or "$"
            issues.append(_issue(path, "SCHEMA_INVALID", error["msg"]))
        def find_operators(value: Any, path: str = "strategy") -> None:
            if isinstance(value, dict):
                for key, item in value.items():
                    if key in {"op", "operator"} and canonical_condition_operator(item) is None:
                        issues.append(_issue(f"{path}.{key}", "UNSUPPORTED_OPERATOR", f"Unsupported operator '{item}'."))
                    find_operators(item, f"{path}.{key}")
            elif isinstance(value, list):
                for index, item in enumerate(value):
                    find_operators(item, f"{path}[{index}]")
        find_operators(migrated)
        return {
            "valid": False,
            "execution_ready": False,
            "issues": issues,
            "warnings": warnings,
            "normalized_config": None,
        }

    try:
        raw_indicators = (
            [item.model_dump() if isinstance(item, IndicatorDefinition) else item for item in definition.indicator_config]
            if definition.indicator_config is not None
            else None
        )
        default_indicators = normalize_indicator_settings(DEFAULT_INDICATORS)
        configured_indicators = normalize_indicator_settings(raw_indicators)
        indicators = default_indicators + [
            item for item in configured_indicators
            if item not in default_indicators
        ]
        names = _indicator_names(indicators)
    except (ValueError, KeyError) as exc:
        indicators = []
        names = set()
        issues.append(_issue("indicator_config", "INVALID_INDICATOR_CONFIG", str(exc)))

    for case_index, case in enumerate(definition.cases):
        if not case.legs:
            issues.append(_issue(f"cases[{case_index}].legs", "MISSING_LEGS", "Each case requires at least one leg."))
        for condition_index, condition in enumerate(case.entry_when + case.exit_when):
            _condition_errors(condition, names, f"cases[{case_index}].conditions[{condition_index}]", issues)
        for leg_index, leg in enumerate(case.legs):
            if definition.schema_version < 2 and leg.strike_selector is not None:
                issues.append(
                    _issue(
                        f"cases[{case_index}].legs[{leg_index}].strike_selector",
                        "SCHEMA_VERSION_REQUIRED",
                        "Structured strike selectors require canonical schema version 2.",
                    )
                )
            if leg.segment == "Option":
                if leg.option_type not in {"CE", "PE"}:
                    issues.append(_issue(f"cases[{case_index}].legs[{leg_index}].option_type", "INVALID_OPTION_TYPE", "Options require CE or PE."))
                if leg.strike_selector and leg.strike_selector.kind == "DELTA_TARGET":
                    issues.append(
                        _issue(
                            f"cases[{case_index}].legs[{leg_index}].strike_selector",
                            "HISTORICAL_GREEKS_UNAVAILABLE",
                            "Delta-target selection requires real historical option Greeks; "
                            "the configured availability evidence does not provide them.",
                        )
                    )
                if (
                    leg.strike_selector is None
                    and leg.strike_selection not in OPTION_STRIKES
                ):
                    issues.append(_issue(f"cases[{case_index}].legs[{leg_index}].strike_selection", "INVALID_STRIKE_SELECTION", "Strike selection is not supported."))
                if leg.expiry is not None:
                    expiry_token = leg.expiry.strip().upper().replace(" ", "_")
                    supported_expiries = {
                        "NEAREST_EXPIRY",
                        "NEAREST",
                        "CURRENT_WEEK",
                        "NEXT_WEEK",
                        "MONTHLY",
                        "CURRENT_MONTH",
                        "NEXT_MONTH",
                        "NEXT_MONTHLY",
                    }
                    exact_expiry_valid = False
                    if expiry_token.startswith("EXACT_EXPIRY:"):
                        exact_expiry_date = expiry_token.split(":", 1)[1]
                        try:
                            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", exact_expiry_date):
                                raise ValueError("date must use YYYY-MM-DD format")
                            date.fromisoformat(exact_expiry_date)
                            exact_expiry_valid = True
                        except ValueError:
                            pass
                    if expiry_token not in supported_expiries and not exact_expiry_valid:
                        issues.append(
                            _issue(
                                f"cases[{case_index}].legs[{leg_index}].expiry",
                                "INVALID_EXPIRY_SELECTION",
                                "Choose NEAREST_EXPIRY, CURRENT_WEEK, NEXT_WEEK, MONTHLY, "
                                "NEXT_MONTH, or EXACT_EXPIRY:YYYY-MM-DD.",
                            )
                        )
            if leg.lots < 1:
                issues.append(_issue(f"cases[{case_index}].legs[{leg_index}].lots", "INVALID_LOTS", "Lots must be positive."))
        direction = str(
            definition.position_sizing.get("direction", "BOTH")
        ).upper()
        if direction in {"LONG_ONLY", "SHORT_ONLY"}:
            actions = {leg.action.upper() for leg in case.legs}
            if len(actions) != 1:
                issues.append(
                    _issue(
                        f"cases[{case_index}].legs",
                        "DIRECTION_REQUIRES_SINGLE_SIDE",
                        "LONG_ONLY or SHORT_ONLY is executable only when all legs in "
                        "the case use the same action.",
                    )
                )

    allowed_weekdays = definition.trading_window.get("days_of_week")
    if allowed_weekdays is not None and (
        not isinstance(allowed_weekdays, list)
        or any(type(day) is not int or not 0 <= day <= 6 for day in allowed_weekdays)
        or len(set(allowed_weekdays)) != len(allowed_weekdays)
    ):
        issues.append(
            _issue(
                "trading_window.days_of_week",
                "INVALID_WEEKDAYS",
                "days_of_week must be a duplicate-free list of weekday numbers from 0 (Monday) to 6 (Sunday).",
            )
        )
    direction = str(definition.position_sizing.get("direction", "BOTH")).upper()
    if direction not in {"LONG_ONLY", "SHORT_ONLY", "BOTH"}:
        issues.append(
            _issue(
                "position_sizing.direction",
                "INVALID_DIRECTION",
                "Direction must be LONG_ONLY, SHORT_ONLY, or BOTH.",
            )
        )
    if definition.schema_version < 2 and any(
        isinstance(indicator, dict) and indicator.get("timeframe")
        for indicator in (raw_indicators or [])
    ):
        issues.append(
            _issue(
                "indicator_config",
                "SCHEMA_VERSION_REQUIRED",
                "Indicator-specific timeframes require canonical schema version 2.",
            )
        )

    normalized = definition.model_dump(mode="json")
    normalized["indicator_config"] = indicators
    return {
        "valid": not issues,
        "execution_ready": not any(item["blocks_execution"] for item in issues),
        "issues": issues,
        "warnings": warnings,
        "normalized_config": normalized if not issues else None,
        "schema_version": CANONICAL_SCHEMA_VERSION,
    }


def build_execution_plan(config: Any) -> dict[str, Any]:
    validation = validate_canonical_strategy(config)
    if not validation["valid"]:
        return {"execution_ready": False, "validation": validation, "plan": None}
    normalized = validation["normalized_config"]
    cases = sorted(normalized["cases"], key=lambda item: (item.get("priority", 0), str(item.get("case_id", ""))))
    indicators = normalized.get("indicator_config", [])
    outputs = sorted({
        output
        for item in indicators
        if item.get("enabled", True)
        for output in indicator_output_labels(item)
    })
    legs = [leg for case in cases for leg in case["legs"]]
    plan = {
        "schema_version": CANONICAL_SCHEMA_VERSION,
        "strategy_fingerprint": hashlib.sha256(
            json.dumps(normalized, sort_keys=True, separators=(",", ":"), default=str).encode()
        ).hexdigest(),
        "required_instruments": [normalized["instrument"]],
        "required_timeframes": [normalized["timeframe"]],
        "required_indicators": outputs,
        "required_historical_data": normalized.get("data_requirements", {}).get("historical", True),
        "required_live_subscriptions": [] if normalized["pricing_mode"] == "historical" else [normalized["instrument"]],
        "cases": [{"case_id": item.get("case_id"), "priority": item.get("priority", 0)} for item in cases],
        "entry_exit_evaluation": ["entry_when", "exit_when"],
        "risk_checks": sorted(normalized.get("risk_management", {}).keys()),
        "pricing_requirements": sorted({leg["segment"] for leg in legs}) or [normalized.get("segment") or "underlying"],
    }
    return {"execution_ready": True, "validation": validation, "plan": plan}


def capability_registry() -> dict[str, Any]:
    indicators = indicator_registry()
    indicator_capabilities = {}
    for name, metadata in indicators.items():
        quality = metadata.get("data_quality")
        status = "requires_market_data" if quality in {"TRADE_DATA_REQUIRED", "LIVE_ORDER_BOOK_ONLY"} else "supported"
        indicator_capabilities[name] = {**metadata, "status": status}
    return {
        "schema_version": CANONICAL_SCHEMA_VERSION,
        "status_values": ["supported", "partially_supported", "approximate", "unsupported", "requires_configuration", "requires_market_data"],
        "indicators": indicator_capabilities,
        "operators": condition_operator_metadata(),
        "timeframes": list(SUPPORTED_TIMEFRAMES),
        "execution": {
            "historical_pricing": "supported",
            "live_order_placement": "unsupported",
            "historical_option_data": "requires_market_data",
            "historical_margin": "approximate",
            "partial_lot_resizing": "partially_supported",
        },
    }
