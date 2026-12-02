from __future__ import annotations

import hashlib
import itertools
import json
import math
import random
import re
from copy import deepcopy
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.app.core.config import settings
from backend.app.indicators.engine import INDICATOR_TIMEFRAMES
from backend.app.strategies.canonical_schema import (
    SUPPORTED_TIMEFRAMES,
    validate_canonical_strategy,
)


class VariantSpaceError(ValueError):
    pass


class VariantDimension(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    path: str
    values: list[Any] = Field(min_length=2, max_length=100)


class VariantSpace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    spec_version: Literal[1]
    base_strategy: dict[str, Any]
    dimensions: list[VariantDimension] = Field(default_factory=list, max_length=30)


_SUPPORTED_DIMENSIONS: dict[str, dict[str, Any]] = {
    "contract_selector": {
        "pattern": r"/cases/\d+/legs/\d+/(strike_selection|strike_selector)",
        "effect": "EXECUTION",
    },
    "expiry_selector": {
        "pattern": r"/cases/\d+/legs/\d+/expiry",
        "effect": "EXECUTION",
    },
    "indicator_parameter": {
        "pattern": r"/indicator_config/\d+/(period|fast|slow|signal|multiplier|band_multiplier|step|max_step|long|short|medium|tenkan|kijun|senkou|rsi_period|stoch_period|k_smooth|d_smooth)",
        "effect": "SIGNAL",
    },
    "indicator_timeframe": {
        "pattern": r"/indicator_config/\d+/timeframe",
        "effect": "SIGNAL",
    },
    "base_timeframe": {
        "pattern": r"/timeframe",
        "effect": "SIGNAL",
    },
    "condition_threshold": {
        "pattern": r"/cases/\d+/(entry_when|exit_when)/\d+/(rhs_value|rhs_upper_value|value)",
        "effect": "SIGNAL",
    },
    "condition_lookback": {
        "pattern": r"/cases/\d+/(entry_when|exit_when)/\d+/lookback",
        "effect": "SIGNAL",
    },
    "condition_join": {
        "pattern": r"/cases/\d+/(entry_when|exit_when)/\d+/join",
        "effect": "SIGNAL",
    },
    "condition_include": {
        "pattern": r"/cases/\d+/(entry_when|exit_when)/\d+",
        "effect": "SIGNAL",
    },
    "stop_loss_percent": {
        "pattern": r"/risk_management/transaction_sl_pct",
        "effect": "EXECUTION",
    },
    "take_profit_percent": {
        "pattern": r"/risk_management/transaction_tp_pct",
        "effect": "EXECUTION",
    },
    "stop_loss_points": {
        "pattern": r"/exit_rules/stop_loss_points",
        "effect": "EXECUTION",
    },
    "take_profit_points": {
        "pattern": r"/exit_rules/take_profit_points",
        "effect": "EXECUTION",
    },
    "reward_to_risk": {
        "pattern": r"/exit_rules/reward_to_risk",
        "effect": "EXECUTION",
    },
    "max_holding_candles": {
        "pattern": r"/exit_rules/max_holding_candles",
        "effect": "EXECUTION",
    },
    "square_off_time": {
        "pattern": r"/exit_rules/square_off_time",
        "effect": "EXECUTION",
    },
    "trailing_activation_points": {
        "pattern": r"/exit_rules/fixed_trailing_stop/activation_points",
        "effect": "EXECUTION",
    },
    "trailing_step_points": {
        "pattern": r"/exit_rules/fixed_trailing_stop/step_points",
        "effect": "EXECUTION",
    },
    "trailing_break_even_offset_points": {
        "pattern": r"/exit_rules/fixed_trailing_stop/break_even_offset_points",
        "effect": "EXECUTION",
    },
    "slippage_percent": {
        "pattern": r"/slippage",
        "effect": "EXECUTION",
    },
    "entry_window_start": {
        "pattern": r"/trading_window/start_time",
        "effect": "SIGNAL",
    },
    "entry_window_end": {
        "pattern": r"/trading_window/end_time",
        "effect": "SIGNAL",
    },
    "days_of_week": {
        "pattern": r"/trading_window/days_of_week",
        "effect": "SIGNAL",
    },
    "max_entries_per_day": {
        "pattern": r"/risk_management/max_transactions_per_day",
        "effect": "EXECUTION",
    },
    "fixed_lots": {
        "pattern": r"/cases/\d+/legs/\d+/lots",
        "effect": "EXECUTION",
    },
    "direction": {
        "pattern": r"/position_sizing/direction",
        "effect": "SIGNAL",
    },
    "option_action": {
        "pattern": r"/cases/\d+/legs/\d+/action",
        "effect": "EXECUTION",
    },
    "reentry_limit": {
        "pattern": r"/reentry_policy/max_reentries",
        "effect": "EXECUTION",
    },
    "cooldown": {
        "pattern": r"/reentry_policy/cooldown_candles",
        "effect": "EXECUTION",
    },
}


_DIMENSION_CATALOG = [
    ("contract.fixed_distance_points", "contract_selection_and_structure", "SUPPORTED", "EXECUTION", "test_distance_and_percentage_selectors_use_nearest_listed_strike"),
    ("contract.percent_underlying", "contract_selection_and_structure", "SUPPORTED", "EXECUTION", "test_distance_and_percentage_selectors_use_nearest_listed_strike"),
    ("contract.premium_nearest", "contract_selection_and_structure", "PARTIAL", "EXECUTION", "test_premium_selectors_use_actual_candidate_contract_candles"),
    ("contract.premium_range", "contract_selection_and_structure", "PARTIAL", "EXECUTION", "test_premium_selectors_use_actual_candidate_contract_candles"),
    ("contract.delta_target", "contract_selection_and_structure", "NOT_SUPPORTED", "EXECUTION", None),
    ("contract.expiry_choice", "contract_selection_and_structure", "SUPPORTED", "EXECUTION", "test_nearest_expiry_selects_nearest_weekly_contract"),
    ("structure.wing_width", "contract_selection_and_structure", "NOT_SUPPORTED", "EXECUTION", None),
    ("structure.hedge_distance", "contract_selection_and_structure", "NOT_SUPPORTED", "EXECUTION", None),
    ("structure.spread_width", "contract_selection_and_structure", "NOT_SUPPORTED", "EXECUTION", None),
    ("structure.leg_ratios", "contract_selection_and_structure", "NOT_SUPPORTED", "EXECUTION", None),
    ("indicators.parameters", "indicators", "SUPPORTED", "SIGNAL", "test_indicator_parameter_and_timeframe_variants_match_standard_engine"),
    ("indicators.type_swaps", "indicators", "NOT_SUPPORTED", "SIGNAL", None),
    ("indicators.timeframe", "indicators", "SUPPORTED", "SIGNAL", "test_indicator_parameter_and_timeframe_variants_match_standard_engine"),
    ("indicators.output_used", "indicators", "NOT_SUPPORTED", "SIGNAL", None),
    ("timeframe.base", "indicators", "SUPPORTED", "SIGNAL", "test_validation_estimate_run_and_result_fetch_are_archive_only"),
    ("conditions.thresholds", "conditions", "SUPPORTED", "SIGNAL", "test_variant_batch_matches_standard_engine_trade_for_trade"),
    ("conditions.lookbacks", "conditions", "SUPPORTED", "SIGNAL", "test_lookback_variants_match_standard_engine"),
    ("conditions.confirmation_candles", "conditions", "NOT_SUPPORTED", "SIGNAL", None),
    ("conditions.and_or", "conditions", "SUPPORTED", "SIGNAL", "test_condition_join_and_inclusion_variants_match_standard_engine"),
    ("conditions.include_omit", "conditions", "SUPPORTED", "SIGNAL", "test_condition_join_and_inclusion_variants_match_standard_engine"),
    ("exits.stop_loss_percent", "exits_and_risk", "SUPPORTED", "EXECUTION", "test_variant_batch_matches_standard_engine_trade_for_trade"),
    ("exits.target_percent", "exits_and_risk", "SUPPORTED", "EXECUTION", "test_variant_batch_matches_standard_engine_trade_for_trade"),
    ("exits.atr_multiple", "exits_and_risk", "NOT_SUPPORTED", "EXECUTION", None),
    ("exits.stop_loss_points", "exits_and_risk", "SUPPORTED", "EXECUTION", "test_priority_exit_variants_match_standard_engine_trade_for_trade"),
    ("exits.target_points", "exits_and_risk", "SUPPORTED", "EXECUTION", "test_priority_exit_variants_match_standard_engine_trade_for_trade"),
    ("exits.reward_to_risk", "exits_and_risk", "SUPPORTED", "EXECUTION", "test_priority_exit_variants_match_standard_engine_trade_for_trade"),
    ("exits.trailing_fixed", "exits_and_risk", "SUPPORTED", "EXECUTION", "test_fixed_step_trailing_variants_match_standard_engine"),
    ("exits.trailing_atr", "exits_and_risk", "NOT_SUPPORTED", "EXECUTION", None),
    ("exits.trailing_parabolic_sar", "exits_and_risk", "NOT_SUPPORTED", "EXECUTION", None),
    ("exits.trailing_moving_average_step", "exits_and_risk", "NOT_SUPPORTED", "EXECUTION", None),
    ("exits.break_even", "exits_and_risk", "NOT_SUPPORTED", "EXECUTION", None),
    ("exits.partial_exits", "exits_and_risk", "NOT_SUPPORTED", "EXECUTION", None),
    ("exits.indicator_based", "exits_and_risk", "NOT_SUPPORTED", "SIGNAL", None),
    ("exits.time_based_and_square_off", "exits_and_risk", "SUPPORTED", "EXECUTION", "test_priority_exit_variants_match_standard_engine_trade_for_trade"),
    ("exits.leg_or_case_level", "exits_and_risk", "NOT_SUPPORTED", "EXECUTION", None),
    ("time_filters.entry_window", "time_filters_and_entry_timing", "SUPPORTED", "SIGNAL", "test_weekday_and_direction_variants_match_standard_engine"),
    ("time_filters.time_buckets", "time_filters_and_entry_timing", "NOT_SUPPORTED", "SIGNAL", None),
    ("time_filters.no_trade_first_minutes", "time_filters_and_entry_timing", "NOT_SUPPORTED", "SIGNAL", None),
    ("time_filters.day_of_week", "time_filters_and_entry_timing", "SUPPORTED", "SIGNAL", "test_weekday_and_direction_variants_match_standard_engine"),
    ("time_filters.expiry_day", "time_filters_and_entry_timing", "NOT_SUPPORTED", "SIGNAL", None),
    ("time_filters.month", "time_filters_and_entry_timing", "NOT_SUPPORTED", "SIGNAL", None),
    ("entry_timing.signal_close_or_next_open", "time_filters_and_entry_timing", "NOT_SUPPORTED", "SIGNAL", None),
    ("entry_timing.delay_candles", "time_filters_and_entry_timing", "NOT_SUPPORTED", "SIGNAL", None),
    ("trade_count.maximum_entries_per_day", "trade_count", "SUPPORTED", "EXECUTION", "test_trade_count_and_reentry_variants_match_standard_engine"),
    ("trade_count.cooldown", "trade_count", "SUPPORTED", "EXECUTION", "test_trade_count_and_reentry_variants_match_standard_engine"),
    ("trade_count.reentry_limit", "trade_count", "SUPPORTED", "EXECUTION", "test_trade_count_and_reentry_variants_match_standard_engine"),
    ("regime.adx_strength", "regime_filters", "NOT_SUPPORTED", "SIGNAL", None),
    ("regime.higher_timeframe_trend", "regime_filters", "NOT_SUPPORTED", "SIGNAL", None),
    ("regime.volatility_percentile", "regime_filters", "NOT_SUPPORTED", "SIGNAL", None),
    ("regime.gap_days", "regime_filters", "NOT_SUPPORTED", "SIGNAL", None),
    ("regime.narrow_range_days", "regime_filters", "NOT_SUPPORTED", "SIGNAL", None),
    ("regime.vix", "regime_filters", "NOT_SUPPORTED", "SIGNAL", None),
    ("sizing.fixed_lots", "sizing_and_direction", "SUPPORTED", "EXECUTION", "test_variant_batch_matches_standard_engine_trade_for_trade"),
    ("sizing.percent_capital", "sizing_and_direction", "NOT_SUPPORTED", "EXECUTION", None),
    ("sizing.risk_based", "sizing_and_direction", "NOT_SUPPORTED", "EXECUTION", None),
    ("sizing.direction", "sizing_and_direction", "SUPPORTED", "SIGNAL", "test_weekday_and_direction_variants_match_standard_engine"),
    ("sizing.option_buy_sell", "sizing_and_direction", "SUPPORTED", "EXECUTION", "test_contract_selector_variants_match_standard_engine_with_fixed_contract_data"),
    ("sizing.kelly", "sizing_and_direction", "NOT_SUPPORTED", "EXECUTION", None),
    ("sizing.optimal_f", "sizing_and_direction", "NOT_SUPPORTED", "EXECUTION", None),
    ("execution.slippage", "execution_assumptions", "SUPPORTED", "EXECUTION", "test_slippage_variants_match_standard_engine"),
    ("execution.charge_profile", "execution_assumptions", "NOT_SUPPORTED", "EXECUTION", None),
]


def capability_catalog() -> list[dict[str, Any]]:
    entries = []
    for name, group, status, effect, proof in _DIMENSION_CATALOG:
        reason = None
        if status == "PARTIAL" and name.startswith("contract.premium"):
            reason = (
                "Runs only when actual historical premiums are archived for every "
                "contract candidate at the selected expiry; otherwise resolution fails."
            )
        elif status == "PARTIAL":
            reason = "The canonical engine supports the underlying behavior, but the variant runner does not cover every form."
        elif status == "NOT_SUPPORTED" and name == "contract.delta_target":
            reason = "No real historical option Greeks are present in the configured availability evidence."
        elif status == "NOT_SUPPORTED" and name == "execution.charge_profile":
            reason = (
                "The versioned, effective-dated fee profile is authoritative and "
                "cannot be overridden per variant."
            )
        elif status == "NOT_SUPPORTED" and name == "exits.atr_multiple":
            reason = "ATR-multiple stop and target semantics are not implemented."
        elif status == "NOT_SUPPORTED":
            reason = "Not exposed as an executable variant dimension in this phase."
        entries.append({
            "name": name,
            "group": group,
            "status": status,
            "reason": reason,
            "proof_test": proof,
            "changes": effect,
        })
    return entries


def _tokens(path: str) -> list[str]:
    if not path.startswith("/") or path == "/":
        raise VariantSpaceError("Variant paths must be non-root JSON pointers.")
    return [
        token.replace("~1", "/").replace("~0", "~")
        for token in path[1:].split("/")
    ]


def _get_parent(document: Any, tokens: list[str]) -> tuple[Any, str]:
    current = document
    for token in tokens[:-1]:
        current = current[int(token)] if isinstance(current, list) else current[token]
    return current, tokens[-1]


def _read_pointer(document: Any, path: str) -> Any:
    current = document
    for token in _tokens(path):
        current = current[int(token)] if isinstance(current, list) else current[token]
    return current


def _write_pointer(document: Any, path: str, value: Any) -> None:
    parent, key = _get_parent(document, _tokens(path))
    if isinstance(parent, list):
        parent[int(key)] = deepcopy(value)
    else:
        parent[key] = deepcopy(value)


def _validate_dimension(dimension: VariantDimension) -> None:
    definition = _SUPPORTED_DIMENSIONS.get(dimension.name)
    if definition is None:
        raise VariantSpaceError(
            f"Dimension '{dimension.name}' is not executable in this phase."
        )
    if not re.fullmatch(definition["pattern"], dimension.path):
        raise VariantSpaceError(
            f"Path '{dimension.path}' is not allowed for dimension '{dimension.name}'."
        )
    if len({
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
        for value in dimension.values
    }) != len(dimension.values):
        raise VariantSpaceError(
            f"Dimension '{dimension.name}' contains duplicate values."
        )
    if dimension.name == "condition_include" and any(
        type(value) is not bool for value in dimension.values
    ):
        raise VariantSpaceError("condition_include values must be booleans.")
    if dimension.name == "indicator_parameter":
        try:
            match = re.fullmatch(
                r"/indicator_config/(\d+)/(period|fast|slow|signal|multiplier|band_multiplier|step|max_step|long|short|medium|tenkan|kijun|senkou|rsi_period|stoch_period|k_smooth|d_smooth)",
                dimension.path,
            )
            if match is None:
                raise ValueError
            for value in dimension.values:
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(float(value))
                    or value <= 0
                ):
                    raise VariantSpaceError(
                        "Indicator parameter values must be numeric."
                    )
        except ValueError as exc:
            raise VariantSpaceError(
                f"Invalid indicator parameter path '{dimension.path}'."
            ) from exc
    elif dimension.name == "indicator_timeframe":
        _require_values(
            dimension,
            lambda value: isinstance(value, str) and value in SUPPORTED_TIMEFRAMES,
            "Indicator timeframes must be supported candle intervals.",
        )
    elif dimension.name == "base_timeframe":
        _require_values(
            dimension,
            lambda value: isinstance(value, str) and value in SUPPORTED_TIMEFRAMES,
            "Base timeframes must be supported candle intervals.",
        )
    elif dimension.name == "condition_threshold":
        _require_values(
            dimension,
            lambda value: (
                not isinstance(value, bool)
                and isinstance(value, (str, int, float))
                and (not isinstance(value, float) or math.isfinite(value))
            ),
            "Condition thresholds must be finite numbers or strings.",
        )
    elif dimension.name == "condition_lookback":
        _require_values(
            dimension,
            lambda value: type(value) is int and value >= 0,
            "Condition lookbacks must be non-negative integers.",
        )
    elif dimension.name == "condition_join":
        _require_values(
            dimension,
            lambda value: isinstance(value, str) and value in {"AND", "OR"},
            "Condition joins must be AND or OR.",
        )
    elif dimension.name in {"stop_loss_percent", "take_profit_percent"}:
        _require_values(
            dimension,
            lambda value: (
                value is None
                or (
                    not isinstance(value, bool)
                    and isinstance(value, (int, float))
                    and math.isfinite(float(value))
                    and value > 0
                )
            ),
            "Stop and target percentages must be None or finite positive numbers.",
        )
    elif dimension.name in {
        "stop_loss_points",
        "take_profit_points",
        "reward_to_risk",
        "trailing_activation_points",
        "trailing_step_points",
    }:
        _require_values(
            dimension,
            lambda value: (
                not isinstance(value, bool)
                and isinstance(value, (int, float))
                and math.isfinite(float(value))
                and value > 0
            ),
            "Point exits and trailing values must be finite positive numbers.",
        )
    elif dimension.name == "trailing_break_even_offset_points":
        _require_values(
            dimension,
            lambda value: (
                not isinstance(value, bool)
                and isinstance(value, (int, float))
                and math.isfinite(float(value))
                and value >= 0
            ),
            "Trailing break-even offset must be a finite non-negative number.",
        )
    elif dimension.name == "max_holding_candles":
        _require_values(
            dimension,
            lambda value: type(value) is int and value >= 1,
            "Maximum holding candles must be a positive integer.",
        )
    elif dimension.name == "square_off_time":
        _require_values(
            dimension,
            lambda value: (
                isinstance(value, str)
                and re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value) is not None
            ),
            "Square-off values must use a valid HH:MM time.",
        )
    elif dimension.name == "slippage_percent":
        _require_values(
            dimension,
            lambda value: (
                not isinstance(value, bool)
                and isinstance(value, (int, float))
                and math.isfinite(float(value))
                and value >= 0
            ),
            "Slippage percentages must be finite non-negative numbers.",
        )
    elif dimension.name in {"entry_window_start", "entry_window_end"}:
        _require_values(
            dimension,
            lambda value: (
                isinstance(value, str)
                and re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value) is not None
            ),
            "Entry-window values must use a valid HH:MM time.",
        )
    elif dimension.name == "days_of_week":
        _require_values(
            dimension,
            lambda value: (
                isinstance(value, list)
                and all(type(day) is int and 0 <= day <= 6 for day in value)
                and len(set(value)) == len(value)
            ),
            "days_of_week values must be duplicate-free lists of integers 0 through 6.",
        )
    elif dimension.name in {"max_entries_per_day", "fixed_lots"}:
        _require_values(
            dimension,
            lambda value: type(value) is int and value >= 1,
            "Entry limits and fixed lots must be positive integers.",
        )
    elif dimension.name == "direction":
        _require_values(
            dimension,
            lambda value: isinstance(value, str)
            and value.upper() in {"LONG_ONLY", "SHORT_ONLY", "BOTH"},
            "Direction must be LONG_ONLY, SHORT_ONLY, or BOTH.",
        )
    elif dimension.name == "option_action":
        _require_values(
            dimension,
            lambda value: isinstance(value, str)
            and value in {"Buy", "Sell"},
            "Option actions must be Buy or Sell.",
        )
    elif dimension.name in {"reentry_limit", "cooldown"}:
        _require_values(
            dimension,
            lambda value: type(value) is int and value >= 0,
            "Re-entry limits and cooldowns must be non-negative integers.",
        )


