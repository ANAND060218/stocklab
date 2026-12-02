"""
Open Range Breakout Strategy - First N minutes range breakout
"""

from typing import Dict, Any, List
import numpy as np
from datetime import datetime, time

from ..base_strategy import BaseStrategy, StrategySignal, SignalType, MarketData


class OpenRangeBreakoutStrategy(BaseStrategy):
    """
    Open Range Breakout Strategy
    
    Defines range based on first N minutes of trading.
    Trades breakout above/below this range.
    """
    
    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self.range_minutes = config.get('range_minutes', 15)
        self.breakout_confirm = config.get('breakout_confirm', 2)
        
        self.bars: List[MarketData] = []
        self.range_high: float = None
        self.range_low: float = None
        self.range_set: bool = False
        self.trade_taken: bool = False
    
    def initialize(self) -> None:
        self.bars = []
        self.range_high = None
        self.range_low = None
        self.range_set = False
        self.trade_taken = False
    
    def on_candle(self, candle: MarketData) -> None:
        self.bars.append(candle)
        
        # Set range based on first N bars
        if len(self.bars) == self.range_minutes and not self.range_set:
            highs = [b.high for b in self.bars]
            lows = [b.low for b in self.bars]
            self.range_high = max(highs)
            self.range_low = min(lows)
            self.range_set = True
        
        # Keep reasonable buffer
        if len(self.bars) > 100:
            self.bars = self.bars[-100:]
    
    def generate_signals(self) -> List[StrategySignal]:
        signals = []
        
        if not self.range_set or self.trade_taken:
            return signals
        
        if len(self.bars) < self.range_minutes + self.breakout_confirm:
            return signals
        
        current_bar = self.bars[-1]
        current_price = current_bar.close
        
        self.indicator_values['range_high'] = self.range_high
        self.indicator_values['range_low'] = self.range_low
        
        # Bullish breakout
        if current_price > self.range_high and not self.position:
            self.trade_taken = True
            signals.append(StrategySignal(
                strategy_id=self.strategy_id,
                instrument_id=self.config.get('instrument_id', 0),
                signal_type=SignalType.LONG,
                price=current_price,
                stop_loss=self.range_low,
                target=current_price + (self.range_high - self.range_low),
                reason=f"Breakout above {self.range_high:.2f}",
                indicators={'range_high': self.range_high, 'range_low': self.range_low}
            ))
        
        # Bearish breakout - exit long
        elif current_price < self.range_low and self.position and self.position.side == "LONG":
            signals.append(StrategySignal(
                strategy_id=self.strategy_id,
                instrument_id=self.position.instrument_id,
                signal_type=SignalType.EXIT_LONG,
                price=current_price,
                reason=f"Breakdown below {self.range_low:.2f}"
            ))
        
        return signals


STRATEGY_INFO = {
    'name': 'open_range_breakout',
    'description': f'First N minutes range breakout',
    'category': 'intraday',
    'default_params': {'range_minutes': 15, 'breakout_confirm': 2},
    'min_candles': 20
}
