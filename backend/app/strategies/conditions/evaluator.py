"""Vectorized tri-state evaluation of canonical and legacy strategy conditions."""

from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from dataclasses import dataclass
from datetime import time
from threading import RLock
from typing import Any

import numpy as np
import pandas as pd

from backend.app.indicators import (
    indicator_aliases,
    indicator_output_labels,
    normalize_indicator_settings,
)
from backend.app.strategies.condition_registry import canonical_condition_operator

from .operands import (
    OperandKind,
    ResolvedOperand,
    resolve_operand,
)
from .tree import legacy_conditions_to_tree
from .validation import validate_conditions

_FALSE = np.int8(0)
_TRUE = np.int8(1)
_UNKNOWN = np.int8(-1)
_CACHE_LIMIT = 128
_MASK_CACHE: OrderedDict[tuple[str, bytes, bool], np.ndarray] = OrderedDict()
_MASK_CACHE_LOCK = RLock()
_VOLUME_INDICATOR_TYPES = {
    "VWAP", "ANCHORED_VWAP", "OBV", "MFI", "CMF", "ADL",
    "VOLUME_ROC", "VOLUME_SMA", "VOLUME_EMA", "RVOL",
    "VOLUME_PROFILE", "CVD", "BID_ASK_IMBALANCE",
}
_VOLUME_OPERAND_NAMES = {
    "vwap", "anchored vwap", "obv", "mfi", "cmf",
    "accumulation/distribution", "volume roc", "volume sma",
    "volume ema", "relative volume", "cumulative volume delta",
    "volume", "current volume", "previous volume", "prev volume",
    "current candle volume", "previous candle volume", "prev candle volume",
}


class ConditionValidationError(ValueError):
    """Raised when a condition cannot be safely evaluated."""

    def __init__(self, issues: list[dict[str, Any]]) -> None:
        self.issues = issues
        details = "; ".join(
            f"{issue['path']}: {issue['message']}"
            for issue in issues
            if issue["severity"] == "error"
        )
        super().__init__(details or "Condition validation failed.")


def condition_uses_volume_data(
    condition: Any,
    indicator_config: list[dict[str, Any]] | None = None,
) -> bool:
    """Identify exact typed volume operands in a condition tree or legacy list."""
    configured = normalize_indicator_settings(indicator_config or [])
    aliases: set[str] = set()
    for item in configured:
        if not item["enabled"] or item["type"] not in _VOLUME_INDICATOR_TYPES:
            continue
        names = set(indicator_aliases(item)) | set(indicator_output_labels(item))
        aliases.update(
            " ".join(alias.replace("_", " ").casefold().split())
            for alias in names
        )

    def contains_volume(node: Any) -> bool:
        if isinstance(node, list):
            return any(contains_volume(child) for child in node)
        if not isinstance(node, dict):
            return False
        for key in ("lhs", "indicator", "rhs_indicator"):
            raw_value = node.get(key)
            if raw_value is None:
                continue
            value = " ".join(
                str(raw_value).replace("_", " ").casefold().split()
            )
            if value in _VOLUME_OPERAND_NAMES or value in aliases:
                return True
        nested = node.get("conditions", node.get("children"))
        return contains_volume(nested) if nested is not None else False

    return contains_volume(condition)


@dataclass(frozen=True)
class ConditionEvaluation:
    """Tri-state condition values; `mask` applies legacy unknown-as-ignored rules."""

    values: np.ndarray
    warnings: tuple[str, ...] = ()

    @property
    def mask(self) -> np.ndarray:
        return self.values != _FALSE

    @property
    def unknown_mask(self) -> np.ndarray:
        return self.values == _UNKNOWN


