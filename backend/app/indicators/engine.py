"""Shared deterministic batch calculations for StockLab technical indicators."""

from __future__ import annotations

import re
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import numpy as np
import pandas as pd

from .price_action import price_action_output_names, price_action_outputs
from .registry import (
    DEFAULT_INDICATORS,
    INDICATOR_DEFAULTS,
    INDICATOR_TYPES,
    PARAMETER_SCHEMAS,
    PRICE_SOURCES,
    VALIDATION_RULES,
)

PRICE_ACTION_TYPES = {
    "PIVOT_POINTS", "CPR", "PREVIOUS_LEVELS", "OPENING_RANGE", "FIBONACCI",
    "SWING_STRUCTURE", "FAIR_VALUE_GAP", "STRUCTURE_EVENTS", "ORDER_BLOCKS",
    "SUPPLY_DEMAND",
}
INDICATOR_TIMEFRAMES = {
    "1m": 1,
    "3m": 3,
    "5m": 5,
    "10m": 10,
    "15m": 15,
    "30m": 30,
    "1h": 60,
    "1d": 1440,
}


def _finite_number(value: Any, name: str, minimum: float, maximum: float) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be numeric.") from exc
    if not np.isfinite(result) or not minimum <= result <= maximum:
        raise ValueError(f"{name} must be between {minimum:g} and {maximum:g}.")
    return result


def normalize_indicator_settings(settings: Any) -> list[dict[str, Any]]:
    if settings is None:
        settings = DEFAULT_INDICATORS
    if not isinstance(settings, list) or len(settings) > 50:
        raise ValueError("indicator_config must be a list containing no more than 50 indicators.")

    normalized: list[dict[str, Any]] = []
    for item in settings:
        if not isinstance(item, dict):
            raise TypeError("Each indicator configuration must be an object.")
        item = dict(item)
        parameters = item.get("parameters")
        if parameters is not None:
            if not isinstance(parameters, dict):
                raise ValueError("Indicator parameters must be an object.")
            for name, value in parameters.items():
                item.setdefault(name, value)
        kind = str(item.get("type", "")).upper()
        if kind not in INDICATOR_TYPES:
            raise ValueError(f"Unsupported indicator type: {kind or '(empty)'}.")
        entry: dict[str, Any] = {
            "id": str(item.get("id") or kind.lower()),
            "type": kind,
            "enabled": bool(item.get("enabled", True)),
            "color": str(item.get("color") or "#38bdf8"),
            "price_source": str(
                item.get("price_source", INDICATOR_DEFAULTS[kind].get("price_source", "CLOSE"))
            ).upper(),
        }
        timeframe = item.get("timeframe")
        if timeframe is not None:
            timeframe = str(timeframe).strip().lower()
            if timeframe not in INDICATOR_TIMEFRAMES:
                raise ValueError(
                    f"Unsupported indicator timeframe: {timeframe or '(empty)' }."
                )
            entry["timeframe"] = timeframe
        if entry["price_source"] not in PRICE_SOURCES:
            raise ValueError(f"Unsupported price_source: {entry['price_source']}.")

        schema = PARAMETER_SCHEMAS[kind]["parameters"]
        for name, (minimum, maximum) in schema.items():
            default = _parameter_default(kind, name)
            value = _finite_number(item.get(name, default), f"{kind} {name}", minimum, maximum)
            if name in {
                "period", "tenkan", "kijun", "senkou", "displacement", "fast",
                "slow", "signal", "rsi_period", "stoch_period", "k_smooth",
                "d_smooth", "long", "short", "medium", "minutes", "left_bars",
                "right_bars", "atr_period", "min_separation", "lookback",
                "base_bars",
            }:
                if not value.is_integer():
                    raise ValueError(f"{kind} {name} must be an integer.")
                entry[name] = int(value)
            else:
                entry[name] = value
        for name, choices in PARAMETER_SCHEMAS[kind].get("choices", {}).items():
            value = str(item.get(name, INDICATOR_DEFAULTS[kind][name])).upper()
            if value not in choices:
                raise ValueError(f"{kind} {name} must be one of {', '.join(choices)}.")
            entry[name] = value
        for name in ("anchor_timestamp", "range_start", "range_end", "session_timezone", "session_start"):
            if name in INDICATOR_DEFAULTS[kind]:
                value = str(item.get(name, INDICATOR_DEFAULTS[kind][name])).strip()
                if name in {"anchor_timestamp", "range_start", "range_end"} and value:
                    try:
                        pd.Timestamp(value)
                    except (TypeError, ValueError) as exc:
                        raise ValueError(f"{kind} {name} must be a valid ISO-8601 timestamp.") from exc
                entry[name] = value
        if "session_timezone" in entry:
            try:
                ZoneInfo(entry["session_timezone"])
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise ValueError(f"{kind} session_timezone must be a valid IANA timezone.") from exc
        if "session_start" in entry and not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", entry["session_start"]):
            raise ValueError(f"{kind} session_start must use HH:MM 24-hour time.")
        if kind == "MACD" and entry["fast"] >= entry["slow"]:
            raise ValueError("MACD fast period must be less than slow period.")
        if kind in {"STOCH_RSI", "STOCH"}:
            oversold = _finite_number(item.get("oversold", INDICATOR_DEFAULTS[kind]["oversold"]), f"{kind} oversold", 0, 100)
            overbought = _finite_number(item.get("overbought", INDICATOR_DEFAULTS[kind]["overbought"]), f"{kind} overbought", 0, 100)
            if oversold >= overbought:
                raise ValueError(f"{kind} thresholds must satisfy oversold < overbought.")
            entry.update({"oversold": oversold, "overbought": overbought})
        if kind == "CCI":
            oversold = _finite_number(item.get("oversold", -100), "CCI oversold", -500, 500)
            overbought = _finite_number(item.get("overbought", 100), "CCI overbought", -500, 500)
            if oversold >= overbought:
                raise ValueError("CCI thresholds must satisfy oversold < overbought.")
            entry.update({"oversold": oversold, "overbought": overbought})
        if kind == "WILLIAMS_R":
            oversold = _finite_number(item.get("oversold", -80), "Williams %R oversold", -100, 0)
            overbought = _finite_number(item.get("overbought", -20), "Williams %R overbought", -100, 0)
            if oversold >= overbought:
                raise ValueError("Williams %R thresholds must satisfy oversold < overbought.")
            entry.update({"oversold": oversold, "overbought": overbought})
        if kind == "ULTIMATE":
            oversold = _finite_number(item.get("oversold", 30), "Ultimate Oscillator oversold", 0, 100)
            overbought = _finite_number(item.get("overbought", 70), "Ultimate Oscillator overbought", 0, 100)
            if oversold >= overbought:
                raise ValueError("Ultimate Oscillator thresholds must satisfy oversold < overbought.")
            entry.update({"oversold": oversold, "overbought": overbought})
        if kind == "TSI" and entry["long"] <= entry["short"]:
            raise ValueError("TSI long smoothing period must exceed short smoothing period.")
        if kind == "ULTIMATE" and not entry["short"] < entry["medium"] < entry["long"]:
            raise ValueError("Ultimate Oscillator periods must satisfy short < medium < long.")
        if kind == "AWESOME" and entry["fast"] >= entry["slow"]:
            raise ValueError("Awesome Oscillator fast period must be less than slow period.")
        if kind == "KAMA" and entry["fast"] >= entry["slow"]:
            raise ValueError("KAMA fast smoothing period must be less than slow smoothing period.")
        if kind == "PSAR" and entry["step"] > entry["max_step"]:
            raise ValueError("PSAR step must not exceed max_step.")
        if kind == "RSI":
            oversold = _finite_number(item.get("oversold", 30), "RSI oversold", 0, 100)
            overbought = _finite_number(item.get("overbought", 70), "RSI overbought", 0, 100)
            if oversold >= overbought:
                raise ValueError("RSI thresholds must satisfy oversold < overbought.")
            entry.update({"oversold": oversold, "overbought": overbought})
        if kind == "MFI":
            oversold = _finite_number(item.get("oversold", 20), "MFI oversold", 0, 100)
            overbought = _finite_number(item.get("overbought", 80), "MFI overbought", 0, 100)
            if oversold >= overbought:
                raise ValueError("MFI thresholds must satisfy oversold < overbought.")
            entry.update({"oversold": oversold, "overbought": overbought})
        if (
            kind == "VOLUME_PROFILE"
            and entry["profile_mode"] == "FIXED_RANGE"
        ):
            if not entry["range_start"] or not entry["range_end"]:
                raise ValueError("Fixed-range volume profiles require range_start and range_end.")
            if pd.Timestamp(entry["range_start"]) >= pd.Timestamp(entry["range_end"]):
                raise ValueError("Volume profile range_start must be earlier than range_end.")
        if kind == "STRUCTURE_EVENTS" and entry["tolerance_type"] == "PERCENT" and entry["tolerance"] > 100:
            raise ValueError("STRUCTURE_EVENTS percentage tolerance must not exceed 100.")
        if kind == "BOLLINGER":
            entry["multiplier"] = _finite_number(item.get("multiplier", 2), "BOLLINGER multiplier", 0.1, 20)
        if kind in {"SUPERTREND", "CHANDELIER"}:
            entry["multiplier"] = _finite_number(
                item.get("multiplier", 3), f"{kind} multiplier", 0.1, 20
            )
        normalized.append(entry)
    return normalized


def _parameter_default(kind: str, name: str) -> float:
    return INDICATOR_DEFAULTS.get(kind, {}).get(name, 14)


