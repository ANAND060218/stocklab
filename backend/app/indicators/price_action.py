"""Causal OHLC price-action calculations used by charts and strategy evaluation."""

from __future__ import annotations

from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from .levels import cpr_levels, pivot_levels


def _series(index: pd.Index, values: np.ndarray | list[float] | None = None) -> pd.Series:
    return pd.Series(values if values is not None else np.full(len(index), np.nan), index=index, dtype=float)


def _wilder_rma(values: pd.Series, period: int) -> pd.Series:
    data = values.to_numpy(dtype=float)
    result = np.full(len(data), np.nan)
    start = 0
    while start < len(data):
        while start < len(data) and not np.isfinite(data[start]):
            start += 1
        end = start
        while end < len(data) and np.isfinite(data[end]):
            end += 1
        if end - start >= period:
            seed = start + period - 1
            result[seed] = float(np.mean(data[start:seed + 1]))
            for i in range(seed + 1, end):
                result[i] = (result[i - 1] * (period - 1) + data[i]) / period
        start = end + 1
    return _series(values.index, result)


def _session_index(index: pd.Index, timezone: str) -> pd.DatetimeIndex | None:
    if not isinstance(index, pd.DatetimeIndex):
        return None
    zone = ZoneInfo(timezone)
    if index.tz is None:
        return index.tz_localize(zone)
    return index.tz_convert(zone)


def _period_keys(index: pd.DatetimeIndex, period: str) -> pd.Series:
    if period == "DAY":
        keys = index.strftime("%Y-%m-%d")
    elif period == "WEEK":
        keys = index.strftime("%G-%V")
    else:
        keys = index.strftime("%Y-%m")
    return pd.Series(keys, index=index)


def _previous_period_ohlc(
    df: pd.DataFrame, period: str, timezone: str
) -> pd.DataFrame:
    local_index = _session_index(df.index, timezone)
    result = pd.DataFrame(np.nan, index=df.index, columns=["open", "high", "low", "close"])
    if local_index is None:
        return result
    keys = _period_keys(local_index, period)
    current = pd.DataFrame(
        {
            "open": pd.to_numeric(df["open"], errors="coerce"),
            "high": pd.to_numeric(df["high"], errors="coerce"),
            "low": pd.to_numeric(df["low"], errors="coerce"),
            "close": pd.to_numeric(df["close"], errors="coerce"),
            "key": keys.to_numpy(),
        },
        index=df.index,
    )
    grouped = current.groupby("key", sort=False).agg(
        open=("open", "first"),
        high=("high", "max"),
        low=("low", "min"),
        close=("close", "last"),
    ).shift(1)
    for column in result.columns:
        result[column] = keys.map(grouped[column]).to_numpy()
    return result


def pivot_outputs(df: pd.DataFrame, method: str, timezone: str) -> dict[str, pd.Series]:
    previous = _previous_period_ohlc(df, "DAY", timezone)
    values = pivot_levels(
        previous["high"].to_numpy(),
        previous["low"].to_numpy(),
        previous["close"].to_numpy(),
        method,
        previous["open"].to_numpy(),
    )
    return {
        f"Pivot {method.title()} {name}": pd.Series(value, index=df.index, dtype=float)
        for name, value in values.items()
    }


def cpr_outputs(df: pd.DataFrame, timezone: str) -> dict[str, pd.Series]:
    previous = _previous_period_ohlc(df, "DAY", timezone)
    values = cpr_levels(
        previous["high"].to_numpy(),
        previous["low"].to_numpy(),
        previous["close"].to_numpy(),
    )
    labels = {"pivot": "Pivot", "bc": "BC", "tc": "TC", "top": "Top", "bottom": "Bottom"}
    return {
        f"CPR {labels[name]}": pd.Series(value, index=df.index, dtype=float)
        for name, value in values.items()
    }


def previous_level_outputs(df: pd.DataFrame, period: str, timezone: str) -> dict[str, pd.Series]:
    source_period = {"DAY": "DAY", "WEEK": "WEEK", "MONTH": "MONTH"}[period]
    previous = _previous_period_ohlc(df, source_period, timezone)
    label = {"DAY": "Day", "WEEK": "Week", "MONTH": "Month"}[period]
    return {
        f"Previous {label} High": previous["high"],
        f"Previous {label} Low": previous["low"],
    }


