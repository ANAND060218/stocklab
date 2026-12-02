"""Canonical, versioned strategy contract shared by builder, AI, and runtimes."""

from __future__ import annotations

import hashlib
import json
import re
from copy import deepcopy
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from backend.app.execution.slippage import SlippageModel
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
    model_config = ConfigDict(
        extra="forbid",
        populate_by_name=True,
        allow_inf_nan=False,
    )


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
    strict: bool | None = None
    rel_tol: float = Field(default=1e-9, ge=0)
    abs_tol: float = Field(default=1e-6, ge=0)
    join: Literal["AND", "OR"] = "AND"
    conditions: list[ConditionNode] | None = None
    children: list[ConditionNode] | None = None

    @model_validator(mode="after")
    def require_expression_or_group(self) -> ConditionNode:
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
    def validate_selector_fields(self) -> StrikeSelectorDefinition:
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
    stop_loss_pct: float | None = Field(default=None, gt=0)
    take_profit_pct: float | None = Field(default=None, gt=0)
    sl_type: Literal["pct", "pts"] | None = "pct"
    stop_loss_pts: float | None = Field(default=None, gt=0)
    tp_type: Literal["pct", "pts"] | None = "pct"
    take_profit_pts: float | None = Field(default=None, gt=0)


class CaseDefinition(ContractModel):
    case_id: int | str | None = None
    name: str | None = None
    priority: int = 0
    entry_when: list[ConditionNode] = Field(default_factory=list)
    exit_when: list[ConditionNode] = Field(default_factory=list)
    legs: list[LegDefinition]
    stop_loss_pct: float | None = Field(default=None, gt=0)
    take_profit_pct: float | None = Field(default=None, gt=0)
    sl_type: Literal["pct", "pts"] | None = "pct"
    stop_loss_pts: float | None = Field(default=None, gt=0)
    tp_type: Literal["pct", "pts"] | None = "pct"
    take_profit_pts: float | None = Field(default=None, gt=0)


class FixedTrailingStopDefinition(ContractModel):
    activation_points: float = Field(gt=0)
    step_points: float = Field(gt=0)
    break_even_offset_points: float = Field(default=0, ge=0)


class ExitRulesDefinition(ContractModel):
    underlying_sl_pts: float | None = Field(default=None, gt=0)
    underlying_tp_pts: float | None = Field(default=None, gt=0)
    premium_sl_pts: float | None = Field(default=None, gt=0)
    premium_tp_pts: float | None = Field(default=None, gt=0)
    reward_to_risk: float | None = Field(default=None, gt=0)
    max_holding_candles: int | None = Field(default=None, gt=0)
    square_off_time: str | None = Field(
        default=None,
        pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$",
    )
    fixed_trailing_stop: FixedTrailingStopDefinition | None = None

    @model_validator(mode="after")
    def validate_point_exit_relationship(self) -> ExitRulesDefinition:
        has_stop = self.underlying_sl_pts is not None or self.premium_sl_pts is not None
        has_target = self.underlying_tp_pts is not None or self.premium_tp_pts is not None
        if self.reward_to_risk is not None and (not has_stop or has_target):
            raise ValueError(
                "reward_to_risk requires stop_loss_points (underlying_sl_pts or premium_sl_pts) and excludes take-profit points."
            )
        return self


class FeaturesDefinition(ContractModel):
    cooldown_candles: int = Field(default=0, ge=0)
    breathing_space_candles: int = Field(default=0, ge=0)
    move_sl_to_cost: bool = False
    move_to_cost_trigger_pct: float = Field(default=15.0, gt=0)
    trailing_stop_loss: bool = False
    trail_when_pct: float = Field(default=10.0, gt=0)
    trail_by_pct: float = Field(default=5.0, gt=0)


class RiskManagementDefinition(ContractModel):
    max_transactions_per_day: int | None = Field(default=None, ge=0)
    daily_max_profit: float | None = Field(default=None, ge=0)
    daily_max_loss: float | None = Field(default=None, ge=0)
    transaction_sl_pct: float | None = Field(default=None, gt=0)
    transaction_tp_pct: float | None = Field(default=None, gt=0)