def _base_indicator_label(config: dict[str, Any], component: str = "value") -> str:
    kind = config["type"]
    if kind in PRICE_ACTION_TYPES:
        return price_action_output_names(config)[0]
    period = config.get("period")
    source = config.get("price_source", "CLOSE")
    suffix = f" [{source}]" if source != "CLOSE" else ""
    if kind in {"EMA", "SMA", "WMA", "HMA", "DEMA", "TEMA", "VWMA"}:
        return f"{kind} {period}{suffix}"
    if kind in {"RSI", "ATR", "ADX", "AROON", "KAMA"}:
        return f"{kind} ({period}){suffix}"
    if kind in {"CCI", "ROC", "MOMENTUM", "WILLIAMS_R", "TRIX", "FISHER"}:
        names = {
            "WILLIAMS_R": "Williams %R",
            "MOMENTUM": "Momentum",
            "CCI": "CCI",
            "ROC": "ROC",
            "TRIX": "TRIX",
            "FISHER": "Fisher",
        }
        if kind == "TRIX":
            component_name = {"line": "TRIX", "signal": "TRIX Signal"}[component]
            return f"{component_name} ({period}, {config['signal']}){suffix}"
        if kind == "FISHER":
            component_name = {"line": "Fisher", "signal": "Fisher Signal", "normalized": "Fisher Normalized"}[component]
            return f"{component_name} ({period}){suffix}"
        return f"{names[kind]} ({period}){suffix}"
    if kind == "STOCH_RSI":
        base = f"Stochastic RSI ({config['rsi_period']}, {config['stoch_period']}, {config['k_smooth']}, {config['d_smooth']}, {config['k_smoothing']}/{config['d_smoothing']}){suffix}"
        return f"{base} { {'rsi': 'RSI', 'raw_k': 'Raw %K', 'k': '%K', 'd': '%D'}[component] }"
    if kind == "STOCH":
        base = f"Stochastic ({period}, {config['k_smooth']}, {config['d_smooth']}, {config['k_smoothing']}/{config['d_smoothing']}){suffix}"
        return f"{base} { {'raw_k': 'Raw %K', 'k': '%K', 'd': '%D'}[component] }"
    if kind == "TSI":
        name = {"line": "TSI", "signal": "TSI Signal"}[component]
        return f"{name} ({config['long']}, {config['short']}, {config['signal']}){suffix}"
    if kind == "ULTIMATE":
        if component.startswith("ratio_"):
            period_value = component[len("ratio_"):]
            return f"Ultimate BP/TR ({period_value}){suffix}"
        return f"Ultimate Oscillator ({config['short']}, {config['medium']}, {config['long']}){suffix}"
    if kind == "AWESOME":
        return f"Awesome Oscillator ({config['fast']}, {config['slow']}){suffix}"
    if kind == "SUPERTREND":
        return f"Supertrend ({period}, {config['multiplier']:g}){suffix}"
    if kind == "CHANDELIER":
        return f"Chandelier ({period}, {config['multiplier']:g}){suffix}"
    if kind == "PSAR":
        return f"Parabolic SAR ({config['step']:g}, {config['max_step']:g}){suffix}"
    if kind == "ICHIMOKU":
        return f"Ichimoku ({config['tenkan']}, {config['kijun']}, {config['senkou']}){suffix}"
    if kind == "BOLLINGER":
        name = {"upper": "Bollinger Upper", "middle": "Bollinger Middle", "lower": "Bollinger Lower"}[component]
        return f"{name} ({period}, {config['multiplier']:g}){suffix}"
    if kind == "MACD":
        name = {"line": "MACD Line", "signal": "MACD Signal", "histogram": "MACD Histogram"}[component]
        return f"{name} ({config['fast']}, {config['slow']}, {config['signal']}){suffix}"
    if kind == "VWAP":
        if component in {"upper_band", "lower_band"}:
            title = "Upper Band" if component == "upper_band" else "Lower Band"
            return f"VWAP {title} ({config['band_multiplier']:g}){suffix}"
        return f"VWAP{suffix}"
    if kind == "ANCHORED_VWAP":
        anchor = config.get("anchor_timestamp") or "anchor not set"
        return f"Anchored VWAP ({anchor}){suffix}"
    if kind == "OBV":
        return "OBV"
    if kind in {"MFI", "CMF", "VOLUME_ROC", "VOLUME_SMA", "VOLUME_EMA", "RVOL"}:
        names = {
            "MFI": "MFI",
            "CMF": "CMF",
            "VOLUME_ROC": "Volume ROC",
            "VOLUME_SMA": "Volume SMA",
            "VOLUME_EMA": "Volume EMA",
            "RVOL": "Relative Volume",
        }
        return f"{names[kind]} ({period})"
    if kind == "ADL":
        return "Accumulation/Distribution"
    if kind == "VOLUME_PROFILE":
        parameters = f"{config['profile_mode']}, {config['bin_size']:g}, {config['value_area_pct']:g}%"
        if config["profile_mode"] == "FIXED_RANGE":
            parameters += f", {config['range_start']}, {config['range_end']}"
        return f"Volume Profile {component.upper()} ({parameters})"
    if kind == "CVD":
        return "Cumulative Volume Delta"
    if kind == "BID_ASK_IMBALANCE":
        return f"Bid-Ask {component.replace('_', ' ').title()}"
    raise ValueError(f"No label defined for indicator type {kind}.")


def indicator_label(config: dict[str, Any], component: str = "value") -> str:
    label = _base_indicator_label(config, component)
    timeframe = config.get("timeframe")
    return f"{label} [{timeframe}]" if timeframe else label


def indicator_output_labels(config: dict[str, Any]) -> list[str]:
    kind = config["type"]
    if kind in PRICE_ACTION_TYPES:
        return price_action_output_names(config)
    if kind == "STOCH_RSI":
        return [indicator_label(config, name) for name in ("rsi", "raw_k", "k", "d")]
    if kind == "STOCH":
        return [indicator_label(config, name) for name in ("raw_k", "k", "d")]
    if kind == "TSI":
        return [indicator_label(config, name) for name in ("line", "signal")]
    if kind == "TRIX":
        return [indicator_label(config, name) for name in ("line", "signal")]
    if kind == "FISHER":
        return [indicator_label(config, name) for name in ("line", "signal", "normalized")]
    if kind == "ULTIMATE":
        return [indicator_label(config, name) for name in ("value", f"ratio_{config['short']}", f"ratio_{config['medium']}", f"ratio_{config['long']}")]
    if kind == "AWESOME":
        return [indicator_label(config)]
    if kind == "MACD":
        return [indicator_label(config, name) for name in ("line", "signal", "histogram")]
    if kind == "BOLLINGER":
        return [indicator_label(config, name) for name in ("upper", "middle", "lower")]
    if kind == "VWAP":
        return [
            indicator_label(config),
            indicator_label(config, "upper_band"),
            indicator_label(config, "lower_band"),
        ]
    if kind == "VOLUME_PROFILE":
        return [indicator_label(config, name) for name in ("poc", "vah", "val")]
    if kind == "BID_ASK_IMBALANCE":
        return [
            indicator_label(config, name)
            for name in ("bid_volume", "ask_volume", "imbalance", "ratio")
        ]
    if kind in {"ADX", "AROON"}:
        names = ("Plus DI", "Minus DI", "ADX") if kind == "ADX" else ("Up", "Down", "Oscillator")
        suffix = f" [{config['price_source']}]" if config.get("price_source", "CLOSE") != "CLOSE" else ""
        return [f"{kind} {name} ({config['period']}){suffix}" for name in names]
    if kind == "ICHIMOKU":
        return [f"{indicator_label(config)} {name}" for name in ("Tenkan", "Kijun", "Senkou A", "Senkou B", "Chikou")]
    if kind == "CHANDELIER":
        return [f"{indicator_label(config)} {name}" for name in ("Long", "Short", "Direction")]
    if kind == "SUPERTREND":
        return [
            indicator_label(config),
            f"{indicator_label(config)} Direction",
            f"{indicator_label(config)} Direction (Pine)",
        ]
    if kind == "PSAR":
        direction = "Direction"
        return [indicator_label(config), f"{indicator_label(config)} {direction}"]
    return [indicator_label(config)]


def indicator_column(label: str) -> str:
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9]+", "_", label.lower())).strip("_")


def indicator_aliases(config: dict[str, Any]) -> dict[str, str]:
    """Return labels accepted by the Algoverse evaluator for a configured indicator."""
    outputs = indicator_output_labels(config)
    if not outputs:
        return {}
    label = outputs[0]
    kind = config["type"]
    aliases = {
        label: label,
        indicator_output_labels({**config, "price_source": "CLOSE"})[0]: label,
    }
    period = config.get("period")
    if kind in {"EMA", "SMA", "VWMA"}:
        aliases[f"{kind} {period}"] = label
        if kind == "EMA":
            ema_names = {
                9: "EMA 9 (Fast)",
                20: "EMA 20 (Trend)",
                21: "EMA 21 (Slow)",
                50: "EMA 50 (Intermediate)",
                200: "EMA 200 (Long Term)",
            }
            if period in ema_names:
                aliases[ema_names[period]] = label
    elif kind in {"RSI", "ATR"}:
        aliases[f"{kind} ({period})"] = label
        aliases[kind] = label
    elif kind == "ADX" and len(outputs) >= 3:
        aliases[f"ADX ({period})"] = outputs[2]
    elif kind == "VWAP":
        aliases["VWAP"] = label
    elif kind == "SUPERTREND":
        aliases[f"Supertrend ({period}, {config['multiplier']:g})"] = label
    if kind == "SUPERTREND":
        direction_label = f"{label} Direction"
        aliases[direction_label] = direction_label
        aliases["Supertrend Direction"] = direction_label
        aliases[f"{label} Direction (Pine)"] = f"{label} Direction (Pine)"
        aliases["Supertrend Direction (Pine)"] = f"{label} Direction (Pine)"
    return aliases


def assert_open_time_index(frame: pd.DataFrame) -> None:
    """Require candle timestamps to be timezone-aware, unique, and open-time based."""
    if not isinstance(frame.index, pd.DatetimeIndex) or frame.index.tz is None:
        raise ValueError("Candle index must be a timezone-aware DatetimeIndex.")
    if frame.index.has_duplicates or not frame.index.is_monotonic_increasing:
        raise ValueError("Candle index must be strictly increasing and contain no duplicates.")
    convention = frame.attrs.get("candle_index_convention")
    if convention is not None and convention != "open_time":
        raise ValueError("Candle index must use open_time convention.")


def normalize_candle_index(
    frame: pd.DataFrame,
    *,
    convention: str,
    timeframe: str | None = None,
) -> pd.DataFrame:
    """Normalize documented close-time candle labels to the open-time contract."""
    if convention not in {"open_time", "close_time"}:
        raise ValueError("Candle index convention must be 'open_time' or 'close_time'.")
    if not isinstance(frame.index, pd.DatetimeIndex) or frame.index.tz is None:
        raise ValueError("Candle index must be a timezone-aware DatetimeIndex.")
    if frame.index.has_duplicates or not frame.index.is_monotonic_increasing:
        raise ValueError("Candle index must be strictly increasing and contain no duplicates.")
    result = frame.copy()
    if convention == "close_time":
        selected_timeframe = timeframe or frame.attrs.get("timeframe")
        if selected_timeframe not in INDICATOR_TIMEFRAMES:
            raise ValueError("A supported timeframe is required to normalize close-time candles.")
        result.index = result.index - pd.Timedelta(
            minutes=INDICATOR_TIMEFRAMES[selected_timeframe]
        )
    result.attrs = dict(frame.attrs)
    result.attrs["candle_index_convention"] = "open_time"
    assert_open_time_index(result)
    return result


def legacy_aliases() -> dict[str, str]:
    """Return normalized names explicitly accepted by the legacy strategy evaluator."""
    aliases: dict[str, str] = {}
    for config in normalize_indicator_settings(DEFAULT_INDICATORS):
        for alias, column in indicator_aliases(config).items():
            key = re.sub(r"[^a-z0-9]+", "", alias.casefold())
            if key:
                aliases[key] = column
    aliases["ema9"] = "EMA 9 (Fast)"
    return aliases