def opening_range_outputs(
    df: pd.DataFrame, minutes: int, timezone: str, session_start: str
) -> dict[str, pd.Series]:
    index = df.index
    high = pd.to_numeric(df["high"], errors="coerce")
    low = pd.to_numeric(df["low"], errors="coerce")
    result_high = _series(index)
    result_low = _series(index)
    local = _session_index(index, timezone)
    if local is None:
        return {f"Opening Range {minutes}m High": result_high, f"Opening Range {minutes}m Low": result_low}
    start_hour, start_minute = (int(part) for part in session_start.split(":"))
    end_minutes = start_hour * 60 + start_minute + minutes
    for _, positions in pd.Series(np.arange(len(index)), index=index).groupby(local.strftime("%Y-%m-%d"), sort=False):
        positions = np.asarray(list(positions), dtype=int)
        opening_values = []
        for position in positions:
            ts = local[position]
            minute_of_day = ts.hour * 60 + ts.minute
            if start_hour * 60 + start_minute <= minute_of_day < end_minutes:
                opening_values.append(position)
        if not opening_values:
            continue
        range_high = high.iloc[opening_values].max()
        range_low = low.iloc[opening_values].min()
        if not np.isfinite(range_high) or not np.isfinite(range_low):
            continue
        for position in positions:
            minute_of_day = local[position].hour * 60 + local[position].minute
            if minute_of_day >= end_minutes:
                result_high.iloc[position] = range_high
                result_low.iloc[position] = range_low
    return {
        f"Opening Range {minutes}m High": result_high,
        f"Opening Range {minutes}m Low": result_low,
    }


def _confirmed_swings(
    high: pd.Series, low: pd.Series, left: int, right: int
) -> tuple[np.ndarray, np.ndarray]:
    n = len(high)
    swing_high = np.full(n, np.nan)
    swing_low = np.full(n, np.nan)
    highs, lows = high.to_numpy(dtype=float), low.to_numpy(dtype=float)
    for pivot in range(left, n - right):
        high_window = highs[pivot - left:pivot + right + 1]
        low_window = lows[pivot - left:pivot + right + 1]
        if np.isfinite(high_window).all() and highs[pivot] == high_window.max() and np.count_nonzero(high_window == highs[pivot]) == 1:
            swing_high[pivot + right] = highs[pivot]
        if np.isfinite(low_window).all() and lows[pivot] == low_window.min() and np.count_nonzero(low_window == lows[pivot]) == 1:
            swing_low[pivot + right] = lows[pivot]
    return swing_high, swing_low


def _zigzag_confirmations(
    df: pd.DataFrame, threshold_type: str, threshold: float, atr_period: int
) -> np.ndarray:
    high = pd.to_numeric(df["high"], errors="coerce").to_numpy(dtype=float)
    low = pd.to_numeric(df["low"], errors="coerce").to_numpy(dtype=float)
    close = pd.to_numeric(df["close"], errors="coerce")
    true_range = pd.concat(
        [
            pd.to_numeric(df["high"], errors="coerce") - pd.to_numeric(df["low"], errors="coerce"),
            (pd.to_numeric(df["high"], errors="coerce") - close.shift(1)).abs(),
            (pd.to_numeric(df["low"], errors="coerce") - close.shift(1)).abs(),
        ],
        axis=1,
    ).max(axis=1)
    true_range = _wilder_rma(true_range, atr_period).to_numpy(dtype=float)
    confirmed = np.full(len(df), np.nan)
    if len(df) < 2:
        return confirmed
    direction = 0
    extreme = np.nan
    previous_valid = bool(
        np.isfinite(high[0])
        and np.isfinite(low[0])
        and np.isfinite(close.iloc[0])
    )
    for i in range(1, len(df)):
        if not np.isfinite(high[i]) or not np.isfinite(low[i]) or not np.isfinite(close.iloc[i]):
            direction = 0
            extreme = np.nan
            previous_valid = False
            continue
        if direction == 0:
            if previous_valid:
                direction = 1 if close.iloc[i] >= close.iloc[i - 1] else -1
                extreme = max(high[i - 1], high[i]) if direction > 0 else min(low[i - 1], low[i])
            previous_valid = True
            continue
        if threshold_type == "PERCENT":
            reversal = abs(extreme) * threshold / 100
        elif threshold_type == "ATR":
            reversal = true_range[i] * threshold if np.isfinite(true_range[i]) else np.nan
        else:
            reversal = threshold
        if not np.isfinite(reversal) or reversal <= 0:
            continue
        if direction > 0:
            if high[i] > extreme:
                extreme = high[i]
            elif extreme - low[i] >= reversal:
                confirmed[i] = extreme
                direction = -1
                extreme = low[i]
        else:
            if low[i] < extreme:
                extreme = low[i]
            elif high[i] - extreme >= reversal:
                confirmed[i] = extreme
                direction = 1
                extreme = high[i]
        previous_valid = True
    return confirmed


