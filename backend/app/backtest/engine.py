"""Backtest Engine"""
import logging
from datetime import datetime
from typing import Dict, List, Any
from dataclasses import dataclass
import numpy as np

logger = logging.getLogger(__name__)


@dataclass
class BacktestTrade:
    entry_time: datetime
    entry_price: float
    exit_time: datetime
    exit_price: float
    quantity: int
    pnl: float
    exit_reason: str


@dataclass  
class BacktestSummary:
    total_trades: int
    winning_trades: int
    win_rate: float
    profit_factor: float
    total_pnl: float
    max_drawdown: float
    sharpe_ratio: float


class BacktestEngine:
    """Event-driven backtesting."""
    
    def __init__(self):
        self.trades: List[BacktestTrade] = []
        self.equity: List[float] = []
    
    async def run_backtest(self, strategy_class, candles, 
                          initial_capital: float = 100000,
                          params: Dict[str, Any] = None) -> BacktestSummary:
        params = params or {}
        self.trades = []
        self.equity = [initial_capital]
        capital = initial_capital
        
        from ..strategies.base_strategy import SignalType
        
        config = {'strategy_id': 'backtest', 'instrument_id': 1, **params}
        strategy = strategy_class(config)
        strategy.initialize()
        
        position = None
        
        for i in range(len(candles)):
            row = candles.iloc[i]
            
            from ..strategies.base_strategy import MarketData
            md = MarketData(
                timestamp=row.get('timestamp', datetime.now()),
                open=row['open'], high=row['high'], low=row['low'],
                close=row['close'], volume=row['volume']
            )
            
            strategy.on_candle(md)
            signals = strategy.generate_signals()
            
            for signal in signals:
                if signal.signal_type == SignalType.LONG and not position:
                    position = {'entry_price': row['close'], 'entry_idx': i}
                elif signal.signal_type == SignalType.EXIT_LONG and position:
                    pnl = row['close'] - position['entry_price']
                    self.trades.append(BacktestTrade(
                        entry_time=candles.index[position['entry_idx']],
                        entry_price=position['entry_price'],
                        exit_time=row.get('timestamp', datetime.now()),
                        exit_price=row['close'], quantity=1,
                        pnl=pnl, exit_reason=signal.reason
                    ))
                    capital += pnl
                    self.equity.append(capital)
                    position = None
        
        return self._calculate_summary(initial_capital)
    
    def _calculate_summary(self, initial: float) -> BacktestSummary:
        if not self.trades:
            return BacktestSummary(0, 0, 0, 0, 0, 0, 0)
        
        winners = [t for t in self.trades if t.pnl > 0]
        total_wins = sum(t.pnl for t in winners)
        total_losses = abs(sum(t.pnl for t in self.trades if t.pnl <= 0))
        
        equity_arr = np.array(self.equity)
        cummax = np.maximum.accumulate(equity_arr)
        drawdown = (equity_arr - cummax) / cummax * 100
        max_dd = abs(np.min(drawdown)) if len(drawdown) > 0 else 0
        
        returns = np.diff(equity_arr) / equity_arr[:-1]
        sharpe = np.mean(returns) / np.std(returns) * np.sqrt(252) if len(returns) > 1 else 0
        
        return BacktestSummary(
            total_trades=len(self.trades),
            winning_trades=len(winners),
            win_rate=len(winners)/len(self.trades)*100,
            profit_factor=total_wins/total_losses if total_losses > 0 else 99,
            total_pnl=equity_arr[-1] - initial,
            max_drawdown=max_dd,
            sharpe_ratio=sharpe
        )