def _source(df: pd.DataFrame, name: str) -> pd.Series:
    open_, high, low, close = (pd.to_numeric(df[column], errors="coerce") for column in ("open", "high", "low", "close"))
    if name == "OPEN":
        return open_
    if name == "HIGH":
        return high
    if name == "LOW":
        return low
    if name == "HL2":
        return (high + low) / 2
    if name == "HLC3":
        return (high + low + close) / 3
    if name == "OHLC4":
        return (open_ + high + low + close) / 4
    return close


def _ema(
    values: pd.Series,
    period: int,
    initial_value: float | None = None,
) -> pd.Series:
    result = pd.Series(np.nan, index=values.index, dtype=float)
    valid = values.notna().to_numpy()
    data = values.to_numpy(dtype=float)
    alpha = 2.0 / (period + 1.0)
    start = 0
    while start < len(data):
        while start < len(data) and not valid[start]:
            start += 1
        end = start
        while end < len(data) and valid[end]:
            end += 1
        if initial_value is not None and start == 0:
            seed_idx = start
            ema_value = alpha * data[seed_idx] + (1 - alpha) * initial_value
            result.iloc[seed_idx] = ema_value
            for idx in range(seed_idx + 1, end):
                ema_value = alpha * data[idx] + (1 - alpha) * ema_value
                result.iloc[idx] = ema_value
        elif end - start >= period:
            seed_idx = start + period - 1
            ema_value = float(np.mean(data[start:seed_idx + 1]))
            result.iloc[seed_idx] = ema_value
            for idx in range(seed_idx + 1, end):
                ema_value = alpha * data[idx] + (1 - alpha) * ema_value
                result.iloc[idx] = ema_value
        start = end + 1
    return result


def _rma(
    values: pd.Series,
    period: int,
    initial_value: float | None = None,
) -> pd.Series:
    result = pd.Series(np.nan, index=values.index, dtype=float)
    data = values.to_numpy(dtype=float)
    valid = values.notna().to_numpy()
    start = 0
    while start < len(data):
        while start < len(data) and not valid[start]:
            start += 1
        end = start
        while end < len(data) and valid[end]:
            end += 1
        if initial_value is not None and start == 0:
            seed_idx = start
            rma_value = (initial_value * (period - 1) + data[seed_idx]) / period
            result.iloc[seed_idx] = rma_value
            for idx in range(seed_idx + 1, end):
                rma_value = (rma_value * (period - 1) + data[idx]) / period
                result.iloc[idx] = rma_value
        elif end - start >= period:
            seed_idx = start + period - 1
            rma_value = float(np.mean(data[start:seed_idx + 1]))
            result.iloc[seed_idx] = rma_value
            for idx in range(seed_idx + 1, end):
                rma_value = (rma_value * (period - 1) + data[idx]) / period
                result.iloc[idx] = rma_value
        start = end + 1
    return result


def _wma(values: pd.Series, period: int) -> pd.Series:
    weights = np.arange(1, period + 1, dtype=float)
    denominator = weights.sum()
    return values.rolling(period, min_periods=period).apply(
        lambda window: float(np.dot(window, weights) / denominator), raw=True
    )


def _smooth(values: pd.Series, period: int, method: str) -> pd.Series:
    if method == "EMA":
        return _ema(values, period)
    return values.rolling(period, min_periods=period).mean()


def _fisher(values: pd.Series, period: int) -> tuple[pd.Series, pd.Series]:
    rolling_low = values.rolling(period, min_periods=period).min()
    rolling_high = values.rolling(period, min_periods=period).max()
    normalized = pd.Series(np.nan, index=values.index, dtype=float)
    fisher = pd.Series(np.nan, index=values.index, dtype=float)
    raw = 2 * ((values - rolling_low) / (rolling_high - rolling_low).replace(0, np.nan) - 0.5)
    flat = rolling_high.eq(rolling_low) & rolling_high.notna()
    raw = raw.mask(flat, 0).clip(-0.999, 0.999)
    raw_values = raw.to_numpy(dtype=float)
    source_valid = raw.notna().to_numpy()
    normalized_values = normalized.to_numpy()
    fisher_values = fisher.to_numpy()
    prior_normalized = 0.0
    prior_fisher = 0.0
    for i, current in enumerate(raw_values):
        if not source_valid[i]:
            prior_normalized = 0.0
            prior_fisher = 0.0
            continue
        prior_normalized = float(np.clip(0.33 * current + 0.67 * prior_normalized, -0.999, 0.999))
        prior_fisher = 0.5 * np.log((1 + prior_normalized) / (1 - prior_normalized)) + 0.5 * prior_fisher
        normalized_values[i] = prior_normalized
        fisher_values[i] = prior_fisher
    return fisher, normalized


def _true_range(df: pd.DataFrame) -> pd.Series:
    high = pd.to_numeric(df["high"], errors="coerce")
    low = pd.to_numeric(df["low"], errors="coerce")
    close = pd.to_numeric(df["close"], errors="coerce")
    prior = close.shift(1)
    tr = pd.concat([(high - low), (high - prior).abs(), (low - prior).abs()], axis=1).max(axis=1)
    return tr.where(high.notna() & low.notna())


def _supertrend(df: pd.DataFrame, period: int, multiplier: float) -> tuple[pd.Series, pd.Series]:
    high = pd.to_numeric(df["high"], errors="coerce").to_numpy(dtype=float)
    low = pd.to_numeric(df["low"], errors="coerce").to_numpy(dtype=float)
    close = pd.to_numeric(df["close"], errors="coerce").to_numpy(dtype=float)
    hl2 = (high + low) / 2
    atr = _rma(_true_range(df), period).to_numpy(dtype=float)
    basic_upper = hl2 + multiplier * atr
    basic_lower = hl2 - multiplier * atr
    final_upper = np.full(len(df), np.nan, dtype=float)
    final_lower = np.full(len(df), np.nan, dtype=float)
    line = np.full(len(df), np.nan, dtype=float)
    direction = np.full(len(df), np.nan, dtype=float)
    for i in range(len(df)):
        if np.isnan(atr[i]) or np.isnan(close[i]):
            continue
        if i == 0 or np.isnan(final_upper[i - 1]):
            final_upper[i] = basic_upper[i]
            final_lower[i] = basic_lower[i]
            direction[i] = 1
            line[i] = final_lower[i]
            continue
        final_upper[i] = (
            basic_upper[i]
            if basic_upper[i] < final_upper[i - 1] or close[i - 1] > final_upper[i - 1]
            else final_upper[i - 1]
        )
        final_lower[i] = (
            basic_lower[i]
            if basic_lower[i] > final_lower[i - 1] or close[i - 1] < final_lower[i - 1]
            else final_lower[i - 1]
        )
        direction[i] = (
            -1 if close[i] <= final_lower[i] else 1
        ) if direction[i - 1] == 1 else (
            1 if close[i] >= final_upper[i] else -1
        )
        line[i] = final_lower[i] if direction[i] == 1 else final_upper[i]
    return pd.Series(line, index=df.index), pd.Series(direction, index=df.index)


def _adx(df: pd.DataFrame, period: int) -> tuple[pd.Series, pd.Series, pd.Series]:
    high = pd.to_numeric(df["high"], errors="coerce")
    low = pd.to_numeric(df["low"], errors="coerce")
    up = high.diff()
    down = -low.diff()
    plus_dm = up.where((up > down) & (up > 0), 0.0).where(up.notna())
    minus_dm = down.where((down > up) & (down > 0), 0.0).where(down.notna())
    tr = _true_range(df)
    smoothed_tr = _rma(tr, period)
    plus_di = 100 * _rma(plus_dm, period) / smoothed_tr.replace(0, np.nan)
    minus_di = 100 * _rma(minus_dm, period) / smoothed_tr.replace(0, np.nan)
    denominator = (plus_di + minus_di).replace(0, np.nan)
    dx = (100 * (plus_di - minus_di).abs() / denominator).where(denominator.notna())
    adx = _rma(dx, period)
    return plus_di, minus_di, adx


def _psar(df: pd.DataFrame, step: float, max_step: float) -> tuple[pd.Series, pd.Series]:
    high = pd.to_numeric(df["high"], errors="coerce").to_numpy(dtype=float)
    low = pd.to_numeric(df["low"], errors="coerce").to_numpy(dtype=float)
    close = pd.to_numeric(df["close"], errors="coerce").to_numpy(dtype=float)
    sar = np.full(len(df), np.nan, dtype=float)
    direction = np.full(len(df), np.nan, dtype=float)
    valid = np.isfinite(high) & np.isfinite(low) & np.isfinite(close)
    segment_start = None
    segments: list[tuple[int, int]] = []
    for i, is_valid in enumerate(valid):
        if is_valid and segment_start is None:
            segment_start = i
        elif not is_valid and segment_start is not None:
            segments.append((segment_start, i))
            segment_start = None
    if segment_start is not None:
        segments.append((segment_start, len(df)))

    for start, end in segments:
        if end - start < 2:
            continue
        bull = close[start + 1] >= close[start]
        sar[start + 1] = (
            min(low[start], low[start + 1])
            if bull
            else max(high[start], high[start + 1])
        )
        ep = max(high[start], high[start + 1]) if bull else min(low[start], low[start + 1])
        af = step
        direction[start + 1] = 1 if bull else -1
        for i in range(start + 2, end):
            candidate = sar[i - 1] + af * (ep - sar[i - 1])
            if bull:
                candidate = min(candidate, low[i - 1], low[i - 2])
                if low[i] < candidate:
                    candidate, bull, ep, af = ep, False, low[i], step
                elif high[i] > ep:
                    ep, af = high[i], min(max_step, af + step)
            else:
                candidate = max(candidate, high[i - 1], high[i - 2])
                if high[i] > candidate:
                    candidate, bull, ep, af = ep, True, high[i], step
                elif low[i] < ep:
                    ep, af = low[i], min(max_step, af + step)
            sar[i] = candidate
            direction[i] = 1 if bull else -1
    return pd.Series(sar, index=df.index), pd.Series(direction, index=df.index)


def _aroon(values_high: pd.Series, values_low: pd.Series, period: int) -> tuple[pd.Series, pd.Series, pd.Series]:
    def since_extreme(window: np.ndarray, maximum: bool) -> float:
        target: float = np.nanmax(window) if maximum else np.nanmin(window)
        positions = np.flatnonzero(window == target)
        bars_ago = len(window) - 1 - int(positions[-1])
        return 100 * (period - bars_ago) / period
    up = values_high.rolling(period + 1, min_periods=period + 1).apply(lambda x: since_extreme(x, True), raw=True)
    down = values_low.rolling(period + 1, min_periods=period + 1).apply(lambda x: since_extreme(x, False), raw=True)
    return up, down, up - down