def swing_outputs(df: pd.DataFrame, item: dict[str, Any]) -> dict[str, pd.Series]:
    high = pd.to_numeric(df["high"], errors="coerce")
    low = pd.to_numeric(df["low"], errors="coerce")
    left, right = item["left_bars"], item["right_bars"]
    swing_high, swing_low = _confirmed_swings(high, low, left, right)
    if item["mode"] == "FRACTAL":
        fractal_high, fractal_low = _confirmed_swings(high, low, 2, 2)
    else:
        fractal_high = np.full(len(df), np.nan)
        fractal_low = np.full(len(df), np.nan)
    zigzag = _zigzag_confirmations(df, item["threshold_type"], item["threshold"], item["atr_period"])
    return {
        "Swing Structure Swing High Confirmed": _series(df.index, swing_high),
        "Swing Structure Swing Low Confirmed": _series(df.index, swing_low),
        "Swing Structure Fractal High Confirmed": _series(df.index, fractal_high),
        "Swing Structure Fractal Low Confirmed": _series(df.index, fractal_low),
        "Swing Structure ZigZag Confirmed": _series(df.index, zigzag),
    }


def fibonacci_outputs(df: pd.DataFrame, item: dict[str, Any]) -> dict[str, pd.Series]:
    left, right = item["left_bars"], item["right_bars"]
    swing_high, swing_low = _confirmed_swings(
        pd.to_numeric(df["high"], errors="coerce"),
        pd.to_numeric(df["low"], errors="coerce"),
        left,
        right,
    )
    results = {
        f"Retracement {ratio:g}": _series(df.index)
        for ratio in (0.236, 0.382, 0.5, 0.618, 0.786)
    }
    results.update({f"Extension {ratio:g}": _series(df.index) for ratio in (1.272, 1.414, 1.618, 2.0, 2.618)})
    last_high = last_low = np.nan
    high_position = low_position = -1
    direction = 0
    for i in range(len(df)):
        if np.isfinite(swing_high[i]):
            last_high, high_position = swing_high[i], i
            if low_position >= 0:
                direction = 1 if low_position < high_position else -1
        if np.isfinite(swing_low[i]):
            last_low, low_position = swing_low[i], i
            if high_position >= 0:
                direction = 1 if low_position > high_position else -1
        if not np.isfinite(last_high) or not np.isfinite(last_low) or direction == 0:
            continue
        top, bottom = max(last_high, last_low), min(last_high, last_low)
        span = top - bottom
        if span <= 0:
            continue
        for ratio in (0.236, 0.382, 0.5, 0.618, 0.786):
            retracement = top - span * ratio if direction > 0 else bottom + span * ratio
            results[f"Retracement {ratio:g}"].iloc[i] = retracement
            for ext in (1.272, 1.414, 1.618, 2.0, 2.618):
                extension = bottom + span * ext if direction > 0 else top - span * ext
                results[f"Extension {ext:g}"].iloc[i] = extension
    return {f"Fibonacci {name}": values for name, values in results.items()}


