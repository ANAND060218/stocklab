"""
RSI Reversal Strategy

Mean reversion strategy using RSI oversold/overbought levels.
"""

from typing import Dict, Any, List
import numpy as np

from ..base_strategy import BaseStrategy, StrategySignal, SignalType, MarketData
from ...indicators import rsi


class RSIReversalStrategy(BaseStrategy):
    """
    RSI Reversal Strategy
    
    Entry conditions:
    - RSI < oversold level + bullish confirmation for LONG
    - RSI > overbought level + bearish confirmation for SHORT
    
    Exit:
    - RSI reaches opposite extreme
    - Stop loss, Target
    """
    
    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        
        self.rsi_period = config.get('rsi_period', 14)
        self.oversold = config.get('oversold', 30)
        self.overbought = config.get('overbought', 70)
        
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
        
        max_buffer = self.rsi_period + 50
        if len(self.close_prices) > max_buffer:
            self.close_prices = self.close_prices[-max_buffer:]
            self.high_prices = self.high_prices[-max_buffer:]
            self.low_prices = self.low_prices[-max_buffer:]
    
    def generate_signals(self) -> List[StrategySignal]:
        signals = []
        
        if len(self.close_prices) < self.rsi_period + 5:
            return signals
        
        closes = np.array(self.close_prices)
        
        # Calculate RSI
        rsi_values = rsi(closes, self.rsi_period)
        
        current_rsi = rsi_values[-1]
        prev_rsi = rsi_values[-2]
        current_price = closes[-1]
        
        self.indicator_values['rsi'] = current_rsi
        
        # Check for oversold reversal
        oversold_reversal = prev_rsi < self.oversold and current_rsi > self.oversold
        overbought_reversal = prev_rsi > self.overbought and current_rsi < self.overbought
        
        # Generate signals
        if oversold_reversal and not self.position:
            atr = self._calculate_atr()
            signals.append(StrategySignal(
                strategy_id=self.strategy_id,
                instrument_id=self.config.get('instrument_id', 0),
                signal_type=SignalType.LONG,
                price=current_price,
                stop_loss=current_price - 2 * atr,
                target=current_price + 2 * atr,
                reason=f"RSI oversold reversal ({current_rsi:.1f})",
                indicators={'rsi': current_rsi}
            ))
        
        elif overbought_reversal and self.position and self.position.side == "LONG":
            signals.append(StrategySignal(
                strategy_id=self.strategy_id,
                instrument_id=self.position.instrument_id,
                signal_type=SignalType.EXIT_LONG,
                price=current_price,
                reason=f"RSI overbought exit ({current_rsi:.1f})"
            ))
        
        return signals
    
    def _calculate_atr(self, period: int = 14) -> float:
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
    'name': 'rsi_reversal',
    'description': 'RSI oversold/overbought mean reversion',
    'category': 'reversal',
    'default_params': {
        'rsi_period': 14,
        'oversold': 30,
        'overbought': 70
    },
    'min_candles': 50
}
