"""
Volume Indicators - OBV, Volume Profile
"""

import numpy as np
from typing import Union, Dict, List

ArrayLike = Union[np.ndarray, list]


def obv(close: ArrayLike, volume: ArrayLike) -> np.ndarray:
    """On Balance Volume."""
    close = np.array(close, dtype=float)
    volume = np.array(volume, dtype=float)
    
    result = np.zeros(len(close))
    result[0] = volume[0]
    
    for i in range(1, len(close)):
        if close[i] > close[i-1]:
            result[i] = result[i-1] + volume[i]
        elif close[i] < close[i-1]:
            result[i] = result[i-1] - volume[i]
        else:
            result[i] = result[i-1]
    
    return result


def volume_profile(high: ArrayLike, low: ArrayLike, volume: ArrayLike, 
                  price_bins: int = 20) -> Dict[str, np.ndarray]:
    """
    Volume Profile - returns volume at each price level.
    """
    high = np.array(high, dtype=float)
    low = np.array(low, dtype=float)
    volume = np.array(volume, dtype=float)
    
    all_prices = np.concatenate([high, low])
    min_price = np.min(all_prices)
    max_price = np.max(all_prices)
    
    bin_edges = np.linspace(min_price, max_price, price_bins + 1)
    bin_centers = (bin_edges[:-1] + bin_edges[1:]) / 2
    
    volume_at_price = np.zeros(price_bins)
    
    for i in range(len(high)):
        candle_range = high[i] - low[i]
        if candle_range == 0:
            price_idx = np.argmin(np.abs(bin_centers - low[i]))
            volume_at_price[price_idx] += volume[i]
        else:
            # Distribute volume across price range
            for j in range(price_bins):
                if bin_edges[j] <= high[i] and bin_edges[j+1] >= low[i]:
                    overlap = min(high[i], bin_edges[j+1]) - max(low[i], bin_edges[j])
                    volume_at_price[j] += volume[i] * (overlap / candle_range)
    
    return {
        'price_levels': bin_centers,
        'volume': volume_at_price,
        'poc': bin_centers[np.argmax(volume_at_price)]  # Point of Control
    }


def volume_sma(volume: ArrayLike, period: int) -> np.ndarray:
    """Volume Simple Moving Average."""
    volume = np.array(volume, dtype=float)
    result = np.full_like(volume, np.nan)
    
    for i in range(period - 1, len(volume)):
        result[i] = np.mean(volume[i-period+1:i+1])
    
    return result


def relative_volume(volume: ArrayLike, period: int = 20) -> np.ndarray:
    """Relative Volume compared to average."""
    volume = np.array(volume, dtype=float)
    avg_vol = volume_sma(volume, period)
    
    result = np.where(avg_vol > 0, volume / avg_vol, 1.0)
    return result
