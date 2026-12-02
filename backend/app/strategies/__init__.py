# Strategies module
from .base_strategy import BaseStrategy, StrategySignal, SignalType, Position, MarketData
from .strategy_registry import registry, get_registry
from .builtin import BUILTIN_STRATEGIES

_strategies_registered = False

def register_builtin_strategies():
    global _strategies_registered
    if _strategies_registered:
        return
    for name, cls, info in BUILTIN_STRATEGIES:
        registry.register(name=name, strategy_class=cls, description=info.get('description', ''), category=info.get('category', 'custom'), default_params=info.get('default_params', {}), min_candles=info.get('min_candles', 50))
    _strategies_registered = True

__all__ = ['BaseStrategy', 'StrategySignal', 'SignalType', 'registry', 'register_builtin_strategies']