class PositionSizingDefinition(ContractModel):
    mode: Literal["fixed_lots", "pct_capital", "risk_based"] = "fixed_lots"
    lots: int | None = Field(default=None, gt=0)
    pct: float | None = Field(default=None, gt=0, le=100)
    risk_per_trade_pct: float | None = Field(default=None, gt=0, le=100)
    direction: Literal["BOTH", "LONG_ONLY", "SHORT_ONLY"] = "BOTH"


class ReentryPolicyDefinition(ContractModel):
    enabled: bool = False
    max_reentries: int = Field(default=0, ge=0)
    cooldown_candles: int = Field(default=0, ge=0)
    trigger: Literal["on_sl", "on_target", "on_any", "none"] = "none"


class TradingWindowDefinition(ContractModel):
    start_time: str = "09:15"
    end_time: str = "15:15"
    days_of_week: list[int] | None = None

    @model_validator(mode="after")
    def validate_times(self) -> TradingWindowDefinition:
        time_pattern = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
        if not time_pattern.fullmatch(self.start_time):
            raise ValueError("start_time must use HH:MM 24-hour time.")
        if not time_pattern.fullmatch(self.end_time):
            raise ValueError("end_time must use HH:MM 24-hour time.")
        return self


class FillTimingDefinition(ContractModel):
    mode: Literal["next_open", "same_close"] = "next_open"
    latency_seconds: float = Field(default=0, ge=0)


class TransactionCostsDefinition(ContractModel):
    exchange: Literal["NSE", "BSE"] | None = None
    profile_name: str | None = None
    source: str | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    brokerage_rate: float | None = Field(default=None, ge=0)
    exchange_transaction_rate: float | None = Field(default=None, ge=0)
    gst_rate: float | None = Field(default=None, ge=0)
    stt_rate: float | None = Field(default=None, ge=0)
    sebi_rate: float | None = Field(default=None, ge=0)
    stamp_duty_rate: float | None = Field(default=None, ge=0)
    ipft_rate: float | None = Field(default=None, ge=0)
    other_rate: float | None = Field(default=None, ge=0)


class MarginModelDefinition(ContractModel):
    profile_name: str | None = None
    source: str | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    margin_per_lot: float | None = Field(default=None, gt=0)
    margin_percent: float | None = Field(default=None, gt=0, le=100)


class DataRequirementsDefinition(ContractModel):
    historical: bool = True
    live: bool = False
    volume: bool = False
    options: bool = False
    required_timeframes: list[str] = Field(default_factory=list)


class ExecutionAssumptionsDefinition(ContractModel):
    fill_mode: Literal["market", "limit"] = "market"
    allow_partial_fills: bool = False
    fill_on_next_bar: bool = True
    include_exit_bar: bool = True


class StrategyMetadataDefinition(ContractModel):
    version: int | None = Field(default=None, ge=1)
    category: str | None = None
    market_outlook: str | None = None
    volatility_outlook: str | None = None
    risk_profile: str | None = None
    maximum_theoretical_risk: str | None = None
    purpose: str | None = None
    ideal_market_conditions: str | None = None
    when_to_use: str | None = None
    when_to_avoid: str | None = None
    entry_profile: str | None = None
    leg_count: int | None = Field(default=None, ge=0)
    strike_relationship: str | None = None
    expiry_relationship: str | None = None
    risk_acknowledgement_required: bool | None = None
    risk_acknowledged: bool | None = None
    risk_warning: str | None = None
    alternate_configuration: str | None = None