def fair_value_gap_outputs(df: pd.DataFrame) -> dict[str, pd.Series]:
    n, index = len(df), df.index
    high, low, close = (pd.to_numeric(df[c], errors="coerce").to_numpy(dtype=float) for c in ("high", "low", "close"))
    components = [
        "Bullish FVG Top", "Bullish FVG Bottom", "Bullish FVG Created", "Bullish FVG Mitigated",
        "Bullish FVG Fill %", "Bullish FVG Invalidated", "Bearish FVG Top", "Bearish FVG Bottom",
        "Bearish FVG Created", "Bearish FVG Mitigated", "Bearish FVG Fill %", "Bearish FVG Invalidated",
    ]
    values = {name: np.full(n, np.nan) for name in components}
    zones: list[dict[str, Any]] = []
    for i in range(n):
        if i >= 2:
            if np.isfinite(low[i]) and np.isfinite(high[i - 2]) and low[i] > high[i - 2]:
                zones.append({"side": "Bullish", "top": low[i], "bottom": high[i - 2], "created": i, "mitigated": False})
                values["Bullish FVG Created"][i] = 1
            if np.isfinite(high[i]) and np.isfinite(low[i - 2]) and high[i] < low[i - 2]:
                zones.append({"side": "Bearish", "top": low[i - 2], "bottom": high[i], "created": i, "mitigated": False})
                values["Bearish FVG Created"][i] = 1
        for zone in zones:
            if zone["created"] >= i:
                continue
            side = zone["side"]
            prefix = f"{side} FVG"
            fill = (zone["top"] - low[i]) / max(zone["top"] - zone["bottom"], 1e-12) if side == "Bullish" else (high[i] - zone["bottom"]) / max(zone["top"] - zone["bottom"], 1e-12)
            fill = float(np.clip(fill, 0, 1))
            intersects = high[i] >= zone["bottom"] and low[i] <= zone["top"]
            if intersects and not zone["mitigated"]:
                values[f"{prefix} Mitigated"][i] = 1
                zone["mitigated"] = True
            if intersects or not np.isfinite(values[f"{prefix} Top"][i]):
                values[f"{prefix} Top"][i] = zone["top"]
                values[f"{prefix} Bottom"][i] = zone["bottom"]
                values[f"{prefix} Fill %"][i] = 100 * fill
            invalidated = close[i] < zone["bottom"] if side == "Bullish" else close[i] > zone["top"]
            if invalidated:
                values[f"{prefix} Invalidated"][i] = 1
                zone["invalidated"] = True
        for side in ("Bullish", "Bearish"):
            active = [z for z in zones if z["side"] == side and not z.get("invalidated")]
            if active:
                zone = active[-1]
                prefix = f"{side} FVG"
                if not np.isfinite(values[f"{prefix} Top"][i]):
                    values[f"{prefix} Top"][i] = zone["top"]
                    values[f"{prefix} Bottom"][i] = zone["bottom"]
                    if side == "Bullish":
                        fill = np.clip((zone["top"] - low[i]) / max(zone["top"] - zone["bottom"], 1e-12), 0, 1)
                    else:
                        fill = np.clip((high[i] - zone["bottom"]) / max(zone["top"] - zone["bottom"], 1e-12), 0, 1)
                    values[f"{prefix} Fill %"][i] = 100 * fill
    return {name: _series(index, value) for name, value in values.items()}


