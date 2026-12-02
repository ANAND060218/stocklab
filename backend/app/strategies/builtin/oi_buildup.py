"""
OI Buildup Strategy - Open Interest based signal generation
"""

from typing import Dict, Any, List
import numpy as np

from ..base_strategy import BaseStrategy, StrategySignal, SignalType, MarketData


class OIBuildupStrategy(BaseStrategy):
    """
    OI Buildup Strategy
    
    Analyzes Change in OI patterns:
    - Long Buildup: Price Up, OI Up (Bullish)
    - Short Buildup: Price Down, OI Up (Bearish)
    - Short Covering: Price Up, OI Down (Bullish)
    - Long Unwinding: Price Down, OI Down (Bearish)
    """
    
    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self.oi_threshold = config.get('oi_threshold', 10000)
        self.price_change_pct = config.get('price_change_pct', 0.5)
        
        self.close_prices: List[float] = []
        self.oi_values: List[float] = []
        self.volume_values: List[float] = []
    
    def initialize(self) -> None:
        self.close_prices = []
        self.oi_values = []
        self.volume_values = []
    
    def on_candle(self, candle: MarketData) -> None:
        self.close_prices.append(candle.close)
        self.oi_values.append(candle.oi if candle.oi else 0)
        self.volume_values.append(candle.volume)
        
        if len(self.close_prices) > 100:
            self.close_prices = self.close_prices[-100:]
            self.oi_values = self.oi_values[-100:]
            self.volume_values = self.volume_values[-100:]
    
    def generate_signals(self) -> List[StrategySignal]:
        signals = []
        
        if len(self.close_prices) < 2:
            return signals
        
        current_price = self.close_prices[-1]
        prev_price = self.close_prices[-2]
        current_oi = self.oi_values[-1] if self.oi_values[-1] > 0 else self.oi_values[-2]
        prev_oi = self.oi_values[-2] if len(self.oi_values) > 2 else current_oi
        
        price_change = ((current_price - prev_price) / prev_price) * 100 if prev_price > 0 else 0
        oi_change = current_oi - prev_oi
        
        self.indicator_values['price_change_pct'] = price_change
        self.indicator_values['oi_change'] = oi_change
        self.indicator_values['current_oi'] = current_oi
        
        # Classify pattern
        if abs(oi_change) > self.oi_threshold:
            # Long Buildup
            if price_change > self.price_change_pct and oi_change > 0:
                if not self.position:
                    signals.append(StrategySignal(
                        strategy_id=self.strategy_id,
                        instrument_id=self.config.get('instrument_id', 0),
                        signal_type=SignalType.LONG,
                        price=current_price,
                        stop_loss=current_price * 0.98,
                        target=current_price * 1.02,
                        reason=f"Long Buildup: Price +{price_change:.2f}%, OI +{oi_change:,.0f}",
                        indicators={'oi_change': oi_change, 'price_change': price_change}
                    ))
            
            # Short Covering
            elif price_change > self.price_change_pct and oi_change < 0:
                if not self.position:
                    signals.append(StrategySignal(
                        strategy_id=self.strategy_id,
                        instrument_id=self.config.get('instrument_id', 0),
                        signal_type=SignalType.LONG,
                        price=current_price,
                        stop_loss=current_price * 0.98,
                        target=current_price * 1.02,
                        reason=f"Short Covering: Price +{price_change:.2f}%, OI -{abs(oi_change):,.0f}",
                        indicators={'oi_change': oi_change, 'price_change': price_change}
                    ))
            
            # Short Buildup - exit long positions
            elif price_change < -self.price_change_pct and oi_change > 0:
                if self.position and self.position.side == "LONG":
                    signals.append(StrategySignal(
                        strategy_id=self.strategy_id,
                        instrument_id=self.position.instrument_id,
                        signal_type=SignalType.EXIT_LONG,
                        price=current_price,
                        reason=f"Short Buildup detected: Price {price_change:.2f}%, OI +{oi_change:,.0f}"
                    ))
        
        return signals


STRATEGY_INFO = {
    'name': 'oi_buildup',
    'description': 'Open Interest buildup/withdrawal analysis',
    'category': 'options',
    'default_params': {'oi_threshold': 10000, 'price_change_pct': 0.5},
    'min_candles': 10
}