class StrategyDefinition(ContractModel):
    schema_version: Literal[2] = 2
    id: str | None = None
    name: str | None = None
    description: str | None = None
    run_name: str | None = None
    folder: str | None = None
    instrument: str
    segment: str | None = None
    strategy_type: Literal["intraday", "positional"] = "intraday"
    mode: Literal["backtest", "paper", "live"] = "backtest"
    timeframe: str
    pricing_mode: Literal[
        "historical",
        "historical_with_synthetic_fallback",
        "live_quotes",
    ] = "historical"
    engine_version: str | None = None
    from_date: date | None = None
    to_date: date | None = None
    days: int | None = Field(default=None, ge=1, le=3650)
    capital: float | None = Field(default=None, gt=0)
    slippage: SlippageModel = Field(
        default_factory=lambda: SlippageModel(value=0.05)
    )
    fill_timing: FillTimingDefinition = Field(default_factory=FillTimingDefinition)
    features: FeaturesDefinition = Field(default_factory=FeaturesDefinition)
    trading_window: TradingWindowDefinition = Field(default_factory=TradingWindowDefinition)
    risk_management: RiskManagementDefinition = Field(default_factory=RiskManagementDefinition)
    exit_rules: ExitRulesDefinition = Field(default_factory=ExitRulesDefinition)
    transaction_costs: TransactionCostsDefinition = Field(default_factory=TransactionCostsDefinition)
    margin_model: MarginModelDefinition = Field(default_factory=MarginModelDefinition)
    reentry_policy: ReentryPolicyDefinition = Field(default_factory=ReentryPolicyDefinition)
    execution_assumptions: ExecutionAssumptionsDefinition = Field(default_factory=ExecutionAssumptionsDefinition)
    data_requirements: DataRequirementsDefinition = Field(default_factory=DataRequirementsDefinition)
    position_sizing: PositionSizingDefinition = Field(default_factory=PositionSizingDefinition)
    indicator_config: list[dict[str, Any] | IndicatorDefinition] | None = None
    cases: list[CaseDefinition] = Field(min_length=1)
    strategy_metadata: StrategyMetadataDefinition = Field(
        default_factory=StrategyMetadataDefinition
    )

    @model_validator(mode="after")
    def validate_timeframe(self) -> StrategyDefinition:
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
    """Migrate stored v1 strategy contracts without mutating or dropping unknown data."""
    migrated = deepcopy(config)
    warnings: list[str] = []
    version = migrated.get("schema_version", 1)
    if type(version) is not int or version not in {1, CANONICAL_SCHEMA_VERSION}:
        raise ValueError(f"Unsupported strategy schema_version: {version!r}.")
    if version == 1:
        migrated["schema_version"] = CANONICAL_SCHEMA_VERSION
        warnings.append(
            "Legacy schema_version 1 was migrated to canonical schema_version 2."
        )
    if "operator" in migrated and "op" not in migrated:
        migrated["op"] = migrated["operator"]
        warnings.append("Legacy operator alias was normalized to op.")
    features = migrated.get("features")
    if not isinstance(features, dict):
        features = {} if "features" not in migrated else None
    legacy_reentry_keys = {
        "re_entry",
        "re_execute",
        "max_re_entries",
        "re_entry_trigger",
        "breathing_space_candles",
        "re_execute_cooldown_candles",
    }
    if isinstance(features, dict):
        legacy_reentry_config = any(key in features for key in legacy_reentry_keys)
        if legacy_reentry_config:
            legacy_re_execute = bool(features.get("re_execute", False))
            enabled = bool(features.get("re_entry", False) or legacy_re_execute)
            trigger = str(features.get("re_entry_trigger") or "").strip().lower()
            trigger_aliases = {
                "sl": "on_sl",
                "stop_loss": "on_sl",
                "target": "on_target",
                "take_profit": "on_target",
                "any": "on_any",
            }
            trigger = trigger_aliases.get(trigger, trigger)
            if not trigger and enabled:
                trigger = "on_any"
            if trigger not in {"on_sl", "on_target", "on_any", "none"}:
                warnings.append(
                    f"Unknown legacy re-entry trigger {trigger!r}; re-entry trigger disabled."
                )
                trigger = "none"
            existing_policy = migrated.get("reentry_policy")
            if not isinstance(existing_policy, dict):
                existing_policy = {}
            existing_policy = dict(existing_policy)
            existing_policy.setdefault("enabled", enabled)
            existing_policy.setdefault(
                "max_reentries",
                features.get("max_re_entries", 1 if legacy_re_execute else 0),
            )
            existing_policy.setdefault(
                "cooldown_candles",
                features.get(
                    "re_execute_cooldown_candles",
                    features.get("breathing_space_candles", 0),
                ),
            )
            existing_policy.setdefault("trigger", trigger or "none")
            migrated["reentry_policy"] = existing_policy
            for key in legacy_reentry_keys:
                features.pop(key, None)
            if legacy_re_execute:
                warnings.append(
                    "Legacy re_execute/re-entry settings were normalized into reentry_policy."
                )
            else:
                warnings.append(
                    "Legacy re-entry settings were normalized into reentry_policy."
                )
    if "reentry_policy" not in migrated:
        migrated["reentry_policy"] = {}

    exit_rules = migrated.get("exit_rules")
    if isinstance(exit_rules, dict):
        exit_rules = dict(exit_rules)
        has_option_legs = any(
            isinstance(leg, dict)
            and (
                str(leg.get("segment", "")).lower() == "option"
                or leg.get("option_type") in {"CE", "PE"}
            )
            for case in (migrated.get("cases") or [])
            if isinstance(case, dict)
            for leg in (case.get("legs") or [])
        )
        destination = "premium" if has_option_legs else "underlying"
        for old_key, new_key in (
            ("stop_loss_points", f"{destination}_sl_pts"),
            ("take_profit_points", f"{destination}_tp_pts"),
        ):
            if old_key in exit_rules:
                value = exit_rules.pop(old_key)
                if new_key not in exit_rules:
                    exit_rules[new_key] = value
                warnings.append(
                    f"Legacy {old_key} was mapped to exit_rules.{new_key}."
                )
        migrated["exit_rules"] = exit_rules

    risk_management = migrated.get("risk_management")
    if isinstance(risk_management, dict):
        risk_management = dict(risk_management)
        for key in ("daily_max_profit", "daily_max_loss"):
            value = risk_management.get(key)
            if (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and value < 0
            ):
                risk_management[key] = abs(value)
                warnings.append(
                    f"Negative {key} was normalized to a positive magnitude."
                )
        migrated["risk_management"] = risk_management

    raw_slippage = migrated.get("slippage")
    if isinstance(raw_slippage, (int, float)) and not isinstance(raw_slippage, bool):
        migrated["slippage"] = {
            "mode": "fixed_points",
            "value": raw_slippage,
        }
        warnings.append("Legacy numeric slippage was migrated to fixed_points.")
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
    normalize = lambda value: " ".join(
        re.sub(r"[_-]+", " ", value).casefold().split()
    )
    known_names = {normalize(name) for name in names}
    known_values = {normalize(name) for name in condition_value_field_schemas()}
    known_values.update({
        "open", "high", "low", "close", "volume", "hl2", "hlc3", "ohlc4",
        "current open", "current high", "current low", "current close",
        "previous open", "previous high", "previous low", "previous close",
        "prev open", "prev high", "prev low", "prev close",
    })
    if lhs and normalize(lhs) not in known_names | known_values:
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
        "path": path,
        "code": code,
        "message": description,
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
    try:
        migrated, warnings = migrate_strategy_config(config)
    except (TypeError, ValueError) as exc:
        return {
            "valid": False,
            "execution_ready": False,
            "issues": [_issue("schema_version", "SCHEMA_INVALID", str(exc))],
            "warnings": [],
            "normalized_config": None,
        }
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
            definition.position_sizing.direction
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

    allowed_weekdays = definition.trading_window.days_of_week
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
    direction = str(definition.position_sizing.direction).upper()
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

    normalized = definition.model_dump(mode="json", exclude_unset=True)
    normalized.setdefault("schema_version", CANONICAL_SCHEMA_VERSION)
    normalized.setdefault("mode", definition.mode)
    normalized.setdefault("strategy_type", definition.strategy_type)
    normalized.setdefault("pricing_mode", definition.pricing_mode)
    normalized.setdefault("slippage", definition.slippage.model_dump(mode="json"))
    normalized.setdefault("fill_timing", definition.fill_timing.model_dump(mode="json"))
    normalized["indicator_config"] = indicators
    if definition.pricing_mode == "historical_with_synthetic_fallback" and definition.mode != "backtest":
        issues.append(
            _issue(
                "pricing_mode",
                "INCOMPATIBLE_PRICING_MODE",
                "Synthetic pricing fallback is only valid for backtests.",
            )
        )
    if definition.pricing_mode == "live_quotes" and definition.mode == "backtest":
        issues.append(
            _issue(
                "pricing_mode",
                "INCOMPATIBLE_PRICING_MODE",
                "Live quote pricing is only valid for paper or live strategies.",
            )
        )
    if definition.slippage.mode != "fixed_points":
        issues.append(
            _issue(
                "slippage.mode",
                "UNSUPPORTED_SLIPPAGE_MODE",
                f"The {definition.slippage.mode} slippage model is not yet wired to every execution engine.",
            )
        )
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