def structure_event_outputs(df: pd.DataFrame, item: dict[str, Any]) -> dict[str, pd.Series]:
    n, index = len(df), df.index
    high = pd.to_numeric(df["high"], errors="coerce").to_numpy(dtype=float)
    low = pd.to_numeric(df["low"], errors="coerce").to_numpy(dtype=float)
    close = pd.to_numeric(df["close"], errors="coerce").to_numpy(dtype=float)
    swing_high, swing_low = _confirmed_swings(
        pd.Series(high, index=index), pd.Series(low, index=index), item["left_bars"], item["right_bars"]
    )
    names = (
        "Bullish BOS", "Bearish BOS", "Bullish CHoCH", "Bearish CHoCH",
        "Liquidity Sweep Above High", "Liquidity Sweep Below Low",
        "Equal High Detected", "Equal Low Detected", "Equal High Level", "Equal Low Level",
    )
    values = {name: np.full(n, np.nan) for name in names}
    last_high = last_low = np.nan
    high_broken = low_broken = False
    direction = 0
    recent_highs: list[tuple[int, float]] = []
    recent_lows: list[tuple[int, float]] = []
    equal_high_level = equal_low_level = np.nan
    tolerance = item["tolerance"]
    for i in range(n):
        if np.isfinite(swing_high[i]):
            pivot_index = i - item["right_bars"]
            current = float(swing_high[i])
            if recent_highs and pivot_index - recent_highs[-1][0] >= item["min_separation"]:
                prior = recent_highs[-1][1]
                allowed = tolerance * prior / 100 if item["tolerance_type"] == "PERCENT" else tolerance
                if item["tolerance_type"] == "TICKS":
                    allowed *= item["tick_size"]
                if abs(current - prior) <= allowed:
                    values["Equal High Detected"][i] = 1
                    equal_high_level = (current + prior) / 2
            recent_highs.append((pivot_index, current))
            last_high, high_broken = current, False
        if np.isfinite(swing_low[i]):
            pivot_index = i - item["right_bars"]
            current = float(swing_low[i])
            if recent_lows and pivot_index - recent_lows[-1][0] >= item["min_separation"]:
                prior = recent_lows[-1][1]
                allowed = tolerance * prior / 100 if item["tolerance_type"] == "PERCENT" else tolerance
                if item["tolerance_type"] == "TICKS":
                    allowed *= item["tick_size"]
                if abs(current - prior) <= allowed:
                    values["Equal Low Detected"][i] = 1
                    equal_low_level = (current + prior) / 2
            recent_lows.append((pivot_index, current))
            last_low, low_broken = current, False
        if i == 0 or not np.isfinite(close[i]):
            continue
        previous_close = close[i - 1]
        if np.isfinite(last_high) and not high_broken and close[i] > last_high and previous_close <= last_high:
            if direction < 0:
                values["Bullish CHoCH"][i] = 1
            else:
                values["Bullish BOS"][i] = 1
            direction, high_broken = 1, True
        elif np.isfinite(last_low) and not low_broken and close[i] < last_low and previous_close >= last_low:
            if direction > 0:
                values["Bearish CHoCH"][i] = 1
            else:
                values["Bearish BOS"][i] = 1
            direction, low_broken = -1, True
        if np.isfinite(last_high) and high[i] > last_high and close[i] < last_high:
            values["Liquidity Sweep Above High"][i] = 1
        if np.isfinite(last_low) and low[i] < last_low and close[i] > last_low:
            values["Liquidity Sweep Below Low"][i] = 1
        if np.isfinite(equal_high_level):
            values["Equal High Level"][i] = equal_high_level
        if np.isfinite(equal_low_level):
            values["Equal Low Level"][i] = equal_low_level
    return {name: _series(index, value) for name, value in values.items()}


def _zone_lifecycle(
    df: pd.DataFrame,
    zones: list[dict[str, Any]],
    prefix: str,
) -> dict[str, pd.Series]:
    n, index = len(df), df.index
    sides = ("Bullish", "Bearish") if prefix == "Order Block" else ("Demand", "Supply")
    components = {f"{prefix} {side} {component}": np.full(n, np.nan) for side in sides for component in ("Top", "Bottom", "Created", "Retested", "Mitigated", "Invalidated")}
    high = pd.to_numeric(df["high"], errors="coerce").to_numpy(dtype=float)
    low = pd.to_numeric(df["low"], errors="coerce").to_numpy(dtype=float)
    close = pd.to_numeric(df["close"], errors="coerce").to_numpy(dtype=float)
    for i in range(n):
        for zone in zones:
            side = zone["side"]
            stem = f"{prefix} {side}"
            if zone["created"] == i:
                components[f"{stem} Created"][i] = 1
            if zone["created"] > i or zone.get("invalidated"):
                continue
            intersects = high[i] >= zone["bottom"] and low[i] <= zone["top"]
            previous_intersection = (
                i > 0
                and high[i - 1] >= zone["bottom"]
                and low[i - 1] <= zone["top"]
            )
            if intersects and i > zone["created"] and not previous_intersection:
                components[f"{stem} Retested"][i] = 1
                zone["retests"] += 1
            invalidated = close[i] < zone["bottom"] if side in {"Demand", "Bullish"} else close[i] > zone["top"]
            if invalidated:
                components[f"{stem} Invalidated"][i] = 1
                zone["invalidated"] = True
            if zone["created"] <= i and not zone.get("invalidated"):
                components[f"{stem} Top"][i] = zone["top"]
                components[f"{stem} Bottom"][i] = zone["bottom"]
            if intersects and not zone.get("mitigated"):
                components[f"{stem} Mitigated"][i] = 1
                zone["mitigated"] = True
    return {name: _series(index, value) for name, value in components.items()}


