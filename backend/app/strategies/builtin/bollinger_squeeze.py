"""
Bollinger Squeeze Strategy - Volatility breakout
"""

from typing import Dict, Any, List
import numpy as np

from ..base_strategy import BaseStrategy, StrategySignal, SignalType, MarketData
from ...indicators import bollinger_bands, keltner_channels


class BollingerSqueezeStrategy(BaseStrategy):
    """
    Bollinger Squeeze Strategy
    
    Detects periods of low volatility (squeeze) and trades the breakout.
    BB inside KC = squeeze
    Breakout direction determines trade
    """
    
    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self.bb_period = config.get('bb_period', 20)
        self.bb_std = config.get('bb_std', 2.0)
        self.kc_period = config.get('kc_period', 20)
        self.kc_mult = config.get('kc_mult', 1.5)
        
        self.close_prices: List[float] = []
        self.high_prices: List[float] = []
        self.low_prices: List[float] = []
        self.squeeze_history: List[int] = []
    
    def initialize(self) -> None:
        self.close_prices = []
        self.high_prices = []
        self.low_prices = []
        self.squeeze_history = []
    
    def on_candle(self, candle: MarketData) -> None:
        self.close_prices.append(candle.close)
        self.high_prices.append(candle.high)
        self.low_prices.append(candle.low)
        
        max_buffer = self.bb_period + 30
        if len(self.close_prices) > max_buffer:
            self.close_prices = self.close_prices[-max_buffer:]
            self.high_prices = self.high_prices[-max_buffer:]
            self.low_prices = self.low_prices[-max_buffer:]
    
    def generate_signals(self) -> List[StrategySignal]:
        signals = []
        
        if len(self.close_prices) < self.bb_period + 2:
            return signals
        
        closes = np.array(self.close_prices)
        highs = np.array(self.high_prices)
        lows = np.array(self.low_prices)
        
        bb_upper, bb_middle, bb_lower = bollinger_bands(closes, self.bb_period, self.bb_std)
        kc_upper, kc_middle, kc_lower = keltner_channels(highs, lows, closes, self.kc_period, self.kc_mult)
        
        if np.isnan(bb_upper[-1]) or np.isnan(kc_upper[-1]):
            return signals
        
        # Squeeze: BB bands inside KC bands
        in_squeeze = (bb_upper[-1] < kc_upper[-1]) and (bb_lower[-1] > kc_lower[-1])
        was_in_squeeze = (bb_upper[-2] < kc_upper[-2]) and (bb_lower[-2] > kc_lower[-2])
        
        self.squeeze_history.append(1 if in_squeeze else 0)
        if len(self.squeeze_history) > 20:
            self.squeeze_history = self.squeeze_history[-20:]
        
        current_price = closes[-1]
        
        self.indicator_values['bb_upper'] = bb_upper[-1]
        self.indicator_values['bb_lower'] = bb_lower[-1]
        self.indicator_values['kc_upper'] = kc_upper[-1]
        self.indicator_values['kc_lower'] = kc_lower[-1]
        self.indicator_values['squeeze'] = in_squeeze
        
        # Breakout from squeeze
        if was_in_squeeze and not in_squeeze:
            # Bullish breakout
            if current_price > bb_upper[-1] and not self.position:
                signals.append(StrategySignal(
                    strategy_id=self.strategy_id,
                    instrument_id=self.config.get('instrument_id', 0),
                    signal_type=SignalType.LONG,
                    price=current_price,
                    stop_loss=bb_middle[-1],
                    target=current_price + (bb_upper[-1] - bb_lower[-1]),
                    reason="Bollinger squeeze breakout bullish",
                    indicators={'squeeze': False, 'bb_width': bb_upper[-1] - bb_lower[-1]}
                ))
            # Bearish breakout
            elif current_price < bb_lower[-1] and self.position and self.position.side == "LONG":
                signals.append(StrategySignal(
                    strategy_id=self.strategy_id,
                    instrument_id=self.position.instrument_id,
                    signal_type=SignalType.EXIT_LONG,
                    price=current_price,
                    reason="Bollinger squeeze breakdown"
                ))
        
        return signals


STRATEGY_INFO = {
    'name': 'bollinger_squeeze',
    'description': 'Bollinger/Keltner squeeze breakout',
    'category': 'volatility',
    'default_params': {'bb_period': 20, 'bb_std': 2.0, 'kc_period': 20, 'kc_mult': 1.5},
    'min_candles': 50
}