def _kama(values: pd.Series, period: int, fast: int, slow: int) -> pd.Series:
    fast_sc = 2 / (fast + 1)
    slow_sc = 2 / (slow + 1)
    result = pd.Series(np.nan, index=values.index, dtype=float)
    data = values.to_numpy(dtype=float)
    valid = values.notna().to_numpy()
    start = 0
    while start < len(values):
        while start < len(values) and not valid[start]:
            start += 1
        end = start
        while end < len(values) and valid[end]:
            end += 1
        if end - start >= period:
            seed_idx = start + period - 1
            result.iloc[seed_idx] = data[seed_idx]
            for i in range(seed_idx + 1, end):
                volatility = float(np.abs(np.diff(data[i - period:i + 1])).sum())
                change = abs(data[i] - data[i - period])
                efficiency = change / volatility if volatility > 0 else 0.0
                smoothing = (efficiency * (fast_sc - slow_sc) + slow_sc) ** 2
                result.iloc[i] = result.iloc[i - 1] + smoothing * (data[i] - result.iloc[i - 1])
        start = end + 1
    return result


def _period_groups(index: pd.Index, mode: str) -> pd.Series:
    if not isinstance(index, pd.DatetimeIndex):
        return pd.Series("all", index=index)
    if mode in {"SESSION", "DAILY"}:
        labels = index.strftime("%Y-%m-%d")
    elif mode == "WEEKLY":
        labels = index.strftime("%G-%V")
    elif mode == "MONTHLY":
        labels = index.strftime("%Y-%m")
    else:
        labels = ["all"] * len(index)
    return pd.Series(labels, index=index)


def _timestamp_for_index(value: str, index: pd.DatetimeIndex) -> pd.Timestamp:
    timestamp = pd.Timestamp(value)
    if index.tz is None and timestamp.tz is not None:
        timestamp = timestamp.tz_localize(None)
    elif index.tz is not None and timestamp.tz is None:
        timestamp = timestamp.tz_localize(index.tz)
    elif index.tz is not None and timestamp.tz is not None:
        timestamp = timestamp.tz_convert(index.tz)
    return timestamp


def _relative_volume(volume: pd.Series, index: pd.Index, period: int) -> pd.Series:
    """Compare each bar only with completed prior bars at the same clock time."""
    baseline = pd.Series(np.nan, index=index, dtype=float)
    if not isinstance(index, pd.DatetimeIndex):
        prior_average = volume.shift(1).rolling(period, min_periods=period).mean()
        return volume / prior_average.replace(0, np.nan)

    slots = pd.Series(index.strftime("%H:%M:%S"), index=index)
    for positions in slots.groupby(slots, sort=False).groups.values():
        slot_volume = volume.loc[positions]
        prior_average = slot_volume.shift(1).rolling(period, min_periods=period).mean()
        baseline.loc[positions] = prior_average
    return volume / baseline.replace(0, np.nan)


def _volume_profile_levels(
    df: pd.DataFrame,
    item: dict[str, Any],
) -> tuple[pd.Series, pd.Series, pd.Series, dict[str, Any]]:
    index = df.index
    missing = pd.Series(np.nan, index=index, dtype=float)
    mode = item["profile_mode"]
    if mode == "VISIBLE_RANGE" or not isinstance(index, pd.DatetimeIndex):
        return missing.copy(), missing.copy(), missing.copy(), {}

    high = pd.to_numeric(df["high"], errors="coerce")
    low = pd.to_numeric(df["low"], errors="coerce")
    volume = pd.to_numeric(df.get("volume", pd.Series(np.nan, index=index)), errors="coerce")
    groups = _period_groups(index, mode)
    if mode == "FIXED_RANGE":
        start = _timestamp_for_index(item["range_start"], index)
        end = _timestamp_for_index(item["range_end"], index)
        groups[:] = "fixed"
    profiles: dict[str, dict[int, float]] = {}
    poc = missing.copy()
    vah = missing.copy()
    val = missing.copy()
    bin_size = item["bin_size"]
    target_fraction = item["value_area_pct"] / 100

    for position, timestamp in enumerate(index):
        if mode == "FIXED_RANGE" and timestamp < start:
            continue
        h, l, v = high.iloc[position], low.iloc[position], volume.iloc[position]
        group = str(groups.iloc[position])
        profile = profiles.setdefault(group, {})
        in_range = mode != "FIXED_RANGE" or timestamp <= end
        if in_range and np.isfinite(h) and np.isfinite(l) and np.isfinite(v) and v >= 0 and h >= l:
            if h == l:
                bin_index = int(np.floor(l / bin_size))
                profile[bin_index] = profile.get(bin_index, 0.0) + float(v)
            else:
                first_bin = int(np.floor(l / bin_size))
                last_bin = int(np.ceil(h / bin_size) - 1)
                for bin_index in range(first_bin, last_bin + 1):
                    overlap = max(
                        0.0,
                        min(h, (bin_index + 1) * bin_size) - max(l, bin_index * bin_size),
                    )
                    if overlap > 0:
                        profile[bin_index] = (
                            profile.get(bin_index, 0.0) + float(v) * overlap / (h - l)
                        )
        total = sum(profile.values())
        if total <= 0:
            continue

        poc_index = min(profile, key=lambda key: (-profile[key], key))
        low_index = high_index = poc_index
        included_volume = profile[poc_index]
        min_index, max_index = min(profile), max(profile)
        while included_volume < total * target_fraction and (
            low_index > min_index or high_index < max_index
        ):
            lower_volume = profile.get(low_index - 1, 0.0) if low_index > min_index else -1.0
            upper_volume = profile.get(high_index + 1, 0.0) if high_index < max_index else -1.0
            if lower_volume >= upper_volume:
                low_index -= 1
                included_volume += lower_volume
            else:
                high_index += 1
                included_volume += upper_volume

        poc.iloc[position] = (poc_index + 0.5) * bin_size
        vah.iloc[position] = (high_index + 1) * bin_size
        val.iloc[position] = low_index * bin_size
    latest_group = "fixed" if mode == "FIXED_RANGE" else str(groups.iloc[-1]) if len(groups) else ""
    latest_profile = profiles.get(latest_group, {})
    snapshot = {
        "bins": [
            {"price": (bin_index + 0.5) * bin_size, "volume": volume_at_price}
            for bin_index, volume_at_price in sorted(latest_profile.items())
        ],
        "poc": float(poc.iloc[-1]) if len(poc) and pd.notna(poc.iloc[-1]) else None,
        "vah": float(vah.iloc[-1]) if len(vah) and pd.notna(vah.iloc[-1]) else None,
        "val": float(val.iloc[-1]) if len(val) and pd.notna(val.iloc[-1]) else None,
        "bin_size": bin_size,
        "profile_mode": mode,
        "data_quality": "OHLCV_APPROXIMATION",
    }
    return poc, vah, val, snapshot


def _base_candle_minutes(df: pd.DataFrame) -> int:
    timeframe = df.attrs.get("timeframe")
    if timeframe in INDICATOR_TIMEFRAMES:
        return INDICATOR_TIMEFRAMES[timeframe]
    if not isinstance(df.index, pd.DatetimeIndex) or len(df.index) < 2:
        raise ValueError("A base timeframe or at least two candle timestamps is required.")
    differences = df.index.to_series().diff().dropna().dt.total_seconds() / 60
    positive = differences[differences > 0]
    if positive.empty:
        raise ValueError("Cannot infer the base candle timeframe.")
    return max(1, round(float(positive.median())))


def _resample_candles(df: pd.DataFrame, timeframe: str, base_minutes: int) -> pd.DataFrame:
    target_minutes = INDICATOR_TIMEFRAMES[timeframe]
    if target_minutes % base_minutes:
        raise ValueError("Higher timeframe must be a whole multiple of the base timeframe.")
    if not isinstance(df.index, pd.DatetimeIndex) or df.index.tz is None:
        raise ValueError("Higher-timeframe indicators require a timezone-aware candle index.")
    aggregation: dict[str, str] = {}
    for column in df.columns:
        if column == "indicator_volume_available":
            aggregation[column] = "all"
        elif column in {"open", "futures_open"}:
            aggregation[column] = "first"
        elif column in {"high", "futures_high"}:
            aggregation[column] = "max"
        elif column in {"low", "futures_low"}:
            aggregation[column] = "min"
        elif column in {"close", "futures_close"}:
            aggregation[column] = "last"
        elif "volume" in column:
            aggregation[column] = "sum"
        else:
            aggregation[column] = "last"
    if timeframe == "1d":
        result = df.groupby(df.index.normalize(), sort=True).agg(aggregation)
    else:
        rule = f"{target_minutes}min"
        resampler = df.resample(
            rule,
            origin=df.index[0],
            label="left",
            closed="left",
        )
        result = resampler.agg(aggregation)
        observed = resampler["close"].count()
        expected = target_minutes // base_minutes
        result = result.loc[observed.eq(expected)]
    result.attrs = dict(df.attrs)
    result.attrs["timeframe"] = timeframe
    result.attrs["candle_index_convention"] = "open_time"
    return result


