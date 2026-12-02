"""
Supertrend EMA Strategy

Trend following strategy combining Supertrend with EMA confirmation.
"""

from typing import Dict, Any, List
import numpy as np

from ..base_strategy import BaseStrategy, StrategySignal, SignalType, MarketData
from ...indicators import supertrend, ema


class SupertrendEMAStrategy(BaseStrategy):
    """
    Supertrend + EMA Strategy
    
    Entry conditions:
    - Supertrend turns bullish + Price above EMA for LONG
    - Supertrend turns bearish + Price below EMA for SHORT
    
    Exit:
    - Supertrend reversal
    - Stop loss (Supertrend line acts as trailing SL)
    """
    
    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        
        self.st_period = config.get('st_period', 10)
        self.st_multiplier = config.get('st_multiplier', 3.0)
        self.ema_period = config.get('ema_period', 50)
        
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
        
        max_buffer = max(self.st_period, self.ema_period) + 10
        if len(self.close_prices) > max_buffer:
            self.close_prices = self.close_prices[-max_buffer:]
            self.high_prices = self.high_prices[-max_buffer:]
            self.low_prices = self.low_prices[-max_buffer:]
    
    def generate_signals(self) -> List[StrategySignal]:
        signals = []
        
        min_candles = max(self.st_period, self.ema_period) + 2
        if len(self.close_prices) < min_candles:
            return signals
        
        closes = np.array(self.close_prices)
        highs = np.array(self.high_prices)
        lows = np.array(self.low_prices)
        
        # Calculate Supertrend
        st_value, st_direction = supertrend(highs, lows, closes, self.st_period, self.st_multiplier)
        
        # Calculate EMA
        ema_values = ema(closes, self.ema_period)
        
        current_price = closes[-1]
        current_st = st_value[-1]
        current_dir = st_direction[-1]
        prev_dir = st_direction[-2]
        current_ema = ema_values[-1]
        
        self.indicator_values['supertrend'] = current_st
        self.indicator_values['supertrend_direction'] = current_dir
        self.indicator_values['ema'] = current_ema
        
        # Check for Supertrend direction change
        bullish_change = prev_dir < 0 and current_dir > 0
        bearish_change = prev_dir > 0 and current_dir < 0
        
        # Entry signals
        if bullish_change and current_price > current_ema and not self.position:
            signals.append(StrategySignal(
                strategy_id=self.strategy_id,
                instrument_id=self.config.get('instrument_id', 0),
                signal_type=SignalType.LONG,
                price=current_price,
                stop_loss=current_st,
                reason=f"Supertrend bullish, price above EMA{self.ema_period}",
                indicators={'supertrend': current_st, 'ema': current_ema}
            ))
        
        elif bearish_change and current_price < current_ema:
            if self.position and self.position.side == "LONG":
                signals.append(StrategySignal(
                    strategy_id=self.strategy_id,
                    instrument_id=self.position.instrument_id,
                    signal_type=SignalType.EXIT_LONG,
                    price=current_price,
                    reason="Supertrend turned bearish"
                ))
        
        # Use Supertrend as trailing stop for existing positions
        if self.position and self.position.side == "LONG":
            if current_dir > 0:  # Still bullish
                self.position.stop_loss = current_st
        
        return signals


STRATEGY_INFO = {
    'name': 'supertrend_ema',
    'description': 'Supertrend with EMA confirmation',
    'category': 'trend',
    'default_params': {
        'st_period': 10,
        'st_multiplier': 3.0,
        'ema_period': 50
    },
    'min_candles': 60
}