def order_block_outputs(df: pd.DataFrame, item: dict[str, Any]) -> dict[str, pd.Series]:
    n, index = len(df), df.index
    high = pd.to_numeric(df["high"], errors="coerce")
    low = pd.to_numeric(df["low"], errors="coerce")
    open_ = pd.to_numeric(df["open"], errors="coerce")
    close = pd.to_numeric(df["close"], errors="coerce")
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = _wilder_rma(tr, item["atr_period"])
    # Recreate confirmed swing levels to drive causal structure breaks.
    swing_high, swing_low = _confirmed_swings(high, low, item["left_bars"], item["right_bars"])
    zones: list[dict[str, Any]] = []
    last_high = last_low = np.nan
    high_broken = low_broken = False
    for i in range(n):
        if np.isfinite(swing_high[i]):
            last_high, high_broken = swing_high[i], False
        if np.isfinite(swing_low[i]):
            last_low, low_broken = swing_low[i], False
        bullish = np.isfinite(last_high) and close.iloc[i] > last_high and (i == 0 or close.iloc[i - 1] <= last_high) and not high_broken
        bearish = np.isfinite(last_low) and close.iloc[i] < last_low and (i == 0 or close.iloc[i - 1] >= last_low) and not low_broken
        displacement = abs(close.iloc[i] - open_.iloc[i]) >= item["displacement_atr"] * atr.iloc[i] if np.isfinite(atr.iloc[i]) else False
        if displacement and (bullish or bearish):
            side = "Bullish" if bullish else "Bearish"
            candidate = None
            start = max(0, i - item["lookback"])
            for j in range(i - 1, start - 1, -1):
                is_opposite = close.iloc[j] < open_.iloc[j] if bullish else close.iloc[j] > open_.iloc[j]
                if is_opposite:
                    candidate = j
                    break
            if candidate is not None:
                recent_same_side = [
                    zone for zone in zones
                    if zone["side"] == side and i - zone["created"] < item["min_separation"]
                ]
                if recent_same_side:
                    if bullish:
                        high_broken = True
                    if bearish:
                        low_broken = True
                    continue
                zones.append({
                    "side": side,
                    "top": float(high.iloc[candidate]),
                    "bottom": float(low.iloc[candidate]),
                    "created": i,
                    "mitigated": False,
                    "invalidated": False,
                    "retests": 0,
                })
            if bullish:
                high_broken = True
            if bearish:
                low_broken = True
    return _zone_lifecycle(df, zones, "Order Block")


def supply_demand_outputs(df: pd.DataFrame, item: dict[str, Any]) -> dict[str, pd.Series]:
    high = pd.to_numeric(df["high"], errors="coerce")
    low = pd.to_numeric(df["low"], errors="coerce")
    open_ = pd.to_numeric(df["open"], errors="coerce")
    close = pd.to_numeric(df["close"], errors="coerce")
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = _wilder_rma(tr, item["atr_period"])
    zones: list[dict[str, Any]] = []
    for i in range(item["base_bars"], len(df)):
        start = i - item["base_bars"]
        base_high = float(high.iloc[start:i].max())
        base_low = float(low.iloc[start:i].min())
        average_range = float(tr.iloc[start:i].mean())
        body = abs(close.iloc[i] - open_.iloc[i])
        if not np.isfinite(atr.iloc[i]) or body < item["displacement_atr"] * atr.iloc[i]:
            continue
        if average_range <= 0:
            continue
        if close.iloc[i] > base_high and close.iloc[i] > open_.iloc[i]:
            zones.append({"side": "Demand", "top": base_high, "bottom": base_low, "created": i, "mitigated": False, "invalidated": False, "retests": 0})
        elif close.iloc[i] < base_low and close.iloc[i] < open_.iloc[i]:
            zones.append({"side": "Supply", "top": base_high, "bottom": base_low, "created": i, "mitigated": False, "invalidated": False, "retests": 0})
    return _zone_lifecycle(df, zones, "Supply/Demand")


