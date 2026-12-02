"""
EMA Crossover Strategy - Trend following with ADX filter
"""

from typing import Dict, Any, List
import numpy as np

from ..base_strategy import BaseStrategy, StrategySignal, SignalType, MarketData
from ...indicators import ema, adx


class EMACrossoverStrategy(BaseStrategy):
    """EMA Crossover Strategy with ADX confirmation."""
    
    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self.fast_period = config.get('fast_period', 9)
        self.slow_period = config.get('slow_period', 21)
        self.adx_threshold = config.get('adx_threshold', 20)
        self.close_prices: List[float] = []
        self.high_prices: List[float] = []
        self.low_prices: List[float] = []
    
    def initialize(self) -> None:
        self.close_prices = []
        self.high_prices = []
        self.low_prices = []
    
    def on_candle(self, candle: MarketData) -> None:
        self.close_prices.append(candle.close)
        self.high_prices.append(candle.high)
        self.low_prices.append(candle.low)
        max_buffer = self.slow_period + 30
        if len(self.close_prices) > max_buffer:
            self.close_prices = self.close_prices[-max_buffer:]
            self.high_prices = self.high_prices[-max_buffer:]
            self.low_prices = self.low_prices[-max_buffer:]
    
    def generate_signals(self) -> List[StrategySignal]:
        signals = []
        if len(self.close_prices) < self.slow_period + 2:
            return signals
        
        closes = np.array(self.close_prices)
        highs = np.array(self.high_prices)
        lows = np.array(self.low_prices)
        
        fast_ema = ema(closes, self.fast_period)
        slow_ema = ema(closes, self.slow_period)
        adx_val, _, _ = adx(highs, lows, closes, 14)
        
        if np.isnan(fast_ema[-1]) or np.isnan(slow_ema[-1]) or np.isnan(adx_val[-1]):
            return signals
        
        bullish_cross = fast_ema[-2] <= slow_ema[-2] and fast_ema[-1] > slow_ema[-1]
        bearish_cross = fast_ema[-2] >= slow_ema[-2] and fast_ema[-1] < slow_ema[-1]
        
        current_price = closes[-1]
        
        if bullish_cross and adx_val[-1] > self.adx_threshold and not self.position:
            atr = self._calc_atr()
            signals.append(StrategySignal(
                strategy_id=self.strategy_id,
                instrument_id=self.config.get('instrument_id', 0),
                signal_type=SignalType.LONG,
                price=current_price,
                stop_loss=current_price - 2*atr,
                target=current_price + 3*atr,
                reason=f"EMA crossover bullish (ADX={adx_val[-1]:.1f})",
                indicators={'fast_ema': fast_ema[-1], 'slow_ema': slow_ema[-1], 'adx': adx_val[-1]}
            ))
        elif bearish_cross and self.position and self.position.side == "LONG":
            signals.append(StrategySignal(
                strategy_id=self.strategy_id,
                instrument_id=self.position.instrument_id,
                signal_type=SignalType.EXIT_LONG,
                price=current_price,
                reason="EMA crossover bearish"
            ))
        return signals
    
    def _calc_atr(self, period: int = 14) -> float:
        if len(self.close_prices) < period + 1:
            return 0
        closes = np.array(self.close_prices)
        highs = np.array(self.high_prices)
        lows = np.array(self.low_prices)
        tr = np.zeros(len(closes))
        tr[0] = highs[0] - lows[0]
        for i in range(1, len(closes)):
            tr[i] = max(highs[i] - lows[i], abs(highs[i] - closes[i-1]), abs(lows[i] - closes[i-1]))
        return np.mean(tr[-period:])


STRATEGY_INFO = {
    'name': 'ema_crossover',
    'description': 'EMA crossover with ADX filter',
    'category': 'trend',
    'default_params': {'fast_period': 9, 'slow_period': 21, 'adx_threshold': 20},
    'min_candles': 50
}
