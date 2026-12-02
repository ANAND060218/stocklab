"""
VWAP Bounce Strategy - Intraday mean reversion from VWAP
"""

from typing import Dict, Any, List
import numpy as np

from ..base_strategy import BaseStrategy, StrategySignal, SignalType, MarketData
from ...indicators import vwap, bollinger_bands


class VWAPBounceStrategy(BaseStrategy):
    """Price bounce off VWAP with Bollinger confirmation."""
    
    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self.bb_period = config.get('bb_period', 20)
        self.bb_std = config.get('bb_std', 2.0)
        self.close_prices: List[float] = []
        self.high_prices: List[float] = []
        self.low_prices: List[float] = []
        self.volumes: List[float] = []
    
    def initialize(self) -> None:
        self.close_prices = []
        self.high_prices = []
        self.low_prices = []
        self.volumes = []
    
    def on_candle(self, candle: MarketData) -> None:
        self.close_prices.append(candle.close)
        self.high_prices.append(candle.high)
        self.low_prices.append(candle.low)
        self.volumes.append(candle.volume)
        max_buffer = self.bb_period + 30
        if len(self.close_prices) > max_buffer:
            self.close_prices = self.close_prices[-max_buffer:]
            self.high_prices = self.high_prices[-max_buffer:]
            self.low_prices = self.low_prices[-max_buffer:]
            self.volumes = self.volumes[-max_buffer:]
    
    def generate_signals(self) -> List[StrategySignal]:
        signals = []
        if len(self.close_prices) < self.bb_period + 2:
            return signals
        
        closes = np.array(self.close_prices)
        highs = np.array(self.high_prices)
        lows = np.array(self.low_prices)
        volumes = np.array(self.volumes)
        
        vwap_val = vwap(highs, lows, closes, volumes)
        upper, middle, lower = bollinger_bands(closes, self.bb_period, self.bb_std)
        
        current_price = closes[-1]
        current_vwap = vwap_val[-1]
        
        if np.isnan(current_vwap) or np.isnan(upper[-1]):
            return signals
        
        self.indicator_values['vwap'] = current_vwap
        self.indicator_values['bb_upper'] = upper[-1]
        self.indicator_values['bb_lower'] = lower[-1]
        
        # Price near VWAP from below - bounce long
        near_vwap_from_below = closes[-2] < current_vwap and current_price > current_vwap * 0.998
        # Price near VWAP from above - bounce short
        near_vwap_from_above = closes[-2] > current_vwap and current_price < current_vwap * 1.002
        
        if near_vwap_from_below and not self.position:
            signals.append(StrategySignal(
                strategy_id=self.strategy_id,
                instrument_id=self.config.get('instrument_id', 0),
                signal_type=SignalType.LONG,
                price=current_price,
                stop_loss=lower[-1],
                target=upper[-1],
                reason="VWAP bounce from below",
                indicators={'vwap': current_vwap, 'price': current_price}
            ))
        elif near_vwap_from_above and self.position and self.position.side == "LONG":
            signals.append(StrategySignal(
                strategy_id=self.strategy_id,
                instrument_id=self.position.instrument_id,
                signal_type=SignalType.EXIT_LONG,
                price=current_price,
                reason="VWAP rejection"
            ))
        
        return signals


STRATEGY_INFO = {
    'name': 'vwap_bounce',
    'description': 'VWAP bounce mean reversion',
    'category': 'intraday',
    'default_params': {'bb_period': 20, 'bb_std': 2.0},
    'min_candles': 50
}
