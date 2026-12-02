"""Typed, exact-name condition operand resolution."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import time
from difflib import get_close_matches
from enum import Enum
from typing import Any

from backend.app.indicators import indicator_aliases, indicator_output_labels


class OperandKind(str, Enum):
    CANDLE_FIELD = "CANDLE_FIELD"
    INDICATOR = "INDICATOR"
    NUMBER = "NUMBER"
    TIME_OF_DAY = "TIME_OF_DAY"
    DAY_OF_WEEK = "DAY_OF_WEEK"
    PRICE_LEVEL = "PRICE_LEVEL"


class AmbiguousAliasError(ValueError):
    """Raised when a bare alias identifies multiple configured indicators."""


class UnknownOperandError(ValueError):
    """Raised when an operand cannot be resolved to a known input."""


@dataclass(frozen=True)
class ResolvedOperand:
    kind: OperandKind
    name: str
    column: str | None = None
    value: Any = None
    offset: int = 0
    indicator_type: str | None = None
    requires_volume: bool = False

    @property
    def is_lookahead(self) -> bool:
        return self.column is not None and "chikou" in self.column.casefold().split()


_CANDLE_FIELDS: dict[str, tuple[str, int]] = {}
for _name in ("open", "high", "low", "close", "volume"):
    _CANDLE_FIELDS[_name] = (_name, 0)
    _CANDLE_FIELDS[f"current {_name}"] = (_name, 0)
    _CANDLE_FIELDS[f"current_{_name}"] = (_name, 0)
    _CANDLE_FIELDS[f"current candle {_name}"] = (_name, 0)
    _CANDLE_FIELDS[f"current_candle_{_name}"] = (_name, 0)
    _CANDLE_FIELDS[f"previous {_name}"] = (_name, 1)
    _CANDLE_FIELDS[f"previous_{_name}"] = (_name, 1)
    _CANDLE_FIELDS[f"previous candle {_name}"] = (_name, 1)
    _CANDLE_FIELDS[f"previous_candle_{_name}"] = (_name, 1)
    _CANDLE_FIELDS[f"prev_{_name}"] = (_name, 1)
    _CANDLE_FIELDS[f"prev {_name}"] = (_name, 1)
_CANDLE_FIELDS.update({
    "hl2": ("hl2", 0),
    "hl_2": ("hl2", 0),
    "hlc3": ("hlc3", 0),
    "hlc_3": ("hlc3", 0),
    "ohlc4": ("ohlc4", 0),
    "ohlc_4": ("ohlc4", 0),
})

_TIME_NAMES = {"time", "time of day", "timeofday", "time_of_day"}
_DAY_NAMES = {"day", "day of week", "day_of_week", "weekday"}
_PRICE_LEVELS = {
    "prev_day_high": ("Previous period High (DAY)",),
    "previous_day_high": ("Previous period High (DAY)",),
    "prev_day_low": ("Previous period Low (DAY)",),
    "previous_day_low": ("Previous period Low (DAY)",),
    "prev_day_close": ("Previous period Close (DAY)",),
    "previous_day_close": ("Previous period Close (DAY)",),
    "opening_range_high": ("Opening Range High (5)",),
    "opening_range_low": ("Opening Range Low (5)",),
}
_WEEKDAY_NAMES = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}


def _key(value: str) -> str:
    return " ".join(value.strip().replace("_", " ").replace("-", " ").casefold().split())


def _closest(name: str, candidates: set[str]) -> str | None:
    matches = get_close_matches(name, sorted(candidates), n=1, cutoff=0.55)
    return matches[0] if matches else None


def _unknown(name: str, available: set[str], aliases: set[str]) -> UnknownOperandError:
    suggestion = _closest(name, available | aliases)
    suffix = f" Did you mean '{suggestion}'?" if suggestion else ""
    return UnknownOperandError(f"Unknown condition operand '{name}'.{suffix}")


def resolve_operand(
    name: Any,
    *,
    available_columns: set[str] | list[str] | tuple[str, ...],
    indicator_config: list[dict[str, Any]] | None = None,
    operand_type: str | None = None,
) -> ResolvedOperand:
    """Resolve an operand exactly once; no substring or regex matching is used."""
    if not isinstance(name, (str, int, float)):
        raise _unknown(str(name), set(available_columns), set())
    raw = str(name).strip()
    normalized = _key(raw)
    available = {str(column) for column in available_columns}
    by_normalized = {_key(column): column for column in available}
    kind_hint = str(operand_type or "").strip().casefold()

    if kind_hint in {"number", "numeric"}:
        try:
            number = float(raw)
        except ValueError as exc:
            raise UnknownOperandError(f"Expected a numeric operand, got {raw!r}.") from exc
        if not math.isfinite(number):
            raise UnknownOperandError(f"Expected a finite numeric operand, got {raw!r}.")
        return ResolvedOperand(OperandKind.NUMBER, raw, value=number)
    if normalized in _TIME_NAMES and kind_hint not in {"time", "time_of_day"}:
        return ResolvedOperand(OperandKind.TIME_OF_DAY, raw)
    if kind_hint in {"time", "time_of_day"}:
        try:
            return ResolvedOperand(
                OperandKind.TIME_OF_DAY,
                raw,
                value=time.fromisoformat(raw),
            )
        except ValueError as exc:
            raise UnknownOperandError(f"Invalid time-of-day operand {raw!r}.") from exc
    if normalized in _DAY_NAMES and kind_hint not in {"day", "day_of_week"}:
        return ResolvedOperand(OperandKind.DAY_OF_WEEK, raw)
    if kind_hint in {"day", "day_of_week"}:
        try:
            weekday = int(raw)
        except ValueError:
            weekday = _WEEKDAY_NAMES.get(normalized, -1)
        if not 0 <= weekday <= 6:
            raise UnknownOperandError(f"Invalid day-of-week operand {raw!r}.")
        return ResolvedOperand(OperandKind.DAY_OF_WEEK, raw, value=weekday)
    if kind_hint in {"value", "number"}:
        try:
            number = float(raw)
        except ValueError:
            return ResolvedOperand(OperandKind.NUMBER, raw, value=raw)
        if not math.isfinite(number):
            raise UnknownOperandError(f"Expected a finite numeric operand, got {raw!r}.")
        return ResolvedOperand(OperandKind.NUMBER, raw, value=number)

    if kind_hint == "price_level":
        level_columns = {
            _key(key): value for key, value in _PRICE_LEVELS.items()
        }.get(normalized)
        if level_columns is None:
            raise _unknown(raw, available, set(_PRICE_LEVELS))
        column = next(
            (by_normalized[_key(item)] for item in level_columns if _key(item) in by_normalized),
            None,
        )
        if column is None:
            raise _unknown(raw, available, set(level_columns))
        return ResolvedOperand(OperandKind.PRICE_LEVEL, raw, column=column)

    candle_field = _CANDLE_FIELDS.get(normalized)
    if candle_field is not None:
        column_name, offset = candle_field
        if column_name in {"hl2", "hlc3", "ohlc4"}:
            required_columns = {
                "hl2": {"high", "low"},
                "hlc3": {"high", "low", "close"},
                "ohlc4": {"open", "high", "low", "close"},
            }[column_name]
            if not required_columns <= {
                _key(column) for column in available
            }:
                raise _unknown(raw, available, required_columns)
            return ResolvedOperand(
                OperandKind.CANDLE_FIELD,
                raw,
                column=column_name,
                offset=offset,
            )
        column = by_normalized.get(_key(column_name))
        if column is None:
            raise _unknown(raw, available, {column_name})
        return ResolvedOperand(
            OperandKind.CANDLE_FIELD,
            raw,
            column=column,
            offset=offset,
            requires_volume=column_name == "volume",
        )

    exact_column = by_normalized.get(normalized)
    if exact_column is not None:
        indicator_type = None
        for config in indicator_config or []:
            if not config.get("enabled", True):
                continue
            config_outputs = {
                _key(column): str(config["type"]).upper()
                for column in indicator_output_labels(config)
            }
            if normalized in config_outputs:
                indicator_type = config_outputs[normalized]
                break
        volume_types = {
            "VWAP", "ANCHORED_VWAP", "OBV", "MFI", "CMF", "ADL",
            "VOLUME_ROC", "VOLUME_SMA", "VOLUME_EMA", "RVOL",
            "VOLUME_PROFILE", "CVD", "BID_ASK_IMBALANCE",
        }
        return ResolvedOperand(
            OperandKind.INDICATOR,
            raw,
            column=exact_column,
            indicator_type=indicator_type,
            requires_volume=indicator_type in volume_types,
        )

    candidates: dict[str, dict[str, str]] = {}
    for config in indicator_config or []:
        if not config.get("enabled", True):
            continue
        outputs = indicator_output_labels(config)
        aliases = indicator_aliases(config)
        for alias, column in aliases.items():
            candidate = by_normalized.get(_key(column))
            if candidate is not None:
                candidates.setdefault(_key(alias), {})[candidate] = str(config["type"]).upper()
        for column in outputs:
            candidate = by_normalized.get(_key(column))
            if candidate is not None:
                candidates.setdefault(_key(column), {})[candidate] = str(config["type"]).upper()

    matched = candidates.get(normalized, {})
    if len(matched) > 1:
        raise AmbiguousAliasError(
            f"Ambiguous indicator alias '{raw}'; candidates: "
            + ", ".join(sorted(matched))
            + "."
        )
    if len(matched) == 1:
        column, indicator_type = next(iter(matched.items()))
        requires_volume = indicator_type in {
            "VWAP", "ANCHORED_VWAP", "OBV", "MFI", "CMF", "ADL",
            "VOLUME_ROC", "VOLUME_SMA", "VOLUME_EMA", "RVOL",
            "VOLUME_PROFILE", "CVD", "BID_ASK_IMBALANCE",
        }
        return ResolvedOperand(
            OperandKind.INDICATOR,
            raw,
            column=column,
            indicator_type=indicator_type,
            requires_volume=requires_volume,
        )

    numeric = None
    if kind_hint in {"", "indicator", "candle_field"}:
        try:
            numeric = float(raw)
        except ValueError:
            pass
    if numeric is not None:
        if not math.isfinite(numeric):
            raise UnknownOperandError(f"Expected a finite numeric operand, got {raw!r}.")
        return ResolvedOperand(OperandKind.NUMBER, raw, value=numeric)
    alias_names = {alias for config in indicator_config or [] for alias in indicator_aliases(config)}
    raise _unknown(raw, available, alias_names)
