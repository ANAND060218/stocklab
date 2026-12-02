"""
Support/Resistance Level Indicators - Pivot, CPR, Fibonacci
"""

import numpy as np
from typing import Dict, Optional, Union

ArrayLike = Union[np.ndarray, list]


def pivot_levels(
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    method: str = "TRADITIONAL",
    open_: Optional[ArrayLike] = None,
) -> Dict[str, np.ndarray]:
    """Vectorized standard pivot formulas shared by the batch and legacy APIs."""
    high = np.asarray(high, dtype=float)
    low = np.asarray(low, dtype=float)
    close = np.asarray(close, dtype=float)
    price_range = high - low
    method = method.upper()

    if method == "FIBONACCI":
        pivot = (high + low + close) / 3
        values = {"PP": pivot}
        for level, ratio in enumerate((0.382, 0.618, 1.0), 1):
            values[f"R{level}"] = pivot + ratio * price_range
            values[f"S{level}"] = pivot - ratio * price_range
        return values
    if method == "CAMARILLA":
        values = {"PP": (high + low + close) / 3}
        for level, ratio in enumerate((1.1 / 12, 1.1 / 6, 1.1 / 4, 1.1 / 2), 1):
            values[f"R{level}"] = close + price_range * ratio
            values[f"S{level}"] = close - price_range * ratio
        return values
    if method == "DEMARK":
        if open_ is None:
            raise ValueError("DeMark pivots require the previous candle open.")
        open_values = np.asarray(open_, dtype=float)
        x = np.where(
            close < open_values,
            high + 2 * low + close,
            np.where(close > open_values, 2 * high + low + close, high + low + 2 * close),
        )
        return {"PP": x / 4, "R1": x / 2 - low, "S1": x / 2 - high}

    pivot = (high + low + 2 * close) / 4 if method == "WOODIE" else (high + low + close) / 3
    return {
        "PP": pivot,
        "R1": 2 * pivot - low,
        "S1": 2 * pivot - high,
        "R2": pivot + price_range,
        "S2": pivot - price_range,
        "R3": high + 2 * (pivot - low),
        "S3": low - 2 * (high - pivot),
    }


def pivot_points(high: ArrayLike, low: ArrayLike, close: ArrayLike) -> Dict[str, float]:
    """Classic Pivot Points."""
    values = pivot_levels(high, low, close)
    return {name.lower() if name != "PP" else "pivot": float(value[-1]) for name, value in values.items()}


def cpr_levels(high: ArrayLike, low: ArrayLike, close: ArrayLike) -> Dict[str, np.ndarray]:
    """Return identity-preserving CPR components and normalized display boundaries."""
    high = np.array(high, dtype=float)
    low = np.array(low, dtype=float)
    close = np.array(close, dtype=float)
    bc = (high + low) / 2
    pivot_series = (high + low + close) / 3
    tc = 2 * pivot_series - bc
    return {
        "pivot": pivot_series,
        "bc": bc,
        "tc": tc,
        "top": np.maximum(bc, tc),
        "bottom": np.minimum(bc, tc),
    }


def cpr(high: ArrayLike, low: ArrayLike, close: ArrayLike) -> Dict[str, float]:
    """Central Pivot Range - CPR levels."""
    values = cpr_levels(high, low, close)
    bc = float(values["bc"][-1])
    tc = float(values["tc"][-1])
    if tc < bc:
        tc, bc = bc, tc
    return {
        "tc": tc,
        "pivot": float(values["pivot"][-1]),
        "bc": bc,
    }


def fibonacci_retracement(high: float, low: float) -> Dict[str, float]:
    """Fibonacci Retracement Levels."""
    diff = high - low
    
    return {
        '0': high,
        '0.236': high - 0.236 * diff,
        '0.382': high - 0.382 * diff,
        '0.5': high - 0.5 * diff,
        '0.618': high - 0.618 * diff,
        '0.786': high - 0.786 * diff,
        '1': low
    }


def fibonacci_extension(high: float, low: float, retracement: float) -> Dict[str, float]:
    """Fibonacci Extension Levels."""
    diff = high - low
    
    return {
        '1.272': retracement + 0.272 * diff,
        '1.414': retracement + 0.414 * diff,
        '1.618': retracement + 0.618 * diff,
        '2.0': retracement + diff,
        '2.618': retracement + 1.618 * diff
    }


def previous_high_low(high: ArrayLike, low: ArrayLike, 
                      lookback: int = 20) -> Dict[str, np.ndarray]:
    """Rolling Previous High/Low levels."""
    high = np.array(high, dtype=float)
    low = np.array(low, dtype=float)
    
    prev_high = np.full_like(high, np.nan)
    prev_low = np.full_like(low, np.nan)
    
    for i in range(lookback, len(high)):
        prev_high[i] = np.max(high[i-lookback:i])
        prev_low[i] = np.min(low[i-lookback:i])
    
    return {
        'high': prev_high,
        'low': prev_low
    }


def swing_highs_lows(high: ArrayLike, low: ArrayLike, 
                     swing_strength: int = 3) -> Dict[str, list]:
    """Identify Swing Highs and Lows."""
    high = np.array(high, dtype=float)
    low = np.array(low, dtype=float)
    
    swing_highs = []
    swing_lows = []
    
    for i in range(swing_strength, len(high) - swing_strength):
        # Check for swing high
        is_swing_high = all(high[i] > high[i+j] for j in range(-swing_strength, swing_strength+1) if j != 0)
        if is_swing_high:
            swing_highs.append({'index': i, 'price': high[i]})
        
        # Check for swing low
        is_swing_low = all(low[i] < low[i+j] for j in range(-swing_strength, swing_strength+1) if j != 0)
        if is_swing_low:
            swing_lows.append({'index': i, 'price': low[i]})
    
    return {
        'swing_highs': swing_highs,
        'swing_lows': swing_lows
    }