def price_action_outputs(df: pd.DataFrame, item: dict[str, Any]) -> dict[str, pd.Series]:
    kind = item["type"]
    timezone = item.get("session_timezone", "Asia/Kolkata")
    if kind == "PIVOT_POINTS":
        return pivot_outputs(df, item["method"], timezone)
    if kind == "CPR":
        return cpr_outputs(df, timezone)
    if kind == "PREVIOUS_LEVELS":
        return previous_level_outputs(df, item["previous_period"], timezone)
    if kind == "OPENING_RANGE":
        return opening_range_outputs(df, item["minutes"], timezone, item["session_start"])
    if kind == "SWING_STRUCTURE":
        return swing_outputs(df, item)
    if kind == "FIBONACCI":
        return fibonacci_outputs(df, item)
    if kind == "FAIR_VALUE_GAP":
        return fair_value_gap_outputs(df)
    if kind == "STRUCTURE_EVENTS":
        return structure_event_outputs(df, item)
    if kind == "ORDER_BLOCKS":
        return order_block_outputs(df, item)
    if kind == "SUPPLY_DEMAND":
        return supply_demand_outputs(df, item)
    raise ValueError(f"Unknown price-action indicator: {kind}")


def price_action_output_names(item: dict[str, Any]) -> list[str]:
    kind = item["type"]
    if kind == "PIVOT_POINTS":
        method = item["method"].title()
        names = {
            "TRADITIONAL": ("PP", "R1", "S1", "R2", "S2", "R3", "S3"),
            "FIBONACCI": ("PP", "R1", "S1", "R2", "S2", "R3", "S3"),
            "CAMARILLA": ("PP", "R1", "S1", "R2", "S2", "R3", "S3", "R4", "S4"),
            "WOODIE": ("PP", "R1", "S1", "R2", "S2", "R3", "S3"),
            "DEMARK": ("PP", "R1", "S1"),
        }[item["method"]]
        return [f"Pivot {method} {name}" for name in names]
    if kind == "CPR":
        return [f"CPR {name}" for name in ("Pivot", "BC", "TC", "Top", "Bottom")]
    if kind == "PREVIOUS_LEVELS":
        label = {"DAY": "Day", "WEEK": "Week", "MONTH": "Month"}[item["previous_period"]]
        return [f"Previous {label} {name}" for name in ("High", "Low")]
    if kind == "OPENING_RANGE":
        return [f"Opening Range {item['minutes']}m {name}" for name in ("High", "Low")]
    if kind == "FIBONACCI":
        return [
            *(f"Fibonacci Retracement {ratio:g}" for ratio in (0.236, 0.382, 0.5, 0.618, 0.786)),
            *(f"Fibonacci Extension {ratio:g}" for ratio in (1.272, 1.414, 1.618, 2.0, 2.618)),
        ]
    if kind == "SWING_STRUCTURE":
        return [f"Swing Structure {name}" for name in (
            "Swing High Confirmed", "Swing Low Confirmed", "Fractal High Confirmed",
            "Fractal Low Confirmed", "ZigZag Confirmed",
        )]
    if kind == "FAIR_VALUE_GAP":
        return [
            f"{side} FVG {component}"
            for side in ("Bullish", "Bearish")
            for component in ("Top", "Bottom", "Created", "Mitigated", "Fill %", "Invalidated")
        ]
    if kind == "STRUCTURE_EVENTS":
        return [
            "Bullish BOS", "Bearish BOS", "Bullish CHoCH", "Bearish CHoCH",
            "Liquidity Sweep Above High", "Liquidity Sweep Below Low",
            "Equal High Detected", "Equal Low Detected", "Equal High Level", "Equal Low Level",
        ]
    if kind == "ORDER_BLOCKS":
        return [
            f"Order Block {side} {component}"
            for side in ("Bullish", "Bearish")
            for component in ("Top", "Bottom", "Created", "Retested", "Mitigated", "Invalidated")
        ]
    if kind == "SUPPLY_DEMAND":
        return [
            f"Supply/Demand {side} {component}"
            for side in ("Demand", "Supply")
            for component in ("Top", "Bottom", "Created", "Retested", "Mitigated", "Invalidated")
        ]
    return []