def _require_values(
    dimension: VariantDimension,
    predicate: Any,
    message: str,
) -> None:
    if not all(predicate(value) for value in dimension.values):
        raise VariantSpaceError(message)


def _apply_dimensions(
    base: dict[str, Any],
    dimensions: list[VariantDimension],
    values: tuple[Any, ...],
) -> dict[str, Any]:
    config = deepcopy(base)
    removals: dict[str, list[int]] = {}
    try:
        for dimension, value in zip(dimensions, values):
            if dimension.name == "condition_include":
                if value is False:
                    match = re.fullmatch(
                        r"/cases/(\d+)/(entry_when|exit_when)/(\d+)",
                        dimension.path,
                    )
                    if match is None:
                        raise VariantSpaceError(
                            f"Invalid condition path '{dimension.path}'."
                        )
                    parent_path = f"/cases/{match.group(1)}/{match.group(2)}"
                    removals.setdefault(parent_path, []).append(int(match.group(3)))
                continue
            _write_pointer(config, dimension.path, value)
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, VariantSpaceError):
            raise
        raise VariantSpaceError("A variant path does not exist in the base strategy.") from exc
    for path, indexes in removals.items():
        conditions = _read_pointer(config, path)
        for index in sorted(indexes, reverse=True):
            if index >= len(conditions):
                raise VariantSpaceError(f"Condition index is out of range at '{path}'.")
            conditions.pop(index)
    return config


