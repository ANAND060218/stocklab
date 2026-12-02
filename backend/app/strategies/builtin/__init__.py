"""
Built-in Strategy Library

All registered strategies are available here.
"""

from .ema_crossover import EMACrossoverStrategy, STRATEGY_INFO as EMA_INFO
from .supertrend_ema import SupertrendEMAStrategy, STRATEGY_INFO as ST_EMA_INFO
from .rsi_reversal import RSIReversalStrategy, STRATEGY_INFO as RSI_INFO
from .vwap_bounce import VWAPBounceStrategy, STRATEGY_INFO as VWAP_INFO
from .breakout import BreakoutStrategy, STRATEGY_INFO as BRK_INFO
from .oi_buildup import OIBuildupStrategy, STRATEGY_INFO as OI_INFO
from .bollinger_squeeze import BollingerSqueezeStrategy, STRATEGY_INFO as BB_INFO
from .open_range_breakout import OpenRangeBreakoutStrategy, STRATEGY_INFO as ORB_INFO

# Strategy list
BUILTIN_STRATEGIES = [
    ('ema_crossover', EMACrossoverStrategy, EMA_INFO),
    ('supertrend_ema', SupertrendEMAStrategy, ST_EMA_INFO),
    ('rsi_reversal', RSIReversalStrategy, RSI_INFO),
    ('vwap_bounce', VWAPBounceStrategy, VWAP_INFO),
    ('breakout', BreakoutStrategy, BRK_INFO),
    ('oi_buildup', OIBuildupStrategy, OI_INFO),
    ('bollinger_squeeze', BollingerSqueezeStrategy, BB_INFO),
    ('open_range_breakout', OpenRangeBreakoutStrategy, ORB_INFO),
]

__all__ = [
    'EMACrossoverStrategy', 'SupertrendEMAStrategy', 'RSIReversalStrategy',
    'VWAPBounceStrategy', 'BreakoutStrategy', 'OIBuildupStrategy',
    'BollingerSqueezeStrategy', 'OpenRangeBreakoutStrategy',
    'BUILTIN_STRATEGIES'
]