def calculate_indicator_series(
    df: pd.DataFrame,
    settings: Any = None,
    include_defaults: bool = True,
    profile_snapshots: dict[str, dict[str, Any]] | None = None,
    *,
    _history: pd.DataFrame | None = None,
    _initial_state: dict[str, float] | None = None,
) -> dict[str, pd.Series]:
    requested_index = df.index
    requested_frame = df
    if _history is not None and not _history.empty:
        combined = pd.concat([_history, df])
        combined = combined.loc[~combined.index.duplicated(keep="last")].sort_index()
        combined.attrs = dict(df.attrs)
        df = combined
    configured = normalize_indicator_settings(settings)
    if include_defaults:
        configured = normalize_indicator_settings(DEFAULT_INDICATORS) + configured
    if not {"open", "high", "low", "close"} <= set(df.columns):
        raise ValueError("Indicator calculations require open, high, low, and close columns.")
    if df.index.has_duplicates or not df.index.is_monotonic_increasing:
        raise ValueError("Candle index must be strictly increasing and contain no duplicates.")
    if "indicator_volume" in df.columns:
        df = df.copy()
        df["volume"] = pd.to_numeric(df["indicator_volume"], errors="coerce")
        if "indicator_volume_available" in df.columns:
            available = df["indicator_volume_available"].fillna(False).astype(bool)
            df["volume"] = df["volume"].where(available)
            if "futures_volume" in df.columns:
                df["futures_volume"] = pd.to_numeric(
                    df["futures_volume"], errors="coerce"
                ).where(available)

    base_minutes = _base_candle_minutes(df) if any(
        item.get("timeframe") for item in configured
    ) else None
    higher_timeframe_settings: dict[str, list[dict[str, Any]]] = {}
    base_configured: list[dict[str, Any]] = []
    for item in configured:
        timeframe = item.get("timeframe")
        if (
            timeframe
            and base_minutes is not None
            and INDICATOR_TIMEFRAMES[timeframe] > base_minutes
        ):
            higher_timeframe_settings.setdefault(timeframe, []).append(item)
        else:
            base_configured.append(item)
    configured = base_configured

    output: dict[str, pd.Series] = {}
    close = pd.to_numeric(df["close"], errors="coerce")
    volume = pd.to_numeric(df.get("volume", pd.Series(np.nan, index=df.index)), errors="coerce")
    volume = volume.where(volume >= 0)
    futures_columns = {
        f"futures_{column}" for column in ("open", "high", "low", "close", "volume")
    }
    for item in configured:
        if not item["enabled"]:
            continue
        kind = item["type"]
        period = item.get("period", 14)
        source = _source(df, item["price_source"])
        if kind in PRICE_ACTION_TYPES:
            output.update(price_action_outputs(df, item))
        elif kind in {"EMA", "DEMA", "TEMA"}:
            first = _ema(source, period)
            value = first if kind == "EMA" else 2 * first - _ema(first, period)
            if kind == "TEMA":
                second = _ema(first, period)
                value = 3 * first - 3 * second + _ema(second, period)
            if _initial_state is not None:
                incremental_source = _source(requested_frame, item["price_source"])
                first_seed = _initial_state.get(f"{item['id']}:ema")
                second_seed = _initial_state.get(f"{item['id']}:ema_second")
                third_seed = _initial_state.get(f"{item['id']}:ema_third")
                has_seeds = first_seed is not None and (
                    kind == "EMA"
                    or second_seed is not None
                    and (kind != "TEMA" or third_seed is not None)
                )
                if has_seeds:
                    incremental_first = _ema(incremental_source, period, first_seed)
                    if kind == "EMA":
                        incremental_value = incremental_first
                    elif kind == "DEMA":
                        incremental_second = _ema(incremental_first, period, second_seed)
                        incremental_value = 2 * incremental_first - incremental_second
                    else:
                        incremental_second = _ema(incremental_first, period, second_seed)
                        incremental_third = _ema(incremental_second, period, third_seed)
                        incremental_value = (
                            3 * incremental_first
                            - 3 * incremental_second
                            + incremental_third
                        )
                    value.loc[requested_index] = incremental_value
            output[indicator_label(item)] = value
        elif kind == "SMA":
            output[indicator_label(item)] = source.rolling(period, min_periods=period).mean()
        elif kind in {"WMA", "HMA"}:
            value = _wma(source, period)
            if kind == "HMA":
                half = max(1, period // 2)
                root = max(1, int(np.sqrt(period)))
                value = _wma(2 * _wma(source, half) - _wma(source, period), root)
            output[indicator_label(item)] = value
        elif kind == "VWMA":
            denominator = volume.rolling(period, min_periods=period).sum()
            output[indicator_label(item)] = (
                source.mul(volume).rolling(period, min_periods=period).sum() / denominator.replace(0, np.nan)
            )
        elif kind == "RSI":
            delta = source.diff()
            gain = _rma(delta.clip(lower=0), period)
            loss = _rma((-delta).clip(lower=0), period)
            rs = gain / loss.replace(0, np.nan)
            value = 100 - 100 / (1 + rs)
            value = value.mask((loss == 0) & (gain > 0), 100)
            value = value.mask((gain == 0) & (loss > 0), 0)
            value = value.mask((loss == 0) & (gain == 0), 50)
            if _initial_state is not None and all(
                _initial_state.get(f"{item['id']}:{name}") is not None
                for name in ("rsi_gain", "rsi_loss", "previous_close")
            ) and np.isfinite(_initial_state[f"{item['id']}:previous_close"]):
                incremental_source = _source(requested_frame, item["price_source"])
                incremental_delta = incremental_source.diff()
                previous_close = _initial_state.get(f"{item['id']}:previous_close")
                if len(incremental_delta) and previous_close is not None:
                    incremental_delta.iloc[0] = incremental_source.iloc[0] - previous_close
                incremental_gain = _rma(
                    incremental_delta.clip(lower=0),
                    period,
                    _initial_state.get(f"{item['id']}:rsi_gain"),
                )
                incremental_loss = _rma(
                    (-incremental_delta).clip(lower=0),
                    period,
                    _initial_state.get(f"{item['id']}:rsi_loss"),
                )
                incremental_relative = incremental_gain / incremental_loss.replace(0, np.nan)
                incremental_value = 100 - 100 / (1 + incremental_relative)
                incremental_value = incremental_value.mask(
                    (incremental_loss == 0) & (incremental_gain > 0),
                    100,
                )
                incremental_value = incremental_value.mask(
                    (incremental_gain == 0) & (incremental_loss > 0),
                    0,
                )
                incremental_value = incremental_value.mask(
                    (incremental_loss == 0) & (incremental_gain == 0),
                    50,
                )
                value.loc[requested_index] = incremental_value
            output[indicator_label(item)] = value
        elif kind == "ATR":
            value = _rma(_true_range(df), period)
            if _initial_state is not None and all(
                _initial_state.get(f"{item['id']}:{name}") is not None
                for name in ("atr", "previous_close")
            ) and np.isfinite(_initial_state[f"{item['id']}:previous_close"]):
                incremental_true_range = _true_range(requested_frame)
                previous_close = _initial_state.get(f"{item['id']}:previous_close")
                if len(incremental_true_range) and previous_close is not None:
                    first = requested_frame.iloc[0]
                    first_high = float(first["high"])
                    first_low = float(first["low"])
                    incremental_true_range.iloc[0] = max(
                        first_high - first_low,
                        abs(first_high - previous_close),
                        abs(first_low - previous_close),
                    )
                incremental_value = _rma(
                    incremental_true_range,
                    period,
                    _initial_state.get(f"{item['id']}:atr"),
                )
                value.loc[requested_index] = incremental_value
            output[indicator_label(item)] = value
        elif kind == "SUPERTREND":
            line, direction = _supertrend(df, period, item["multiplier"])
            output[indicator_label(item)] = line
            output[f"{indicator_label(item)} Direction"] = direction
            output[f"{indicator_label(item)} Direction (Pine)"] = -direction
        elif kind == "MACD":
            fast = _ema(source, item["fast"])
            slow = _ema(source, item["slow"])
            line = fast - slow
            signal = _ema(line, item["signal"])
            if _initial_state is not None and all(
                _initial_state.get(f"{item['id']}:{name}") is not None
                for name in ("macd_fast", "macd_slow", "macd_signal")
            ):
                incremental_source = _source(requested_frame, item["price_source"])
                incremental_fast = _ema(
                    incremental_source,
                    item["fast"],
                    _initial_state.get(f"{item['id']}:macd_fast"),
                )
                incremental_slow = _ema(
                    incremental_source,
                    item["slow"],
                    _initial_state.get(f"{item['id']}:macd_slow"),
                )
                incremental_line = incremental_fast - incremental_slow
                incremental_signal = _ema(
                    incremental_line,
                    item["signal"],
                    _initial_state.get(f"{item['id']}:macd_signal"),
                )
                line.loc[requested_index] = incremental_line
                signal.loc[requested_index] = incremental_signal
            output[indicator_label(item, "line")] = line
            output[indicator_label(item, "signal")] = signal
            output[indicator_label(item, "histogram")] = line - signal
        elif kind == "STOCH_RSI":
            delta = source.diff()
            average_gain = _rma(delta.clip(lower=0), item["rsi_period"])
            average_loss = _rma((-delta).clip(lower=0), item["rsi_period"])
            relative_strength = average_gain / average_loss.replace(0, np.nan)
            rsi = (100 - 100 / (1 + relative_strength))
            rsi = rsi.mask((average_loss == 0) & (average_gain > 0), 100)
            rsi = rsi.mask((average_gain == 0) & (average_loss > 0), 0)
            rsi_low = rsi.rolling(item["stoch_period"], min_periods=item["stoch_period"]).min()
            rsi_high = rsi.rolling(item["stoch_period"], min_periods=item["stoch_period"]).max()
            raw_k = (100 * (rsi - rsi_low) / (rsi_high - rsi_low).replace(0, np.nan))
            k = _smooth(raw_k, item["k_smooth"], item["k_smoothing"])
            d = _smooth(k, item["d_smooth"], item["d_smoothing"])
            for component, values in (("rsi", rsi), ("raw_k", raw_k), ("k", k), ("d", d)):
                output[indicator_label(item, component)] = values
        elif kind == "STOCH":
            high = pd.to_numeric(df["high"], errors="coerce")
            low = pd.to_numeric(df["low"], errors="coerce")
            lowest = low.rolling(period, min_periods=period).min()
            highest = high.rolling(period, min_periods=period).max()
            raw_k = 100 * (source - lowest) / (highest - lowest).replace(0, np.nan)
            k = _smooth(raw_k, item["k_smooth"], item["k_smoothing"])
            d = _smooth(k, item["d_smooth"], item["d_smoothing"])
            for component, values in (("raw_k", raw_k), ("k", k), ("d", d)):
                output[indicator_label(item, component)] = values
        elif kind == "CCI":
            typical = source
            average = typical.rolling(period, min_periods=period).mean()
            mean_deviation = typical.rolling(period, min_periods=period).apply(
                lambda window: float(np.mean(np.abs(window - np.mean(window)))),
                raw=True,
            )
            output[indicator_label(item)] = (typical - average) / (0.015 * mean_deviation).replace(0, np.nan)
        elif kind == "WILLIAMS_R":
            high = pd.to_numeric(df["high"], errors="coerce")
            low = pd.to_numeric(df["low"], errors="coerce")
            highest = high.rolling(period, min_periods=period).max()
            lowest = low.rolling(period, min_periods=period).min()
            output[indicator_label(item)] = -100 * (highest - source) / (highest - lowest).replace(0, np.nan)
        elif kind == "ROC":
            prior = source.shift(period)
            output[indicator_label(item)] = 100 * (source / prior.replace(0, np.nan) - 1)
        elif kind == "MOMENTUM":
            output[indicator_label(item)] = source - source.shift(period)
        elif kind == "TSI":
            momentum = source.diff()
            double_smoothed_momentum = _ema(_ema(momentum, item["long"]), item["short"])
            double_smoothed_absolute = _ema(_ema(momentum.abs(), item["long"]), item["short"])
            line = 100 * double_smoothed_momentum / double_smoothed_absolute.replace(0, np.nan)
            signal = _ema(line, item["signal"])
            output[indicator_label(item, "line")] = line
            output[indicator_label(item, "signal")] = signal
        elif kind == "ULTIMATE":
            high = pd.to_numeric(df["high"], errors="coerce")
            low = pd.to_numeric(df["low"], errors="coerce")
            prior_source = source.shift(1)
            if len(prior_source):
                prior_source.iloc[0] = source.iloc[0]
            buying_pressure = source - pd.concat([low, prior_source], axis=1).min(axis=1)
            true_range = (
                pd.concat([high, prior_source], axis=1).max(axis=1)
                - pd.concat([low, prior_source], axis=1).min(axis=1)
            ).where(high.notna() & low.notna() & source.notna() & prior_source.notna())
            ratios: list[pd.Series] = []
            for length in (item["short"], item["medium"], item["long"]):
                sum_bp = buying_pressure.rolling(length, min_periods=length).sum()
                sum_tr = true_range.rolling(length, min_periods=length).sum()
                ratio = sum_bp / sum_tr.replace(0, np.nan)
                ratios.append(ratio)
                output[indicator_label(item, f"ratio_{length}")] = ratio
            ultimate = 100 * (4 * ratios[0] + 2 * ratios[1] + ratios[2]) / 7
            output[indicator_label(item)] = ultimate
        elif kind == "AWESOME":
            value = (
                source.rolling(item["fast"], min_periods=item["fast"]).mean()
                - source.rolling(item["slow"], min_periods=item["slow"]).mean()
            )
            output[indicator_label(item)] = value
        elif kind == "TRIX":
            triple_ema = _ema(_ema(_ema(source, period), period), period)
            trix = 100 * (triple_ema / triple_ema.shift(1).replace(0, np.nan) - 1)
            signal = _ema(trix, item["signal"])
            output[indicator_label(item, "line")] = trix
            output[indicator_label(item, "signal")] = signal
        elif kind == "FISHER":
            line, normalized = _fisher(source, period)
            output[indicator_label(item, "line")] = line
            output[indicator_label(item, "signal")] = line.shift(1)
            output[indicator_label(item, "normalized")] = normalized
        elif kind == "BOLLINGER":
            middle = source.rolling(period, min_periods=period).mean()
            deviation = source.rolling(period, min_periods=period).std(ddof=0)
            output[indicator_label(item, "upper")] = middle + item["multiplier"] * deviation
            output[indicator_label(item, "middle")] = middle
            output[indicator_label(item, "lower")] = middle - item["multiplier"] * deviation
        elif kind == "VWAP":
            groups = _period_groups(df.index, item["reset"])
            vwap_source = source
            vwap_volume = volume
            if futures_columns.issubset(df.columns):
                futures_frame = pd.DataFrame(
                    {
                        column: df[f"futures_{column}"]
                        for column in ("open", "high", "low", "close")
                    },
                    index=df.index,
                )
                vwap_source = _source(futures_frame, item["price_source"])
                vwap_volume = pd.to_numeric(df["futures_volume"], errors="coerce")
            elif df.attrs.get("vwap_requires_futures"):
                vwap_source = pd.Series(np.nan, index=df.index, dtype=float)
                vwap_volume = pd.Series(np.nan, index=df.index, dtype=float)
            valid = vwap_source.notna() & vwap_volume.notna() & vwap_volume.ge(0)
            valid_volume = vwap_volume.where(valid, 0.0)
            price_volume = vwap_source.mul(valid_volume).where(valid, 0.0)
            squared_price_volume = vwap_source.pow(2).mul(valid_volume).where(valid, 0.0)
            cumulative_volume = valid_volume.groupby(groups).cumsum()
            cumulative_pv = price_volume.groupby(groups).cumsum()
            cumulative_p2v = squared_price_volume.groupby(groups).cumsum()
            value = (cumulative_pv / cumulative_volume.replace(0, np.nan)).where(valid)
            variance = (
                cumulative_p2v / cumulative_volume.replace(0, np.nan) - value.pow(2)
            ).clip(lower=0)
            deviation = np.sqrt(variance)
            output[indicator_label(item)] = value
            output[indicator_label(item, "upper_band")] = value + item["band_multiplier"] * deviation
            output[indicator_label(item, "lower_band")] = value - item["band_multiplier"] * deviation
        elif kind == "ANCHORED_VWAP":
            value = pd.Series(np.nan, index=df.index, dtype=float)
            if item["anchor_timestamp"] and isinstance(df.index, pd.DatetimeIndex):
                anchor = _timestamp_for_index(item["anchor_timestamp"], df.index)
                anchored_source = source
                anchored_volume = volume
                if futures_columns.issubset(df.columns):
                    futures_frame = pd.DataFrame(
                        {
                            column: df[f"futures_{column}"]
                            for column in ("open", "high", "low", "close")
                        },
                        index=df.index,
                    )
                    anchored_source = _source(futures_frame, item["price_source"])
                    anchored_volume = pd.to_numeric(
                        df["futures_volume"], errors="coerce"
                    )
                elif df.attrs.get("vwap_requires_futures"):
                    anchored_source = pd.Series(np.nan, index=df.index, dtype=float)
                    anchored_volume = pd.Series(np.nan, index=df.index, dtype=float)
                valid = (
                    anchored_source.notna()
                    & anchored_volume.notna()
                    & anchored_volume.ge(0)
                )
                after_anchor = pd.Series(df.index >= anchor, index=df.index)
                valid = valid & after_anchor
                valid_volume = anchored_volume.where(valid, 0.0)
                cumulative_volume = valid_volume.cumsum()
                cumulative_pv = (
                    anchored_source.mul(valid_volume).where(valid, 0.0).cumsum()
                )
                value = (cumulative_pv / cumulative_volume.replace(0, np.nan)).where(valid)
            output[indicator_label(item)] = value
        elif kind == "OBV":
            values = np.full(len(df), np.nan, dtype=float)
            state = 0.0
            previous_close = np.nan
            close_values = close.to_numpy(dtype=float)
            volume_values = volume.to_numpy(dtype=float)
            for i in range(len(df)):
                current_close = close_values[i]
                current_volume = volume_values[i]
                if not np.isfinite(current_close):
                    continue
                if np.isfinite(current_volume) and current_volume >= 0 and np.isfinite(previous_close):
                    if current_close > previous_close:
                        state += current_volume
                    elif current_close < previous_close:
                        state -= current_volume
                if np.isfinite(current_volume) and current_volume >= 0:
                    values[i] = state
                previous_close = current_close
            output[indicator_label(item)] = pd.Series(values, index=df.index)
        elif kind == "MFI":
            high = pd.to_numeric(df["high"], errors="coerce")
            low = pd.to_numeric(df["low"], errors="coerce")
            raw_flow = source * volume
            change = source.diff()
            valid = source.notna() & volume.notna() & volume.ge(0)
            positive = raw_flow.where(change > 0, 0.0).where(valid & change.notna())
            negative = raw_flow.where(change < 0, 0.0).where(valid & change.notna())
            positive_sum = positive.rolling(period, min_periods=period).sum()
            negative_sum = negative.rolling(period, min_periods=period).sum()
            ratio = positive_sum / negative_sum.replace(0, np.nan)
            value = 100 - 100 / (1 + ratio)
            value = value.mask((negative_sum == 0) & (positive_sum > 0), 100)
            value = value.mask((positive_sum == 0) & (negative_sum > 0), 0)
            output[indicator_label(item)] = value
        elif kind == "CMF":
            high = pd.to_numeric(df["high"], errors="coerce")
            low = pd.to_numeric(df["low"], errors="coerce")
            candle_range = high - low
            money_flow_multiplier = (
                (2 * close - high - low) / candle_range.replace(0, np.nan)
            ).where(high.notna() & low.notna() & close.notna())
            money_flow_multiplier = money_flow_multiplier.mask(candle_range.eq(0), 0.0)
            flow_volume = money_flow_multiplier * volume
            numerator = flow_volume.rolling(period, min_periods=period).sum()
            denominator = volume.rolling(period, min_periods=period).sum()
            output[indicator_label(item)] = numerator / denominator.replace(0, np.nan)
        elif kind == "ADL":
            high = pd.to_numeric(df["high"], errors="coerce")
            low = pd.to_numeric(df["low"], errors="coerce")
            multiplier = (
                (2 * close - high - low) / (high - low).replace(0, np.nan)
            ).fillna(0.0)
            valid = high.notna() & low.notna() & close.notna() & volume.notna() & volume.ge(0)
            flow = (multiplier * volume).where(valid, 0.0)
            output[indicator_label(item)] = flow.cumsum().where(valid)
        elif kind == "VOLUME_ROC":
            previous_volume = volume.shift(period)
            output[indicator_label(item)] = 100 * (
                volume / previous_volume.replace(0, np.nan) - 1
            )
        elif kind == "VOLUME_SMA":
            output[indicator_label(item)] = volume.rolling(period, min_periods=period).mean()
        elif kind == "VOLUME_EMA":
            output[indicator_label(item)] = _ema(volume, period)
        elif kind == "RVOL":
            output[indicator_label(item)] = _relative_volume(volume, df.index, period)
        elif kind == "VOLUME_PROFILE":
            poc, vah, val, snapshot = _volume_profile_levels(df, item)
            if profile_snapshots is not None:
                profile_snapshots[item["id"]] = snapshot
            for component, values in (("poc", poc), ("vah", vah), ("val", val)):
                output[indicator_label(item, component)] = values
        elif kind == "CVD":
            output[indicator_label(item)] = pd.Series(np.nan, index=df.index, dtype=float)
        elif kind == "BID_ASK_IMBALANCE":
            for component in ("bid_volume", "ask_volume", "imbalance", "ratio"):
                output[indicator_label(item, component)] = pd.Series(np.nan, index=df.index, dtype=float)
        elif kind == "ICHIMOKU":
            high = pd.to_numeric(df["high"], errors="coerce")
            low = pd.to_numeric(df["low"], errors="coerce")
            tenkan = (high.rolling(item["tenkan"], min_periods=item["tenkan"]).max()
                      + low.rolling(item["tenkan"], min_periods=item["tenkan"]).min()) / 2
            kijun = (high.rolling(item["kijun"], min_periods=item["kijun"]).max()
                     + low.rolling(item["kijun"], min_periods=item["kijun"]).min()) / 2
            senkou_a = ((tenkan + kijun) / 2).shift(item["displacement"])
            senkou_b = (high.rolling(item["senkou"], min_periods=item["senkou"]).max()
                        + low.rolling(item["senkou"], min_periods=item["senkou"]).min()) / 2
            senkou_b = senkou_b.shift(item["displacement"])
            chikou = source.shift(-item["displacement"])
            for name, values in zip(("Tenkan", "Kijun", "Senkou A", "Senkou B", "Chikou"), (tenkan, kijun, senkou_a, senkou_b, chikou)):
                output[f"{indicator_label(item)} {name}"] = values
        elif kind == "PSAR":
            value, direction = _psar(df, item["step"], item["max_step"])
            output[indicator_label(item)] = value
            output[f"{indicator_label(item)} Direction"] = direction
        elif kind == "AROON":
            up, down, oscillator = _aroon(pd.to_numeric(df["high"], errors="coerce"), pd.to_numeric(df["low"], errors="coerce"), period)
            suffix = f" [{item['price_source']}]" if item["price_source"] != "CLOSE" else ""
            for name, values in zip(("Up", "Down", "Oscillator"), (up, down, oscillator)):
                output[f"{kind} {name} ({period}){suffix}"] = values
        elif kind == "ADX":
            plus_di, minus_di, adx = _adx(df, period)
            suffix = f" [{item['price_source']}]" if item["price_source"] != "CLOSE" else ""
            for name, values in (("Plus DI", plus_di), ("Minus DI", minus_di), ("ADX", adx)):
                output[f"ADX {name} ({period}){suffix}"] = values
        elif kind == "CHANDELIER":
            high = pd.to_numeric(df["high"], errors="coerce")
            low = pd.to_numeric(df["low"], errors="coerce")
            atr = _rma(_true_range(df), period)
            long_exit = high.rolling(period, min_periods=period).max() - item["multiplier"] * atr
            short_exit = low.rolling(period, min_periods=period).min() + item["multiplier"] * atr
            direction_values = np.full(len(df), np.nan, dtype=float)
            current_direction = np.nan
            close_values = close.to_numpy(dtype=float)
            long_values = long_exit.to_numpy(dtype=float)
            short_values = short_exit.to_numpy(dtype=float)
            for i in range(len(df)):
                if (
                    np.isnan(close_values[i])
                    or np.isnan(long_values[i])
                    or np.isnan(short_values[i])
                ):
                    current_direction = np.nan
                    continue
                if close_values[i] > long_values[i]:
                    current_direction = 1
                elif close_values[i] < short_values[i]:
                    current_direction = -1
                direction_values[i] = current_direction
            direction = pd.Series(direction_values, index=df.index)
            label = indicator_label(item)
            output[f"{label} Long"] = long_exit
            output[f"{label} Short"] = short_exit
            output[f"{label} Direction"] = direction
        elif kind == "KAMA":
            output[indicator_label(item)] = _kama(source, period, item["fast"], item["slow"])

    bases = list(output.items())
    for name, values in bases:
        if name.endswith((" Direction", " Bullish", " Bearish")):
            continue
        output[f"{name} Slope"] = values.diff()
        prior = values.shift(1)
        output[f"{name} Change %"] = (values.sub(prior) / prior.abs().replace(0, np.nan)) * 100
        output[f"{name} Rising"] = (values > prior).where(values.notna() & prior.notna()).astype(float)
        output[f"{name} Falling"] = (values < prior).where(values.notna() & prior.notna()).astype(float)
    for name, values in bases:
        if name.endswith(" Direction"):
            output[f"{name[:-10]} Bullish"] = values.eq(1).where(values.notna()).astype(float)
            output[f"{name[:-10]} Bearish"] = values.eq(-1).where(values.notna()).astype(float)
    adx_settings = [item for item in configured if item["type"] == "ADX" and item["enabled"]]
    for item in adx_settings:
        suffix = f" [{item['price_source']}]" if item["price_source"] != "CLOSE" else ""
        plus = output.get(f"ADX Plus DI ({item['period']}){suffix}")
        minus = output.get(f"ADX Minus DI ({item['period']}){suffix}")
        if plus is not None and minus is not None:
            output[f"ADX Direction ({item['period']}){suffix}"] = (plus > minus).where(plus.notna() & minus.notna()).astype(float)
    ichimoku_settings = [item for item in configured if item["type"] == "ICHIMOKU" and item["enabled"]]
    for item in ichimoku_settings:
        label = indicator_label(item)
        span_a, span_b = output.get(f"{label} Senkou A"), output.get(f"{label} Senkou B")
        if span_a is not None and span_b is not None:
            cloud_top = pd.concat([span_a, span_b], axis=1).max(axis=1)
            cloud_bottom = pd.concat([span_a, span_b], axis=1).min(axis=1)
            output[f"{label} Direction"] = pd.Series(
                np.where(close > cloud_top, 1, np.where(close < cloud_bottom, -1, 0)),
                index=df.index,
            ).where(cloud_top.notna() & cloud_bottom.notna())
    for name, values in list(output.items()):
        if name.endswith(" Direction"):
            output[f"{name[:-10]} Bullish"] = values.eq(1).where(values.notna()).astype(float)
            output[f"{name[:-10]} Bearish"] = values.eq(-1).where(values.notna()).astype(float)

    for timeframe, settings_for_timeframe in higher_timeframe_settings.items():
        assert base_minutes is not None
        higher_frame = _resample_candles(df, timeframe, base_minutes)
        higher_settings = [
            {key: value for key, value in item.items() if key != "timeframe"}
            for item in settings_for_timeframe
        ]
        higher_values = calculate_indicator_series(
            higher_frame,
            higher_settings,
            include_defaults=False,
            profile_snapshots=profile_snapshots,
        )
        if timeframe == "1d":
            close_index_values = []
            for day in higher_frame.index:
                day_positions = np.flatnonzero(df.index.normalize() == day)
                if len(day_positions) == 0:
                    close_index_values.append(pd.NaT)
                    continue
                last_position = int(day_positions[-1])
                close_position = last_position + 1
                close_index_values.append(
                    df.index[close_position]
                    if close_position < len(df.index)
                    else pd.NaT
                )
            close_index = pd.DatetimeIndex(close_index_values)
        else:
            close_index = higher_frame.index + pd.Timedelta(
                minutes=INDICATOR_TIMEFRAMES[timeframe]
            )
        for name, values in higher_values.items():
            aligned = values.copy()
            aligned.index = close_index
            aligned = aligned.loc[~aligned.index.isna()]
            output[f"{name} [{timeframe}]"] = aligned.reindex(df.index)
    return {
        name: values.reindex(requested_index)
        for name, values in output.items()
    }


def indicator_registry() -> dict[str, dict[str, Any]]:
    """Return registry metadata for API/UI consumers."""
    data_requirements = {
        "VWAP": {
            "status": "available",
            "source": "OHLCV",
            "note": "Candle typical-price approximation; not trade-by-trade VWAP.",
        },
        "ANCHORED_VWAP": {
            "status": "available",
            "source": "OHLCV",
            "note": "Candle typical-price approximation; set an anchor timestamp.",
        },
        "VOLUME_PROFILE": {
            "status": "approximate",
            "source": "OHLCV",
            "note": "Uniformly allocates each candle's volume across its high-low range.",
        },
        "CVD": {
            "status": "unsupported",
            "source": "TRADE_DATA_REQUIRED",
            "note": "Requires time-stamped trades with actual aggressor-side classification.",
        },
        "BID_ASK_IMBALANCE": {
            "status": "live_only",
            "source": "UPSTOX_ORDER_BOOK",
            "note": "Market Terminal fetches current Upstox quote depth when available; historical OHLCV/backtest values are unsupported.",
        },
        "PIVOT_POINTS": {
            "status": "available",
            "source": "OHLCV",
            "note": "Uses the prior completed exchange-local daily candle group; current-day levels do not use partial daily OHLC.",
        },
        "CPR": {
            "status": "available",
            "source": "OHLCV",
            "note": "BC and TC retain their formula identities; Top and Bottom are normalized for display.",
        },
        "OPENING_RANGE": {
            "status": "available",
            "source": "OHLCV",
            "note": "Range levels become available only after the configured exchange-local opening interval has completed.",
        },
        "SWING_STRUCTURE": {
            "status": "available",
            "source": "OHLCV",
            "note": "Swing/fractal points are timestamped on the bar that completes right-side confirmation; ZigZag exposes confirmed reversals only.",
        },
        "FAIR_VALUE_GAP": {
            "status": "available",
            "source": "OHLCV",
            "note": "Three-candle gap rule; zone fill and invalidation are tracked from later candles.",
        },
        "ORDER_BLOCKS": {
            "status": "rule_based",
            "source": "OHLCV",
            "note": "Interpretive rule: last opposite candle before a confirmed swing break with configured ATR displacement; not a universal definition.",
        },
        "SUPPLY_DEMAND": {
            "status": "rule_based",
            "source": "OHLCV",
            "note": "Interpretive rule: configured base followed by directional displacement of the configured ATR multiple; not a universal definition.",
        },
    }
    return {
        kind: {
            **metadata,
            "defaults": {
                "price_source": INDICATOR_DEFAULTS[kind].get(
                    "price_source", "HLC3" if kind == "VWAP" else "CLOSE"
                ),
                **INDICATOR_DEFAULTS[kind],
            },
            "validation_rules": list(VALIDATION_RULES.get(kind, [])),
            "price_sources": sorted(PRICE_SOURCES),
            **data_requirements.get(kind, {
                "status": "available",
                "source": "OHLCV",
                "note": "Calculated from the candle fields supplied by the selected provider.",
            }),
        }
        for kind, metadata in PARAMETER_SCHEMAS.items()
    }


def indicator_data_status(
    settings: Any = None,
    volume_source: str | None = None,
    volume_warning: str | None = None,
) -> list[dict[str, str]]:
    """Describe the provenance and support status for the enabled configurations."""
    configured = normalize_indicator_settings(settings)
    volume_dependent_types = {
        "VWAP", "ANCHORED_VWAP", "VWMA", "OBV", "MFI", "CMF", "ADL",
        "VOLUME_ROC", "VOLUME_SMA", "VOLUME_EMA", "RVOL", "VOLUME_PROFILE",
    }
    statuses = []
    for item in configured:
        if not item["enabled"]:
            continue
        kind = item["type"]
        if kind == "CVD":
            status, source, note = (
                "unsupported",
                "OHLCV",
                "No trade prints with aggressor-side classification are connected; no CVD values are generated.",
            )
        elif kind == "BID_ASK_IMBALANCE":
            status, source, note = (
                "unsupported",
                "OHLCV",
                "Not calculated from candle/backtest OHLCV. Market Terminal may fetch a separate live Upstox depth snapshot; no historical series is generated.",
            )
        elif kind == "VOLUME_PROFILE" and item["profile_mode"] == "VISIBLE_RANGE":
            status, source, note = (
                "unsupported",
                "OHLCV",
                "The chart's visible time range is not sent to the candle calculation API.",
            )
        elif kind == "VOLUME_PROFILE":
            status, source, note = (
                "approximate",
                "OHLCV",
                "Candle volume is uniformly allocated across the candle's high-low range; these are not traded-at-price volumes.",
            )
        elif kind == "ANCHORED_VWAP" and not item["anchor_timestamp"]:
            status, source, note = (
                "needs_configuration",
                "OHLCV",
                "Choose an anchor timestamp to calculate anchored VWAP.",
            )
        elif kind in {"VWAP", "ANCHORED_VWAP"}:
            status, source, note = (
                "candle_derived",
                "OHLCV",
                "Uses the configured candle price source and candle volume; it is not tick-exact VWAP.",
            )
        elif kind in {"ORDER_BLOCKS", "SUPPLY_DEMAND"}:
            status, source, note = (
                "rule_based",
                "OHLCV",
                "Subjective price-action interpretation implemented with explicit configured rules; not a universally standardized pattern.",
            )
        else:
            status, source, note = (
                "available",
                "OHLCV",
                "Calculated from the candle fields supplied by the selected provider.",
            )
        if kind in volume_dependent_types and volume_warning:
            partial_volume = bool(
                volume_source and volume_source.endswith("(partial)")
            )
            status = "partial" if partial_volume else "unavailable"
            source = "OHLCV"
            note = (
                (
                    "Index futures OHLCV is available only for part of this backtest; "
                    "indicator values and strategy conditions are omitted where futures "
                    "volume is missing. "
                    if partial_volume
                    else "Index futures OHLCV is unavailable; volume-based strategy "
                    "conditions are omitted for this backtest. "
                )
                + volume_warning
            )
        elif (
            kind in volume_dependent_types
            and volume_source == "Not requested by strategy conditions"
        ):
            status, source, note = (
                "not_requested",
                "Not fetched",
                (
                    "No index futures candles were requested because the strategy conditions "
                    "do not depend on volume; volume-based chart values are unavailable in this run."
                ),
            )
        elif (
            kind in volume_dependent_types
            and volume_source
            and volume_source.startswith("Upstox nearest monthly index futures")
        ):
            if kind in {"VWAP", "ANCHORED_VWAP"} and volume_source.startswith(
                "Upstox nearest monthly index futures"
            ):
                status = "candle_derived"
                source = "Upstox index futures OHLCV"
                note = (
                    "Calculated from the selected futures contract's OHLCV; this is futures "
                    "VWAP, not spot-index VWAP or tick-exact trade-by-trade VWAP."
                )
            else:
                status = "approximate"
                source = "Underlying OHLC + Upstox futures volume"
                note = (
                    "Underlying prices are weighted using aligned Upstox index futures volume. "
                    "This volume-based indicator is a futures-volume proxy, not spot-traded volume."
                )
        statuses.append({
            "id": item["id"],
            "type": kind,
            "status": status,
            "source": source,
            "message": note,
        })
    return statuses


class IndicatorCalculator:
    """Stateful append/update facade; updates recalculate deterministically from candle history."""

    def __init__(self, settings: Any = None):
        self.settings = normalize_indicator_settings(settings)
        self._candles = pd.DataFrame()
        self._values: dict[str, pd.Series] = {}
        self._state: dict[str, float] = {}

    def _history_size(self) -> int:
        parameter_names = {
            "period", "tenkan", "kijun", "senkou", "displacement", "fast",
            "slow", "signal", "rsi_period", "stoch_period", "k_smooth",
            "d_smooth", "long", "short", "medium", "minutes", "lookback",
        }
        return max(
            2,
            max(
                (
                    int(value)
                    for item in self.settings
                    for name, value in item.items()
                    if name in parameter_names and isinstance(value, int)
                ),
                default=1,
            ) + 2,
        )

    @staticmethod
    def _last_finite(series: pd.Series) -> float | None:
        if series.empty or pd.isna(series.iloc[-1]):
            return None
        value = float(series.iloc[-1])
        return value if np.isfinite(value) else None

    def _store_state_value(self, key: str, series: pd.Series) -> None:
        value = self._last_finite(series)
        if value is None:
            self._state.pop(key, None)
        else:
            self._state[key] = value

    def _refresh_state(self) -> None:
        self._state = {}
        if self._candles.empty:
            return
        for item in self.settings:
            if not item["enabled"]:
                continue
            item_id = item["id"]
            source = _source(self._candles, item["price_source"])
            self._state[f"{item_id}:previous_close"] = float(source.iloc[-1])
            kind = item["type"]
            period = item.get("period", 14)
            if kind in {"EMA", "DEMA", "TEMA"}:
                first = _ema(source, period)
                first_value = self._last_finite(first)
                if first_value is not None:
                    self._state[f"{item_id}:ema"] = first_value
                if kind in {"DEMA", "TEMA"}:
                    second = _ema(first, period)
                    second_value = self._last_finite(second)
                    if second_value is not None:
                        self._state[f"{item_id}:ema_second"] = second_value
                    if kind == "TEMA":
                        third_value = self._last_finite(_ema(second, period))
                        if third_value is not None:
                            self._state[f"{item_id}:ema_third"] = third_value
            elif kind == "RSI":
                delta = source.diff()
                gain = _rma(delta.clip(lower=0), period)
                loss = _rma((-delta).clip(lower=0), period)
                gain_value = self._last_finite(gain)
                loss_value = self._last_finite(loss)
                if gain_value is not None:
                    self._state[f"{item_id}:rsi_gain"] = gain_value
                if loss_value is not None:
                    self._state[f"{item_id}:rsi_loss"] = loss_value
            elif kind == "ATR":
                atr = self._last_finite(_rma(_true_range(self._candles), period))
                if atr is not None:
                    self._state[f"{item_id}:atr"] = atr
            elif kind == "MACD":
                fast = _ema(source, item["fast"])
                slow = _ema(source, item["slow"])
                signal = _ema(fast - slow, item["signal"])
                for name, values in (
                    ("macd_fast", fast),
                    ("macd_slow", slow),
                    ("macd_signal", signal),
                ):
                    value = self._last_finite(values)
                    if value is not None:
                        self._state[f"{item_id}:{name}"] = value

    def _advance_state(self, candles: pd.DataFrame) -> None:
        needs_refresh = False
        for item in self.settings:
            if not item["enabled"]:
                continue
            item_id = item["id"]
            previous_close_key = f"{item_id}:previous_close"
            previous_close = self._state.get(previous_close_key)
            source = _source(candles, item["price_source"])
            kind = item["type"]
            period = item.get("period", 14)

            if kind in {"EMA", "DEMA", "TEMA"}:
                first_seed = self._state.get(f"{item_id}:ema")
                if first_seed is None:
                    needs_refresh = True
                else:
                    first = _ema(source, period, first_seed)
                    self._store_state_value(f"{item_id}:ema", first)
                    if kind in {"DEMA", "TEMA"}:
                        second_seed = self._state.get(f"{item_id}:ema_second")
                        if second_seed is None:
                            needs_refresh = True
                        else:
                            second = _ema(first, period, second_seed)
                            self._store_state_value(f"{item_id}:ema_second", second)
                            if kind == "TEMA":
                                third_seed = self._state.get(f"{item_id}:ema_third")
                                if third_seed is None:
                                    needs_refresh = True
                                else:
                                    self._store_state_value(
                                        f"{item_id}:ema_third",
                                        _ema(second, period, third_seed),
                                    )
            elif kind == "RSI":
                gain_key = f"{item_id}:rsi_gain"
                loss_key = f"{item_id}:rsi_loss"
                if (
                    self._state.get(gain_key) is None
                    or self._state.get(loss_key) is None
                    or previous_close is None
                    or not np.isfinite(previous_close)
                ):
                    needs_refresh = True
                else:
                    delta = source.diff()
                    if len(delta):
                        delta.iloc[0] = source.iloc[0] - previous_close
                    gain = _rma(delta.clip(lower=0), period, self._state[gain_key])
                    loss = _rma((-delta).clip(lower=0), period, self._state[loss_key])
                    self._store_state_value(gain_key, gain)
                    self._store_state_value(loss_key, loss)
            elif kind == "ATR":
                atr_key = f"{item_id}:atr"
                if (
                    self._state.get(atr_key) is None
                    or previous_close is None
                    or not np.isfinite(previous_close)
                ):
                    needs_refresh = True
                else:
                    true_range = _true_range(candles)
                    if len(true_range):
                        first = candles.iloc[0]
                        true_range.iloc[0] = max(
                            float(first["high"]) - float(first["low"]),
                            abs(float(first["high"]) - previous_close),
                            abs(float(first["low"]) - previous_close),
                        )
                    atr = _rma(true_range, period, self._state[atr_key])
                    self._store_state_value(atr_key, atr)
            elif kind == "MACD":
                fast_key = f"{item_id}:macd_fast"
                slow_key = f"{item_id}:macd_slow"
                signal_key = f"{item_id}:macd_signal"
                seeds = (self._state.get(fast_key), self._state.get(slow_key), self._state.get(signal_key))
                if any(value is None for value in seeds):
                    needs_refresh = True
                else:
                    fast = _ema(source, item["fast"], seeds[0])
                    slow = _ema(source, item["slow"], seeds[1])
                    signal = _ema(fast - slow, item["signal"], seeds[2])
                    for key, series in (
                        (fast_key, fast),
                        (slow_key, slow),
                        (signal_key, signal),
                    ):
                        self._store_state_value(key, series)

            if not source.empty:
                self._state[previous_close_key] = float(source.iloc[-1])

        if needs_refresh:
            self._refresh_state()

    def update(self, candles: pd.DataFrame) -> dict[str, pd.Series]:
        if candles.empty:
            return {}
        if len(candles) > 50:
            for start in range(0, len(candles), 50):
                self.update(candles.iloc[start:start + 50])
            return self._values
        if self._candles.empty:
            self._candles = candles.copy()
            self._values = calculate_indicator_series(
                candles,
                self.settings,
                include_defaults=False,
            )
            self._refresh_state()
            return self._values

        new_candles = candles.loc[candles.index > self._candles.index[-1]]
        overlapping_index = candles.index.intersection(self._candles.index)
        shared_columns = self._candles.columns.intersection(candles.columns)
        historical_change = (
            set(self._candles.columns) != set(candles.columns)
            or self._candles.attrs != candles.attrs
        )
        if not overlapping_index.empty and len(shared_columns):
            historical_change = historical_change or not self._candles.loc[
                overlapping_index, shared_columns
            ].equals(candles.loc[overlapping_index, shared_columns])
        if (
            historical_change
            or new_candles.empty
            or not candles.index.is_monotonic_increasing
        ):
            self._candles = pd.concat([self._candles, candles])
            self._candles = self._candles.loc[
                ~self._candles.index.duplicated(keep="last")
            ].sort_index()
            self._values = calculate_indicator_series(
                self._candles,
                self.settings,
                include_defaults=False,
            )
            self._refresh_state()
            return self._values

        history = self._candles.tail(self._history_size())
        new_values = calculate_indicator_series(
            new_candles,
            self.settings,
            include_defaults=False,
            _history=history,
            _initial_state=self._state,
        )
        derived_suffixes = (" Slope", " Change %", " Rising", " Falling")
        for name, series in new_values.items():
            suffix = next((item for item in derived_suffixes if name.endswith(item)), None)
            if suffix is None or series.empty:
                continue
            base_name = name[:-len(suffix)]
            previous_base = self._values.get(base_name)
            current_base = new_values.get(base_name)
            if previous_base is None or current_base is None or previous_base.empty:
                continue
            prior_value = previous_base.iloc[-1]
            current_value = current_base.iloc[0]
            if pd.isna(prior_value) or pd.isna(current_value):
                continue
            if suffix == " Slope":
                series.iloc[0] = current_value - prior_value
            elif suffix == " Change %":
                series.iloc[0] = (
                    (current_value - prior_value) / abs(prior_value) * 100
                    if prior_value != 0
                    else np.nan
                )
            elif suffix == " Rising":
                series.iloc[0] = float(current_value > prior_value)
            elif suffix == " Falling":
                series.iloc[0] = float(current_value < prior_value)
        self._candles = pd.concat([self._candles, new_candles])
        updated_values: dict[str, pd.Series] = {}
        for name, values in new_values.items():
            previous = self._values.get(name)
            updated_values[name] = (
                values.copy()
                if previous is None
                else pd.concat([previous, values]).loc[
                    lambda series: ~series.index.duplicated(keep="last")
                ].sort_index()
            )
        self._values = updated_values
        self._advance_state(new_candles)
        return self._values

    def values(self) -> dict[str, pd.Series]:
        return {name: series.copy() for name, series in self._values.items()}
