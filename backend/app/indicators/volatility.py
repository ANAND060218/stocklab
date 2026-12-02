"""
Volatility Indicators - Bollinger, ATR, Historical Volatility
"""

import numpy as np
from typing import Tuple, Union

ArrayLike = Union[np.ndarray, list]


def bollinger_bands(close: ArrayLike, period: int = 20, 
                    std_dev: float = 2.0) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Bollinger Bands - returns (upper, middle, lower)."""
    close = np.array(close, dtype=float)
    
    middle = np.full_like(close, np.nan)
    std = np.full_like(close, np.nan)
    
    for i in range(period - 1, len(close)):
        middle[i] = np.mean(close[i-period+1:i+1])
        std[i] = np.std(close[i-period+1:i+1], ddof=1)
    
    upper = middle + std_dev * std
    lower = middle - std_dev * std
    
    return upper, middle, lower


def bollinger_width(close: ArrayLike, period: int = 20) -> np.ndarray:
    """Bollinger Band Width - measure of volatility."""
    upper, middle, lower = bollinger_bands(close, period)
    return np.where(middle > 0, (upper - lower) / middle * 100, 0)


def percent_b(close: ArrayLike, period: int = 20) -> np.ndarray:
    """%B indicator - where price is relative to Bollinger Bands."""
    close = np.array(close, dtype=float)
    upper, middle, lower = bollinger_bands(close, period)
    
    return np.where((upper - lower) > 0, (close - lower) / (upper - lower) * 100, 50)


def historical_volatility(close: ArrayLike, period: int = 20, 
                          trading_periods: int = 252) -> np.ndarray:
    """Historical Volatility (annualized)."""
    close = np.array(close, dtype=float)
    log_returns = np.log(close[1:] / close[:-1])
    log_returns = np.concatenate([[0], log_returns])
    
    hv = np.full_like(close, np.nan)
    
    for i in range(period, len(close)):
        hv[i] = np.std(log_returns[i-period+1:i+1], ddof=1) * np.sqrt(trading_periods) * 100
    
    return hv


def volatility_ratio(close: ArrayLike, short_period: int = 5, 
                     long_period: int = 20) -> np.ndarray:
    """Ratio of short-term to long-term volatility."""
    close = np.array(close, dtype=float)
    
    short_vol = np.full_like(close, np.nan)
    long_vol = np.full_like(close, np.nan)
    
    log_returns = np.log(close[1:] / close[:-1])
    log_returns = np.concatenate([[0], log_returns])
    
    for i in range(long_period, len(close)):
        short_vol[i] = np.std(log_returns[i-short_period+1:i+1])
        long_vol[i] = np.std(log_returns[i-long_period+1:i+1])
    
    return np.where(long_vol > 0, short_vol / long_vol, 1)