def _condition_digest(
    tree: dict[str, Any],
    indicator_config: list[dict[str, Any]] | None,
) -> str:
    encoded = json.dumps(
        {"tree": tree, "indicator_config": indicator_config},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _frame_fingerprint(frame: pd.DataFrame) -> bytes:
    digest = hashlib.blake2b(digest_size=20)
    digest.update("\0".join(str(column) for column in frame.columns).encode("utf-8"))
    digest.update(pd.util.hash_pandas_object(frame, index=True).to_numpy().tobytes())
    return digest.digest()


def _walk_leaves(node: dict[str, Any]):
    operator = str(node.get("op", "")).upper()
    if operator in {"AND", "OR", "NOT"}:
        for child in node.get("children", []):
            yield from _walk_leaves(child)
    else:
        yield node


def _truth_combine(operator: str, children: list[np.ndarray], length: int) -> np.ndarray:
    if not children:
        return np.full(length, _TRUE, dtype=np.int8)
    values = np.vstack(children)
    if operator == "NOT":
        result = values[0].copy()
        result[result == _TRUE] = _FALSE
        result[result == _FALSE] = _TRUE
        return result
    all_unknown = np.all(values == _UNKNOWN, axis=0)
    if operator == "AND":
        result = np.where(np.any(values == _FALSE, axis=0), _FALSE, _TRUE)
    else:
        result = np.where(np.any(values == _TRUE, axis=0), _TRUE, _FALSE)
    result[all_unknown] = _TRUE
    return result.astype(np.int8)


def _series_for_operand(
    operand: ResolvedOperand,
    frame: pd.DataFrame,
) -> pd.Series:
    if operand.kind in {OperandKind.TIME_OF_DAY, OperandKind.DAY_OF_WEEK}:
        if not isinstance(frame.index, pd.DatetimeIndex):
            raise ValueError(f"{operand.kind.value} requires a DatetimeIndex.")
        if frame.index.tz is None:
            raise ValueError(f"{operand.kind.value} requires a timezone-aware index.")
        if operand.kind is OperandKind.TIME_OF_DAY:
            return pd.Series(
                frame.index.hour * 3600
                + frame.index.minute * 60
                + frame.index.second
                + frame.index.microsecond / 1_000_000,
                index=frame.index,
                dtype=float,
            )
        return pd.Series(frame.index.dayofweek, index=frame.index, dtype=float)
    if operand.kind is OperandKind.NUMBER:
        return pd.Series(operand.value, index=frame.index, dtype=object)
    if operand.kind is OperandKind.CANDLE_FIELD and operand.column in {
        "hl2", "hlc3", "ohlc4",
    }:
        if operand.column == "hl2":
            values = (frame["high"] + frame["low"]) / 2
        elif operand.column == "hlc3":
            values = (frame["high"] + frame["low"] + frame["close"]) / 3
        else:
            values = (
                frame["open"] + frame["high"] + frame["low"] + frame["close"]
            ) / 4
        return pd.to_numeric(values, errors="coerce")
    if operand.column not in frame.columns:
        raise ValueError(f"Resolved condition column {operand.column!r} is unavailable.")
    return pd.to_numeric(frame[operand.column], errors="coerce")


def _apply_offset(series: pd.Series, operand: ResolvedOperand, offset: Any) -> pd.Series:
    try:
        explicit_offset = int(offset or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError("Condition offsets must be non-negative integers.") from exc
    if explicit_offset < 0:
        raise ValueError("Condition offsets must be non-negative integers.")
    return series.shift(operand.offset + explicit_offset)


def _constant_series(value: Any, index: pd.Index) -> pd.Series:
    return pd.Series(value, index=index, dtype=object)


def _numeric_array(series: pd.Series) -> np.ndarray:
    return pd.to_numeric(series, errors="coerce").to_numpy(dtype=float)


def _compare_leaf(
    condition: dict[str, Any],
    frame: pd.DataFrame,
    *,
    resolved_operands: dict[
        int, tuple[ResolvedOperand, ResolvedOperand | None, Any]
    ],
    volume_available: bool,
) -> np.ndarray:
    length = len(frame)
    operator = canonical_condition_operator(condition.get("op", condition.get("operator")))
    if operator is None:
        raise ValueError(f"Unknown condition operator {condition.get('op')!r}.")
    try:
        lhs, rhs_operand, rhs_constant = resolved_operands[id(condition)]
    except KeyError as exc:
        raise RuntimeError("Condition operands were not resolved during validation.") from exc
    lhs_series = _series_for_operand(lhs, frame)
    lhs_series = _apply_offset(
        lhs_series,
        lhs,
        condition.get("lhs_offset", 0),
    )
    if operator in {"IS_TRUE", "IS_FALSE"}:
        source = lhs_series.to_numpy()
        if source.dtype.kind in "biuf":
            numeric_source = source.astype(float)
            valid = np.isfinite(numeric_source)
            truth = valid & (numeric_source != 0)
        else:
            normalized = np.char.lower(source.astype(str))
            truth = np.isin(normalized, ["true", "1", "yes", "on"])
            valid = truth | np.isin(normalized, ["false", "0", "no", "off", ""])
        if operator == "IS_FALSE":
            truth = valid & ~truth
        values = np.where(valid & truth, _TRUE, _FALSE).astype(np.int8)
        return _apply_volume_availability(
            values,
            frame,
            lhs,
            None,
            volume_available,
        )

    rhs_type = str(condition.get("rhs_type", "value")).strip().casefold()
    if (
        rhs_operand is not None
        and lhs.kind is OperandKind.CANDLE_FIELD
        and lhs.column == "close"
        and "futures_close" in frame.columns
        and rhs_operand.indicator_type == "VWAP"
    ):
        lhs_series = _apply_offset(
            pd.to_numeric(frame["futures_close"], errors="coerce"),
            lhs,
            condition.get("lhs_offset", 0),
        )

    if operator in {"RISING", "FALLING"}:
        rhs_series = _constant_series(0.0, frame.index)
    elif rhs_type == "indicator":
        if rhs_operand is None:
            raise RuntimeError("Indicator rhs was not resolved during validation.")
        rhs_series = _series_for_operand(rhs_operand, frame)
        rhs_series = _apply_offset(
            rhs_series,
            rhs_operand,
            condition.get("rhs_offset", 0),
        )
    else:
        if lhs.kind is OperandKind.TIME_OF_DAY:
            if not isinstance(rhs_constant, time):
                raise RuntimeError("Time rhs was not resolved during validation.")
            rhs_series = _constant_series(
                rhs_constant.hour * 3600
                + rhs_constant.minute * 60
                + rhs_constant.second
                + rhs_constant.microsecond / 1_000_000,
                frame.index,
            )
        elif lhs.kind is OperandKind.DAY_OF_WEEK:
            rhs_series = _constant_series(rhs_constant, frame.index)
        else:
            rhs_series = _constant_series(rhs_constant, frame.index)
        if rhs_operand is None:
            rhs_operand = ResolvedOperand(
                OperandKind.NUMBER,
                str(rhs_constant),
                value=rhs_constant,
            )
        rhs_series = _apply_offset(
            rhs_series,
            rhs_operand,
            condition.get("rhs_offset", 0),
        )

    left = _numeric_array(lhs_series)
    right = _numeric_array(rhs_series)
    finite = np.isfinite(left) & np.isfinite(right)
    values = np.full(length, _FALSE, dtype=np.int8)

    if operator in {"CROSSES_ABOVE", "CROSSES_BELOW"}:
        previous_left = np.roll(left, 1)
        previous_right = np.roll(right, 1)
        previous_valid = np.roll(finite, 1)
        previous_valid[0] = False
        if operator == "CROSSES_ABOVE":
            crossed = previous_valid & (previous_left <= previous_right) & (left > right)
        else:
            crossed = previous_valid & (previous_left >= previous_right) & (left < right)
        crossed &= finite
        lookback = int(condition.get("lookback", 0) or 0)
        if lookback > 1:
            crossed = (
                pd.Series(crossed.astype(np.int8), index=frame.index)
                .rolling(lookback, min_periods=1)
                .max()
                .fillna(0)
                .to_numpy(dtype=bool)
            )
            crossed &= finite
        values[finite] = _FALSE
        values[crossed] = _TRUE
    elif operator in {"RISING", "FALLING"}:
        lookback = int(condition.get("lookback", 0))
        if lookback < 1:
            raise ValueError(f"{operator} requires lookback >= 1.")
        strict = bool(condition.get("strict", True))
        valid = finite.copy()
        result = np.ones(length, dtype=bool)
        for offset in range(1, lookback + 1):
            previous = np.roll(left, offset)
            valid[:offset] = False
            valid &= np.isfinite(previous)
            if operator == "RISING":
                result &= left > previous if strict else left >= previous
            else:
                result &= left < previous if strict else left <= previous
        values[valid & result] = _TRUE
    elif operator in {">", "<", ">=", "<=", "==", "!=", "BETWEEN", "OUTSIDE"}:
        if operator == ">":
            result = left > right
        elif operator == "<":
            result = left < right
        elif operator == ">=":
            result = left >= right
        elif operator == "<=":
            result = left <= right
        elif operator in {"==", "!="}:
            rel_tol = float(condition.get("rel_tol", 1e-9))
            abs_tol = float(condition.get("abs_tol", 1e-6))
            close = np.isclose(left, right, rtol=rel_tol, atol=abs_tol, equal_nan=False)
            result = close if operator == "==" else ~close
        else:
            upper = float(condition["rhs_upper_value"])
            lower_bound = np.minimum(right, upper)
            upper_bound = np.maximum(right, upper)
            between = (left >= lower_bound) & (left <= upper_bound)
            result = between if operator == "BETWEEN" else ~between
        values[finite & result] = _TRUE

    needs_volume = lhs.requires_volume or bool(
        rhs_operand is not None and rhs_operand.requires_volume
    )
    return _apply_volume_availability(
        values,
        frame,
        lhs,
        rhs_operand,
        volume_available,
        needs_volume=needs_volume,
    )


def _apply_volume_availability(
    values: np.ndarray,
    frame: pd.DataFrame,
    lhs: ResolvedOperand,
    rhs: ResolvedOperand | None,
    volume_available: bool,
    *,
    needs_volume: bool | None = None,
) -> np.ndarray:
    if needs_volume is None:
        needs_volume = lhs.requires_volume or bool(rhs and rhs.requires_volume)
    if not needs_volume:
        return values
    if not volume_available:
        values[:] = _UNKNOWN
        return values
    availability = frame.get("indicator_volume_available")
    if availability is not None:
        available_mask = pd.Series(availability, index=frame.index).fillna(False).to_numpy(dtype=bool)
    elif "volume" in frame.columns:
        available_mask = pd.to_numeric(frame["volume"], errors="coerce").notna().to_numpy()
    else:
        available_mask = np.zeros(len(frame), dtype=bool)
    values[~available_mask] = _UNKNOWN
    return values


def _evaluate_tree(
    tree: dict[str, Any],
    frame: pd.DataFrame,
    *,
    resolved_operands: dict[
        int, tuple[ResolvedOperand, ResolvedOperand | None, Any]
    ],
    volume_available: bool,
) -> np.ndarray:
    operator = str(tree.get("op", "")).strip().upper()
    if operator in {"AND", "OR", "NOT"}:
        children = [
            _evaluate_tree(
                child,
                frame,
                resolved_operands=resolved_operands,
                volume_available=volume_available,
            )
            for child in tree.get("children", [])
        ]
        return _truth_combine(operator, children, len(frame))
    return _compare_leaf(
        tree,
        frame,
        resolved_operands=resolved_operands,
        volume_available=volume_available,
    )


class ConditionEvaluator:
    """Prepare a condition tree and evaluate its leaves as whole-frame arrays."""

    def __init__(
        self,
        conditions: list[dict[str, Any]] | dict[str, Any],
        *,
        indicator_config: list[dict[str, Any]] | None = None,
        available_columns: set[str] | list[str] | tuple[str, ...] | None = None,
    ) -> None:
        self.tree, tree_warnings = legacy_conditions_to_tree(conditions)
        self.indicator_config = indicator_config
        self._tree_warnings = list(tree_warnings)
        self._last_frame: pd.DataFrame | None = None
        self._volume_available = True
        self._validation_cache: dict[tuple[str, ...], list[dict[str, Any]]] = {}
        self._resolved_cache: dict[
            tuple[str, ...],
            dict[int, tuple[ResolvedOperand, ResolvedOperand | None, Any]],
        ] = {}
        self._resolved_operands: dict[
            int, tuple[ResolvedOperand, ResolvedOperand | None, Any]
        ] | None = None
        self._last_values: np.ndarray | None = None
        if available_columns is not None:
            self._validate(set(available_columns))

    def _validate(self, columns: set[str]) -> list[dict[str, Any]]:
        key = tuple(sorted(columns))
        if key not in self._validation_cache:
            issues = validate_conditions(
                [{"entry_when": self.tree}],
                columns,
                indicator_config=self.indicator_config,
            )
            self._validation_cache[key] = issues
        return self._validation_cache[key]

    def _resolve_operands(
        self,
        columns: set[str],
    ) -> dict[int, tuple[ResolvedOperand, ResolvedOperand | None, Any]]:
        key = tuple(sorted(columns))
        if key not in self._resolved_cache:
            resolved: dict[
                int, tuple[ResolvedOperand, ResolvedOperand | None, Any]
            ] = {}
            for condition in _walk_leaves(self.tree):
                operator = canonical_condition_operator(
                    condition.get("op", condition.get("operator"))
                )
                if operator is None:
                    continue
                lhs = resolve_operand(
                    condition.get("lhs", condition.get("indicator")),
                    available_columns=columns,
                    indicator_config=self.indicator_config,
                )
                rhs_operand: ResolvedOperand | None = None
                rhs_constant: Any = None
                if operator not in {"IS_TRUE", "IS_FALSE", "RISING", "FALLING"}:
                    rhs_type = str(condition.get("rhs_type", "value")).strip().casefold()
                    if rhs_type == "indicator":
                        rhs_operand = resolve_operand(
                            condition.get("rhs_indicator"),
                            available_columns=columns,
                            indicator_config=self.indicator_config,
                            operand_type="indicator",
                        )
                    else:
                        raw_rhs = condition.get("rhs_value", condition.get("value"))
                        operand_type = (
                            "time_of_day"
                            if lhs.kind is OperandKind.TIME_OF_DAY
                            else "day_of_week"
                            if lhs.kind is OperandKind.DAY_OF_WEEK
                            else "number"
                        )
                        rhs_operand = resolve_operand(
                            raw_rhs,
                            available_columns=columns,
                            indicator_config=self.indicator_config,
                            operand_type=operand_type,
                        )
                        rhs_constant = rhs_operand.value
                resolved[id(condition)] = (lhs, rhs_operand, rhs_constant)
            self._resolved_cache[key] = resolved
        return self._resolved_cache[key]

    def _has_time_operand(self) -> bool:
        for leaf in _walk_leaves(self.tree):
            name = str(leaf.get("lhs", leaf.get("indicator", "")))
            name = " ".join(
                name.strip().replace("_", " ").replace("-", " ").casefold().split()
            )
            if name in {"time", "time of day", "timeofday", "day", "day of week", "weekday"}:
                return True
        return False

    def _max_history(self) -> int:
        history = 2
        for leaf in _walk_leaves(self.tree):
            lookback = leaf.get("lookback", 0)
            try:
                history = max(history, int(lookback or 0) + 2)
            except (TypeError, ValueError):
                continue
            for key in ("lhs_offset", "rhs_offset"):
                try:
                    history = max(history, int(leaf.get(key, 0) or 0) + int(lookback or 0) + 2)
                except (TypeError, ValueError):
                    continue
        return history

    def evaluate(
        self,
        frame: pd.DataFrame,
        *,
        volume_available: bool | None = None,
    ) -> ConditionEvaluation:
        if self._has_time_operand() and (
            not isinstance(frame.index, pd.DatetimeIndex)
            or frame.index.tz is None
        ):
            raise ValueError("Time and day conditions require a timezone-aware DatetimeIndex.")
        issues = self._validate({str(column) for column in frame.columns})
        errors = [issue for issue in issues if issue["severity"] == "error"]
        if errors:
            raise ConditionValidationError(errors)
        self._resolved_operands = self._resolve_operands(
            {str(column) for column in frame.columns}
        )
        volume_is_available = (
            volume_available
            if volume_available is not None
            else bool(frame.attrs.get("has_volume_data", "volume" in frame.columns))
        )
        cache_key = (
            _condition_digest(self.tree, self.indicator_config),
            _frame_fingerprint(frame),
            volume_is_available,
        )
        with _MASK_CACHE_LOCK:
            cached = _MASK_CACHE.get(cache_key)
            if cached is not None:
                _MASK_CACHE.move_to_end(cache_key)
        if cached is None:
            values = _evaluate_tree(
                self.tree,
                frame,
                resolved_operands=self._resolved_operands,
                volume_available=volume_is_available,
            )
            with _MASK_CACHE_LOCK:
                _MASK_CACHE[cache_key] = values.copy()
                _MASK_CACHE.move_to_end(cache_key)
                while len(_MASK_CACHE) > _CACHE_LIMIT:
                    _MASK_CACHE.popitem(last=False)
        else:
            values = cached.copy()
        self._last_frame = frame
        self._volume_available = volume_is_available
        self._last_values = values.copy()
        warnings = tuple(
            self._tree_warnings
            + [issue["message"] for issue in issues if issue["severity"] == "warning"]
        )
        return ConditionEvaluation(values.copy(), warnings)

    def evaluate_at(self, index: int) -> bool:
        """Evaluate one live bar from only its lookback/offset context."""
        if self._last_frame is None:
            raise RuntimeError("evaluate(frame) must be called before evaluate_at(index).")
        if index < 0 or index >= len(self._last_frame):
            return False
        start = max(0, index - self._max_history())
        frame_slice = self._last_frame.iloc[start:index + 1]
        values = _evaluate_tree(
            self.tree,
            frame_slice,
            resolved_operands=self._resolved_operands or {},
            volume_available=self._volume_available,
        )
        return bool(values[-1] != _FALSE)
