"""
Momentum Indicators - RSI, MACD, ADX, Stochastic
"""

import numpy as np
from typing import Tuple, Union

ArrayLike = Union[np.ndarray, list]


def rsi(close: ArrayLike, period: int = 14) -> np.ndarray:
    """Relative Strength Index."""
    close = np.array(close, dtype=float)
    delta = np.diff(close)
    delta = np.concatenate([[0], delta])
    
    gain = np.where(delta > 0, delta, 0)
    loss = np.where(delta < 0, -delta, 0)
    
    avg_gain = np.zeros(len(close))
    avg_loss = np.zeros(len(close))
    
    avg_gain[:period] = np.nan
    avg_loss[:period] = np.nan
    
    avg_gain[period] = np.mean(gain[1:period+1])
    avg_loss[period] = np.mean(loss[1:period+1])
    
    for i in range(period + 1, len(close)):
        avg_gain[i] = (avg_gain[i-1] * (period - 1) + gain[i]) / period
        avg_loss[i] = (avg_loss[i-1] * (period - 1) + loss[i]) / period
    
    result = np.full(len(close), np.nan)
    for i in range(period, len(close)):
        if avg_loss[i] == 0:
            if avg_gain[i] > 0:
                result[i] = 100.0
            else:
                result[i] = 50.0
        elif avg_gain[i] == 0:
            result[i] = 0.0
        else:
            rs = avg_gain[i] / avg_loss[i]
            result[i] = 100.0 - (100.0 / (1.0 + rs))
    return result


def macd(close: ArrayLike, fast: int = 12, slow: int = 26, signal: int = 9) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """MACD - returns (macd_line, signal_line, histogram)."""
    close = np.array(close, dtype=float)
    
    ema_fast = _ema(close, fast)
    ema_slow = _ema(close, slow)
    macd_line = ema_fast - ema_slow
    signal_line = _ema(macd_line, signal)
    histogram = macd_line - signal_line
    
    return macd_line, signal_line, histogram


def _ema(data: np.ndarray, period: int) -> np.ndarray:
    """Internal EMA calculation."""
    alpha = 2 / (period + 1)
    result = np.zeros_like(data)
    result[0] = data[0]
    for i in range(1, len(data)):
        result[i] = alpha * data[i] + (1 - alpha) * result[i-1]
    return result


def adx(high: ArrayLike, low: ArrayLike, close: ArrayLike, period: int = 14) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Average Directional Index - returns (adx, plus_di, minus_di)."""
    high = np.array(high, dtype=float)
    low = np.array(low, dtype=float)
    close = np.array(close, dtype=float)
    
    plus_dm = np.zeros(len(close))
    minus_dm = np.zeros(len(close))
    tr = np.zeros(len(close))
    
    for i in range(1, len(close)):
        plus_dm[i] = max(high[i] - high[i-1], 0)
        minus_dm[i] = max(low[i-1] - low[i], 0)
        tr[i] = max(high[i] - low[i], abs(high[i] - close[i-1]), abs(low[i] - close[i-1]))
    
    atr = _ema(tr, period)
    plus_di = 100 * _ema(plus_dm, period) / np.where(atr != 0, atr, 1)
    minus_di = 100 * _ema(minus_dm, period) / np.where(atr != 0, atr, 1)
    
    dx = 100 * np.abs(plus_di - minus_di) / np.where((plus_di + minus_di) != 0, plus_di + minus_di, 1)
    adx_val = _ema(dx, period)
    
    return adx_val, plus_di, minus_di


def stochastic(high: ArrayLike, low: ArrayLike, close: ArrayLike, 
               k_period: int = 14, d_period: int = 3) -> Tuple[np.ndarray, np.ndarray]:
    """Stochastic Oscillator - returns (%K, %D)."""
    high = np.array(high, dtype=float)
    low = np.array(low, dtype=float)
    close = np.array(close, dtype=float)
    
    lowest_low = np.zeros(len(close))
    highest_high = np.zeros(len(close))
    
    for i in range(k_period - 1, len(close)):
        lowest_low[i] = np.min(low[i-k_period+1:i+1])
        highest_high[i] = np.max(high[i-k_period+1:i+1])
    
    k = 100 * (close - lowest_low) / np.where((highest_high - lowest_low) != 0, highest_high - lowest_low, 1)
    k[:k_period-1] = np.nan
    
    d = _ema(k, d_period)
    
    return k, d