def _fingerprint(config: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(
            config,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()


def _signal_fingerprint(config: dict[str, Any]) -> str:
    signal_config = {
        "timeframe": config.get("timeframe"),
        "indicator_config": config.get("indicator_config"),
        "cases": [
            {
                "entry_when": case.get("entry_when"),
                "exit_when": case.get("exit_when"),
            }
            for case in config.get("cases", [])
        ],
        "trading_window": {
            key: (config.get("trading_window") or {}).get(key)
            for key in ("start_time", "end_time", "days_of_week")
        },
        "direction": (config.get("position_sizing") or {}).get("direction", "BOTH"),
    }
    return _fingerprint(signal_config)


def _validated_base(space: VariantSpace) -> dict[str, Any]:
    validation = validate_canonical_strategy(space.base_strategy)
    if not validation["execution_ready"]:
        raise VariantSpaceError(
            f"Base strategy is not execution-ready: {validation['issues']}"
        )
    base = validation["normalized_config"]
    for dimension in space.dimensions:
        try:
            _get_parent(base, _tokens(dimension.path))
            if dimension.name == "condition_include":
                _read_pointer(base, dimension.path)
        except (IndexError, KeyError, TypeError, ValueError) as exc:
            raise VariantSpaceError(
                f"Variant path '{dimension.path}' does not exist in the base strategy."
            ) from exc
    return base


def _variant_record(
    config: dict[str, Any],
    dimensions: list[VariantDimension],
    values: tuple[Any, ...],
    index: int,
) -> dict[str, Any]:
    validation = validate_canonical_strategy(config)
    if not validation["execution_ready"]:
        raise VariantSpaceError(
            f"Generated variant {index + 1} is invalid: {validation['issues']}"
        )
    normalized = validation["normalized_config"]
    base_minutes = INDICATOR_TIMEFRAMES[normalized["timeframe"]]
    for indicator in normalized.get("indicator_config", []):
        indicator_timeframe = indicator.get("timeframe")
        if (
            indicator_timeframe
            and INDICATOR_TIMEFRAMES[indicator_timeframe] < base_minutes
        ):
            raise VariantSpaceError(
                f"Indicator timeframe '{indicator_timeframe}' is finer than the "
                f"available strategy candles '{normalized['timeframe']}'."
            )
    overrides = {
        dimension.path: value
        for dimension, value in zip(dimensions, values)
    }
    fingerprint = _fingerprint(normalized)
    return {
        "variant_id": fingerprint,
        "fingerprint": fingerprint,
        "overrides": overrides,
        "strategy_config": normalized,
        "signal_configuration_fingerprint": _signal_fingerprint(normalized),
    }


def count_variants(space: VariantSpace) -> dict[str, Any]:
    paths: set[str] = set()
    for dimension in space.dimensions:
        _validate_dimension(dimension)
        if dimension.path in paths:
            raise VariantSpaceError(
                f"Variant path '{dimension.path}' may be varied only once."
            )
        paths.add(dimension.path)
    _validated_base(space)

    total = 1
    signal_count = 1
    execution_count = 1
    for dimension in space.dimensions:
        cardinality = len(dimension.values)
        total *= cardinality
        effect = _SUPPORTED_DIMENSIONS[dimension.name]["effect"]
        if effect == "SIGNAL":
            signal_count *= cardinality
        else:
            execution_count *= cardinality
    return {
        "variant_count": total,
        "signal_configuration_count": signal_count,
        "execution_variants_per_signal_configuration": execution_count,
        "one_at_a_time_upper_bound_count": 1
        + sum(len(dimension.values) - 1 for dimension in space.dimensions),
        "max_variants": settings.OPTIMIZATION_MAX_VARIANTS,
        "cap_exceeded": total > settings.OPTIMIZATION_MAX_VARIANTS,
        "suggested_alternatives": ["one_at_a_time", "seeded_sample"],
        "warning": (
            "Variant space is large; consider one-at-a-time or seeded sampling."
            if total > 100
            else None
        ),
    }


def generate_variants(space: VariantSpace) -> list[dict[str, Any]]:
    counts = count_variants(space)
    if counts["cap_exceeded"]:
        raise VariantSpaceError(
            f"Variant count {counts['variant_count']} exceeds the configured cap "
            f"of {counts['max_variants']}."
        )
    base = _validated_base(space)
    dimensions = space.dimensions
    combinations = itertools.product(*(dimension.values for dimension in dimensions))
    variants = []
    for index, values in enumerate(combinations):
        config = _apply_dimensions(base, dimensions, values)
        variants.append(
            _variant_record(config, dimensions, values, index)
        )
    return variants


def generate_sampled_variants(
    space: VariantSpace,
    *,
    sample_count: int,
    seed: int,
) -> list[dict[str, Any]]:
    """Generate a deterministic sample without expanding the full Cartesian space."""
    counts = count_variants(space)
    if sample_count < 1 or sample_count > settings.OPTIMIZATION_MAX_VARIANTS:
        raise VariantSpaceError(
            f"Sample count must be between 1 and {settings.OPTIMIZATION_MAX_VARIANTS}."
        )
    total = counts["variant_count"]
    sample_count = min(sample_count, total)
    randomizer = random.Random(seed)
    indexes: set[int] = set()
    while len(indexes) < sample_count:
        indexes.add(randomizer.randrange(total))
    base = _validated_base(space)
    dimensions = space.dimensions
    variants = []
    for output_index, combination_index in enumerate(sorted(indexes)):
        remainder = combination_index
        values: list[Any] = [None] * len(dimensions)
        for dimension_index in range(len(dimensions) - 1, -1, -1):
            dimension = dimensions[dimension_index]
            values[dimension_index] = dimension.values[
                remainder % len(dimension.values)
            ]
            remainder //= len(dimension.values)
        variant_values = tuple(values)
        config = _apply_dimensions(base, dimensions, variant_values)
        variants.append(
            _variant_record(config, dimensions, variant_values, output_index)
        )
    return variants


def generate_one_at_a_time_variants(
    space: VariantSpace,
) -> list[dict[str, Any]]:
    """Generate the canonical base plus each individual dimension value."""
    counts = count_variants(space)
    count = counts["one_at_a_time_upper_bound_count"]
    if count > settings.OPTIMIZATION_MAX_VARIANTS:
        raise VariantSpaceError(
            f"One-at-a-time count {count} exceeds the configured cap "
            f"of {settings.OPTIMIZATION_MAX_VARIANTS}."
        )
    base = _validated_base(space)
    variants = [_variant_record(base, [], (), 0)]
    seen = {variants[0]["fingerprint"]}
    for dimension in space.dimensions:
        for value in dimension.values:
            config = _apply_dimensions(base, [dimension], (value,))
            record = _variant_record(
                config,
                [dimension],
                (value,),
                len(variants),
            )
            if record["fingerprint"] not in seen:
                variants.append(record)
                seen.add(record["fingerprint"])
    return variants


def generate_condition_ablation_variants(
    space: VariantSpace,
) -> list[dict[str, Any]]:
    """Generate the base config and one config with each condition omitted."""
    if space.dimensions:
        raise VariantSpaceError(
            "Condition ablation uses the base strategy directly; dimensions must be empty."
        )
    base = _validated_base(space)
    variants = [_variant_record(base, [], (), 0)]
    seen = {variants[0]["fingerprint"]}
    for case_index, case in enumerate(base.get("cases", [])):
        for condition_key in ("entry_when", "exit_when"):
            conditions = case.get(condition_key, [])
            for condition_index in range(len(conditions)):
                config = deepcopy(base)
                config["cases"][case_index][condition_key].pop(condition_index)
                record = _variant_record(config, [], (), len(variants))
                if record["fingerprint"] in seen:
                    continue
                record["overrides"] = {
                    "operation": "remove_condition",
                    "path": (
                        f"/cases/{case_index}/{condition_key}/{condition_index}"
                    ),
                }
                variants.append(record)
                seen.add(record["fingerprint"])
    if len(variants) == 1:
        raise VariantSpaceError(
            "Condition ablation requires at least one entry or exit condition."
        )
    if len(variants) > settings.OPTIMIZATION_MAX_VARIANTS:
        raise VariantSpaceError(
            f"Condition ablation count {len(variants)} exceeds the configured cap "
            f"of {settings.OPTIMIZATION_MAX_VARIANTS}."
        )
    return variants
