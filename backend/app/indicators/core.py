"""
Technical Indicators - Moving Averages and Core Functions
"""

import numpy as np
from typing import Union, Tuple

ArrayLike = Union[np.ndarray, list]


def sma(data: ArrayLike, period: int) -> np.ndarray:
    """Simple Moving Average."""
    data = np.array(data, dtype=float)
    result = np.full_like(data, np.nan)
    if len(data) < period:
        return result
    cumsum = np.cumsum(data)
    result[period-1:] = (cumsum[period-1:] - np.concatenate([[0], cumsum[:-period]])) / period
    return result


def ema(data: ArrayLike, period: int) -> np.ndarray:
    """Exponential Moving Average."""
    data = np.array(data, dtype=float)
    alpha = 2 / (period + 1)
    result = np.zeros_like(data)
    result[0] = data[0]
    for i in range(1, len(data)):
        result[i] = alpha * data[i] + (1 - alpha) * result[i-1]
    return result


def vwma(high, low, close, volume: ArrayLike, period: int) -> np.ndarray:
    """Volume Weighted Moving Average."""
    typical_price = (np.array(high) + np.array(low) + np.array(close)) / 3
    volume = np.array(volume, dtype=float)
    result = np.full_like(typical_price, np.nan)
    for i in range(period - 1, len(typical_price)):
        pv_sum = np.sum(typical_price[i-period+1:i+1] * volume[i-period+1:i+1])
        v_sum = np.sum(volume[i-period+1:i+1])
        result[i] = pv_sum / v_sum if v_sum > 0 else typical_price[i]
    return result


def vwap(high, low, close, volume: ArrayLike) -> np.ndarray:
    """Volume Weighted Average Price."""
    typical_price = (np.array(high) + np.array(low) + np.array(close)) / 3
    volume = np.array(volume, dtype=float)
    cum_tp_vol = np.cumsum(typical_price * volume)
    cum_vol = np.cumsum(volume)
    return np.where(cum_vol > 0, cum_tp_vol / cum_vol, typical_price)
