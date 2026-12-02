"""
Breakout Strategy - Previous day high/low breakout with volume
"""

from typing import Dict, Any, List
import numpy as np

from ..base_strategy import BaseStrategy, StrategySignal, SignalType, MarketData
from ...indicators import relative_volume


class BreakoutStrategy(BaseStrategy):
    """Breakout from previous day high/low with volume confirmation."""
    
    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self.volume_mult = config.get('volume_mult', 1.5)
        self.lookback = config.get('lookback', 20)
        self.close_prices: List[float] = []
        self.high_prices: List[float] = []
        self.low_prices: List[float] = []
        self.volumes: List[float] = []
        self.prev_high: float = None
        self.prev_low: float = None
    
    def initialize(self) -> None:
        self.close_prices = []
        self.high_prices = []
        self.low_prices = []
        self.volumes = []
        self.prev_high = None
        self.prev_low = None
    
    def on_candle(self, candle: MarketData) -> None:
        self.close_prices.append(candle.close)
        self.high_prices.append(candle.high)
        self.low_prices.append(candle.low)
        self.volumes.append(candle.volume)
        
        # Update previous day levels (simplified - in production use actual day boundaries)
        if len(self.high_prices) >= self.lookback:
            self.prev_high = np.max(self.high_prices[-self.lookback:-1])
            self.prev_low = np.min(self.low_prices[-self.lookback:-1])
        
        max_buffer = self.lookback + 30
        if len(self.close_prices) > max_buffer:
            self.close_prices = self.close_prices[-max_buffer:]
            self.high_prices = self.high_prices[-max_buffer:]
            self.low_prices = self.low_prices[-max_buffer:]
            self.volumes = self.volumes[-max_buffer:]
    
    def generate_signals(self) -> List[StrategySignal]:
        signals = []
        
        if len(self.close_prices) < self.lookback or not self.prev_high:
            return signals
        
        closes = np.array(self.close_prices)
        volumes = np.array(self.volumes)
        
        current_price = closes[-1]
        current_vol = volumes[-1]
        avg_vol = np.mean(volumes[-self.lookback:])
        rel_vol = current_vol / avg_vol if avg_vol > 0 else 1
        
        self.indicator_values['prev_high'] = self.prev_high
        self.indicator_values['prev_low'] = self.prev_low
        self.indicator_values['rel_volume'] = rel_vol
        
        # Breakout above previous high with volume
        if current_price > self.prev_high and rel_vol > self.volume_mult and not self.position:
            signals.append(StrategySignal(
                strategy_id=self.strategy_id,
                instrument_id=self.config.get('instrument_id', 0),
                signal_type=SignalType.LONG,
                price=current_price,
                stop_loss=self.prev_high * 0.99,
                target=current_price + (current_price - self.prev_low),
                reason=f"Breakout above {self.prev_high:.2f} with {rel_vol:.1f}x volume",
                indicators={'prev_high': self.prev_high, 'rel_volume': rel_vol}
            ))
        
        # Exit on breakdown below previous low
        elif current_price < self.prev_low and self.position and self.position.side == "LONG":
            signals.append(StrategySignal(
                strategy_id=self.strategy_id,
                instrument_id=self.position.instrument_id,
                signal_type=SignalType.EXIT_LONG,
                price=current_price,
                reason="Breakdown below previous low"
            ))
        
        return signals


STRATEGY_INFO = {
    'name': 'breakout',
    'description': 'Previous day H/L breakout with volume',
    'category': 'momentum',
    'default_params': {'volume_mult': 1.5, 'lookback': 20},
    'min_candles': 30
}
