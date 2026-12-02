"""
Trend Indicators - Supertrend, Ichimoku, Keltner
"""

import numpy as np
from typing import Tuple, Union

ArrayLike = Union[np.ndarray, list]


def atr(high, low, close: ArrayLike, period: int = 14) -> np.ndarray:
    """Average True Range."""
    high = np.array(high, dtype=float)
    low = np.array(low, dtype=float)
    close = np.array(close, dtype=float)
    
    tr = np.zeros(len(close))
    tr[0] = high[0] - low[0]
    
    for i in range(1, len(close)):
        tr[i] = max(high[i] - low[i], abs(high[i] - close[i-1]), abs(low[i] - close[i-1]))
    
    alpha = 2 / (period + 1)
    result = np.zeros_like(tr)
    result[0] = tr[0]
    for i in range(1, len(tr)):
        result[i] = alpha * tr[i] + (1 - alpha) * result[i-1]
    return result


def supertrend(high, low, close: ArrayLike, period: int = 10, multiplier: float = 3.0) -> Tuple[np.ndarray, np.ndarray]:
    """
    Supertrend indicator.
    Returns: (supertrend_value, trend_direction)
    trend_direction: 1 = bullish, -1 = bearish
    """
    high = np.array(high, dtype=float)
    low = np.array(low, dtype=float)
    close = np.array(close, dtype=float)
    
    atr_val = atr(high, low, close, period)
    hl2 = (high + low) / 2
    
    upper_band = hl2 + multiplier * atr_val
    lower_band = hl2 - multiplier * atr_val
    
    supertrend = np.zeros(len(close))
    direction = np.zeros(len(close))
    
    supertrend[0] = upper_band[0]
    direction[0] = 1
    
    for i in range(1, len(close)):
        if lower_band[i] > lower_band[i-1] or close[i-1] < lower_band[i-1]:
            pass
        else:
            lower_band[i] = lower_band[i-1]
        
        if upper_band[i] < upper_band[i-1] or close[i-1] > upper_band[i-1]:
            pass
        else:
            upper_band[i] = upper_band[i-1]
        
        if direction[i-1] == 1:
            if close[i] < lower_band[i]:
                direction[i] = -1
                supertrend[i] = upper_band[i]
            else:
                direction[i] = 1
                supertrend[i] = lower_band[i]
        else:
            if close[i] > upper_band[i]:
                direction[i] = 1
                supertrend[i] = lower_band[i]
            else:
                direction[i] = -1
                supertrend[i] = upper_band[i]
    
    return supertrend, direction


def ichimoku(high, low, close: ArrayLike, 
             tenkan: int = 9, kijun: int = 26, senkou: int = 52) -> dict:
    """Ichimoku Cloud - returns all components."""
    high = np.array(high, dtype=float)
    low = np.array(low, dtype=float)
    close = np.array(close, dtype=float)
    
    def donchian(data, period):
        result = np.full_like(data, np.nan)
        for i in range(period - 1, len(data)):
            result[i] = (np.max(high[i-period+1:i+1]) + np.min(low[i-period+1:i+1])) / 2
        return result
    
    tenkan_sen = donchian(close, tenkan)
    kijun_sen = donchian(close, kijun)
    senkou_a = (tenkan_sen + kijun_sen) / 2
    senkou_b = donchian(close, senkou)
    chikou = close
    
    return {
        'tenkan': tenkan_sen,
        'kijun': kijun_sen,
        'senkou_a': senkou_a,
        'senkou_b': senkou_b,
        'chikou': chikou
    }


def keltner_channels(high, low, close: ArrayLike, 
                     period: int = 20, atr_mult: float = 2.0) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Keltner Channels - returns (upper, middle, lower)."""
    close = np.array(close, dtype=float)
    middle = _ema(close, period)
    atr_val = atr(high, low, close, period)
    
    upper = middle + atr_mult * atr_val
    lower = middle - atr_mult * atr_val
    
    return upper, middle, lower


def _ema(data: np.ndarray, period: int) -> np.ndarray:
    alpha = 2 / (period + 1)
    result = np.zeros_like(data)
    result[0] = data[0]
    for i in range(1, len(data)):
        result[i] = alpha * data[i] + (1 - alpha) * result[i-1]
    return result
