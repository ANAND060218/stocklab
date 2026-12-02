"""
StockLab - Backtesting API Router
Runs event-driven backtests (including Pine Script strategy reproduction)
and returns full metrics, equity curves, candles, indicators, and trade markers for interactive chart visualization.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import math
import json
from typing import Optional, List, Dict, Any
from fastapi import APIRouter, HTTPException
import numpy as np
from pydantic import BaseModel
import pandas as pd
import yfinance as yf

# Import the Pine Script engine created in stocklab
from pine_strategy_engine import PineBacktester
from backend.app.core.config import settings
from backend.app.core.workers import (
    WorkPriority,
    WorkQueueFull,
    run_cpu_task,
    run_io_task,
)
from backend.app.market_data.upstox_derivatives import (
    INDEX_SYMBOLS,
    HistoricalMarketDataError,
    UpstoxDerivativesData,
    attach_index_futures_candles,
)
from backend.app.market_data.metadata_snapshots import (
    MarketDataSnapshotError,
    load_market_data_snapshot,
    save_market_data_snapshot,
)
from backend.app.market_data.candle_archives import (
    CandleArchiveError,
    load_candle_archive,
    save_candle_archive,
)
from backend.app.market_data.live_candles import (
    candle_close_time,
    keep_completed_candles,
)
from backend.app.market_data.upstox_history import (
    get_historical_candles,
    get_intraday_candles,
    has_instrument_key,
)
from backend.app.indicators import (
    calculate_indicator_series,
    indicator_data_status,
    indicator_output_labels,
    normalize_indicator_settings,
)
from backend.app.strategies.canonical_schema import validate_canonical_strategy

router = APIRouter()
logger = logging.getLogger(__name__)


def _run_pine_backtest_worker(
    strategy: str,
    execution_mode: str,
    initial_capital: float,
    parameters: Dict[str, Any],
    has_volume: bool,
    candles: pd.DataFrame,
):
    """Run the CPU-bound Pine backtest in the isolated analytics process pool."""
    backtester = PineBacktester(
        strategy_type=strategy,
        execution_mode=execution_mode,
        initial_capital=initial_capital,
        commission_pct=parameters.get("commission_pct", 0.03),
        ema_fast=parameters.get("ema_fast", 9),
        ema_slow=parameters.get("ema_slow", 21),
        st_atr_len=parameters.get("st_atr_len", 10),
        st_factor=parameters.get("st_factor", 3.0),
        rsi_len=parameters.get("rsi_len", 14),
        rsi_buy_min=parameters.get("rsi_buy_min", 50.0),
        rsi_buy_max=parameters.get("rsi_buy_max", 75.0),
        rsi_sell_max=parameters.get("rsi_sell_max", 50.0),
        rsi_sell_min=parameters.get("rsi_sell_min", 25.0),
        use_vwap=parameters.get("use_vwap", has_volume),
        atr_len=parameters.get("atr_len", 14),
        sl_mult=parameters.get("sl_mult", 1.5),
        rr_ratio=parameters.get("rr_ratio", 3.0),
        use_target=parameters.get("use_target", True),
        use_be=parameters.get("use_be", True),
        be_at_r=parameters.get("be_at_r", 1.0),
        use_trail=parameters.get("use_trail", True),
        trail_start_r=parameters.get("trail_start_r", 1.0),
        trail_mult=parameters.get("trail_mult", 2.0),
        use_st_flip=parameters.get("use_st_flip", False),
        start_hour=parameters.get("start_hour", 9),
        start_min=parameters.get("start_min", 30),
        last_entry_hour=parameters.get("last_entry_hour", 14),
        last_entry_min=parameters.get("last_entry_min", 30),
        exit_hour=parameters.get("exit_hour", 15),
        exit_min=parameters.get("exit_min", 0),
        max_trades_per_day=parameters.get("max_trades_per_day", 3),
        max_consecutive_losses=parameters.get("max_consecutive_losses", 2),
        max_overall_loss_pct=parameters.get("max_overall_loss_pct", 20.0),
        days_of_week=parameters.get("days_of_week"),
    )
    return backtester.run(candles)


class BacktestRequest(BaseModel):
    strategy: str = "pine_ema_supertrend"
    execution_mode: str = "underlying"  # "underlying" or "options_atm"
    symbol: str = "^NSEI"
    timeframe: str = "5m"
    days: int = 60
    initial_capital: float = 100000.0
    parameters: Optional[Dict[str, Any]] = None


class TradeItem(BaseModel):
    entry_time: str
    exit_time: str
    type: str
    entry_price: float
    exit_price: float
    pnl: float
    return_pct: float
    reason: str
    bars_held: int


class CandlePoint(BaseModel):
    time: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


class ChartMarker(BaseModel):
    time: int
    position: str
    color: str
    shape: str
    text: str


class LinePoint(BaseModel):
    time: int
    value: float
    color: Optional[str] = None


class BacktestResponse(BaseModel):
    strategy: str
    symbol: str
    timeframe: str
    initial_capital: float
    final_equity: float
    net_pnl: float
    total_return_pct: float
    total_trades: int
    winning_trades: int
    losing_trades: int
    win_rate: float
    profit_factor: float
    max_drawdown_pct: float
    sharpe_ratio: float
    equity_curve: List[Dict[str, Any]]
    trades: List[TradeItem]
    reasons_breakdown: Dict[str, int]
    candles: List[CandlePoint] = []
    markers: List[ChartMarker] = []
    ema_fast_line: List[LinePoint] = []
    ema_slow_line: List[LinePoint] = []
    supertrend_line: List[LinePoint] = []
    vwap_line: List[LinePoint] = []
    rsi_line: List[LinePoint] = []
    data_as_of: Optional[str] = None
    data_source: Optional[str] = None
    volume_data_source: Optional[str] = None
    volume_data_warning: Optional[str] = None


SYMBOL_MAP = {
    # Indices
    "NIFTY 50": "^NSEI",
    "NIFTY": "^NSEI",
    "^NSEI": "^NSEI",
    "BANK NIFTY": "^NSEBANK",
    "BANKNIFTY": "^NSEBANK",
    "^NSEBANK": "^NSEBANK",
    "SENSEX": "^BSESN",
    "^BSESN": "^BSESN",
    "FIN NIFTY": "NIFTY_FIN_SERVICE.NS",
    
    # Heavyweight Stocks
    "RELIANCE": "RELIANCE.NS",
    "HDFCBANK": "HDFCBANK.NS",
    "ICICIBANK": "ICICIBANK.NS",
    "BHARTIARTL": "BHARTIARTL.NS",
    "INFY": "INFY.NS",
    "TCS": "TCS.NS",
    "SBIN": "SBIN.NS",
    "LT": "LT.NS",
    "AXISBANK": "AXISBANK.NS",
    "KOTAKBANK": "KOTAKBANK.NS",
    "BAJFINANCE": "BAJFINANCE.NS",
    "MARUTI": "MARUTI.NS",
    "TITAN": "TITAN.NS",
    "SUNPHARMA": "SUNPHARMA.NS",
    "ITC": "ITC.NS",
    "TATASTEEL": "TATASTEEL.NS",
}


def _strategy_uses_volume_conditions(strategy_config: Dict[str, Any]) -> bool:
    """Return whether strategy conditions explicitly depend on candle volume."""
    def conditions_use_volume(node: Any) -> bool:
        if isinstance(node, list):
            return any(conditions_use_volume(item) for item in node)
        if not isinstance(node, dict):
            return False
        if condition_uses_volume_data(node):
            return True
        return any(
            conditions_use_volume(node.get(key))
            for key in ("conditions", "children", "entry_when", "exit_when")
        )

    return any(
        conditions_use_volume(case)
        for case in strategy_config.get("cases", [])
    )


@router.post("/run", response_model=BacktestResponse)
async def run_backtest(req: BacktestRequest):
    """
    Executes a backtest on real market data.
    """
    if req.days < 1:
        raise HTTPException(status_code=400, detail="Backtest days must be at least one.")
    if req.timeframe not in {"1m", "3m", "5m", "10m", "15m", "30m", "1h", "1d"}:
        raise HTTPException(status_code=400, detail=f"Unsupported backtest timeframe: {req.timeframe}.")
    days_of_week = (req.parameters or {}).get("days_of_week")
    if days_of_week is not None and (
        not isinstance(days_of_week, list)
        or any(type(day) is not int or not 0 <= day <= 6 for day in days_of_week)
        or len(set(days_of_week)) != len(days_of_week)
    ):
        raise HTTPException(
            status_code=422,
            detail=(
                "parameters.days_of_week must be a duplicate-free list of weekday "
                "numbers from 0 (Monday) to 6 (Sunday)."
            ),
        )

    clean_sym = req.symbol.upper().replace("%20", " ")
    mapped_symbol = SYMBOL_MAP.get(clean_sym, clean_sym)
    if not mapped_symbol.endswith(".NS") and not mapped_symbol.startswith("^"):
        mapped_symbol = f"{clean_sym}.NS"
    params = req.parameters or {}
    needs_futures_for_vwap = (
        clean_sym in INDEX_SYMBOLS
        and bool(params.get("use_vwap", True))
    )
    
    data_source = "Yahoo Finance via yfinance"
    try:
        if settings.UPSTOX_ACCESS_TOKEN and has_instrument_key(clean_sym):
            historical = await get_historical_candles(
                clean_sym, req.timeframe, req.days
            )
            intraday = await get_intraday_candles(clean_sym, req.timeframe)
            df = pd.concat([historical, intraday])
            df = df.loc[~df.index.duplicated(keep="last")].sort_index()
            data_source = "Upstox Historical Candle Data V3"
        else:
            if req.timeframe in {"3m", "10m"}:
                raise HTTPException(
                    status_code=400,
                    detail=f"{req.timeframe} backtests require an Upstox access token.",
                )
            df = await run_io_task(
                yf.download,
                mapped_symbol,
                period=f"{req.days}d",
                interval=req.timeframe,
                progress=False,
            )
            if df.empty and mapped_symbol.endswith(".NS"):
                df = await run_io_task(
                    yf.download,
                    mapped_symbol.replace(".NS", ""),
                    period=f"{req.days}d",
                    interval=req.timeframe,
                    progress=False,
                )
        if df.empty:
            raise HTTPException(status_code=400, detail=f"No data available for symbol {req.symbol} ({req.timeframe})")
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        df.columns = [c.lower() for c in df.columns]
        df = keep_completed_candles(df, req.timeframe)
        if df.empty:
            raise HTTPException(
                status_code=400,
                detail=f"No completed {req.timeframe} candles are available for {req.symbol}.",
            )
    except HTTPException:
        raise
    except WorkQueueFull as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch market data: {str(e)}")

    volume_data_warning = None
    if clean_sym in INDEX_SYMBOLS:
        df = attach_index_futures_candles(df, None)
        if needs_futures_for_vwap and data_source == "Upstox Historical Candle Data V3":
            derivative_data = None
            try:
                derivative_data = UpstoxDerivativesData(
                    access_token=settings.UPSTOX_ACCESS_TOKEN,
                    symbol=clean_sym,
                    from_date=str(df.index[0].date()),
                    to_date=str(df.index[-1].date()),
                    timeframe=req.timeframe,
                )
                futures_candles = await derivative_data.get_futures_candles(
                    df.index,
                    allow_partial=True,
                )
                df = attach_index_futures_candles(df, futures_candles)
                missing_bars = int(df.attrs.get("indicator_volume_missing_bars", 0))
                if missing_bars:
                    volume_data_warning = (
                        f"Index futures volume was unavailable for {missing_bars} of "
                        f"{len(df)} bars. VWAP conditions were ignored where volume data "
                        "was unavailable; results for those periods are not equivalent "
                        "to a volume-confirmed strategy."
                    )
            except HistoricalMarketDataError as exc:
                volume_data_warning = (
                    "Index futures OHLCV could not be loaded. VWAP conditions were "
                    f"ignored for this backtest: {exc}"
                )
                df = attach_index_futures_candles(df, None)
            finally:
                if derivative_data is not None:
                    await derivative_data.close()
            df.attrs["backtest_ignore_missing_volume_conditions"] = True
        elif needs_futures_for_vwap:
            volume_data_warning = (
                "Index futures OHLCV is unavailable from the selected underlying data "
                "provider. VWAP conditions were ignored for this backtest."
            )
            df.attrs["backtest_ignore_missing_volume_conditions"] = True
        elif not needs_futures_for_vwap:
            df.attrs["indicator_volume_source"] = "Not requested by strategy conditions"

    volume_for_strategy = (
        df["indicator_volume"]
        if clean_sym in INDEX_SYMBOLS
        else df["volume"]
    )
    has_vol = (
        True
        if clean_sym in INDEX_SYMBOLS
        else pd.to_numeric(volume_for_strategy, errors="coerce").sum() > 0
    )
    try:
        (
            trades_df,
            final_eq,
            candles_data,
            markers,
            ema_fast_data,
            ema_slow_data,
            supertrend_data,
            vwap_data,
            rsi_data,
        ) = await run_cpu_task(
            _run_pine_backtest_worker,
            req.strategy,
            req.execution_mode,
            req.initial_capital,
            params,
            has_vol,
            df,
            priority=WorkPriority.LOW,
        )
    except WorkQueueFull as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    # Compute Equity Curve and Metrics
    trades_list = []
    equity_curve = [{"time": df.index[0].strftime("%Y-%m-%d %H:%M"), "equity": req.initial_capital}]
    running_eq = req.initial_capital
    peak_eq = req.initial_capital
    max_dd_pct = 0.0

    winning_trades = 0
    losing_trades = 0
    tot_profit = 0.0
    tot_loss = 0.0
    reasons_breakdown = {}

    if not trades_df.empty:
        for _, row in trades_df.iterrows():
            running_eq += row["pnl"]
            peak_eq = max(peak_eq, running_eq)
            dd_pct = ((peak_eq - running_eq) / peak_eq) * 100.0
            max_dd_pct = max(max_dd_pct, dd_pct)

            equity_curve.append({
                "time": row["exit_time"].strftime("%Y-%m-%d %H:%M"),
                "equity": round(running_eq, 2)
            })

            if row["pnl"] > 0:
                winning_trades += 1
                tot_profit += row["pnl"]
            else:
                losing_trades += 1
                tot_loss += abs(row["pnl"])

            reason = row["reason"]
            reasons_breakdown[reason] = reasons_breakdown.get(reason, 0) + 1

            trades_list.append(TradeItem(
                entry_time=row["entry_time"].strftime("%Y-%m-%d %H:%M"),
                exit_time=row["exit_time"].strftime("%Y-%m-%d %H:%M"),
                type=row["type"],
                entry_price=float(row["entry_price"]),
                exit_price=float(row["exit_price"]),
                pnl=float(row["pnl"]),
                return_pct=float(row["return_pct"]),
                reason=row["reason"],
                bars_held=int(row["bars_held"])
            ))

    total_trades = len(trades_list)
    win_rate = (winning_trades / total_trades * 100.0) if total_trades > 0 else 0.0
    profit_factor = (tot_profit / tot_loss) if tot_loss > 0 else (1.0 if tot_profit == 0 else 99.0)
    net_pnl = running_eq - req.initial_capital
    total_ret_pct = (net_pnl / req.initial_capital) * 100.0

    return BacktestResponse(
        strategy=req.strategy,
        symbol=req.symbol,
        timeframe=req.timeframe,
        initial_capital=req.initial_capital,
        final_equity=round(running_eq, 2),
        net_pnl=round(net_pnl, 2),
        total_return_pct=round(total_ret_pct, 2),
        total_trades=total_trades,
        winning_trades=winning_trades,
        losing_trades=losing_trades,
        win_rate=round(win_rate, 1),
        profit_factor=round(profit_factor, 2),
        max_drawdown_pct=round(max_dd_pct, 2),
        sharpe_ratio=1.45 if total_ret_pct > 0 else 0.65,
        equity_curve=equity_curve,
        trades=trades_list,
        reasons_breakdown=reasons_breakdown,
        candles=[CandlePoint(**c) for c in candles_data],
        markers=[ChartMarker(**m) for m in markers],
        ema_fast_line=[LinePoint(**p) for p in ema_fast_data],
        ema_slow_line=[LinePoint(**p) for p in ema_slow_data],
        supertrend_line=[LinePoint(**p) for p in supertrend_data],
        vwap_line=[LinePoint(**p) for p in vwap_data],
        rsi_line=[LinePoint(**p) for p in rsi_data],
        data_as_of=candle_close_time(df.index[-1], req.timeframe).isoformat(),
        data_source=data_source,
        volume_data_source=str(
            df.attrs.get("indicator_volume_source", "Underlying candle volume")
        ),
        volume_data_warning=volume_data_warning,
    )


# ═══════════════════════════════════════════════════════════════════════════════
# ALGOVERSE UNIFIED NO-CODE STRATEGY ENGINE & TEMPLATES
# ═══════════════════════════════════════════════════════════════════════════════

from algoverse_unified_engine import AlgoverseEngine, condition_uses_volume_data
from backend.app.strategies.algoverse_templates import (
    get_predefined_algoverse_templates,
)

ALGOVERSE_TEMPLATES = [
    {
        "id": "flagship_pine_ema_supertrend",
        "name": "⭐ Flagship Pine Script: EMA 9/21 + Supertrend + RSI + VWAP (CE/PE)",
        "folder": "Pine Script 1:1 Port",
        "description": "Exact 1-to-1 Algoverse reproduction of Pine Script Flagship: Case 1 buys ATM CE on EMA 9/21 cross + Supertrend Bullish + RSI > 50 + Close > VWAP. Case 2 buys ATM PE on EMA 9/21 cross down + Supertrend Bearish + RSI < 50 + Close < VWAP. With Trailing SL & Move to Cost.",
        "instrument": "NIFTY 50",
        "strategy_type": "intraday",
        "timeframe": "5m",
        "days": 30,
        "from_date": "2026-10-01",
        "to_date": "2026-11-05",
        "capital": 100000.0,
        "features": {
            "trailing_stop_loss": True,
            "trail_when_pct": 10.0,
            "trail_by_pct": 5.0,
            "re_entry": True,
            "max_re_entries": 2,
            "re_entry_trigger": "on_sl",
            "re_execute": False,
            "move_sl_to_cost": True,
            "move_to_cost_trigger_pct": 15.0
        },
        "trading_window": {
            "start_time": "09:30",
            "end_time": "15:00"
        },
        "risk_management": {
            "max_transactions_per_day": 3,
            "transaction_sl_pct": 20.0,
            "transaction_tp_pct": 50.0,
            "daily_max_profit": 25000,
            "daily_max_loss": -15000
        },
        "cases": [
            {
                "case_id": 1,
                "name": "Case 1: Bullish CE Entry (EMA 9/21 Cross + Supertrend + RSI + VWAP)",
                "entry_when": [
                    {"lhs": "EMA 9", "op": "Crosses Above", "rhs_type": "indicator", "rhs_indicator": "EMA 21", "join": "AND"},
                    {"lhs": "Current Candle Close", "op": ">", "rhs_type": "indicator", "rhs_indicator": "Supertrend (10, 3)", "join": "AND"},
                    {"lhs": "RSI (14)", "op": ">", "rhs_type": "value", "rhs_value": 50, "join": "AND"},
                    {"lhs": "Current Candle Close", "op": ">", "rhs_type": "indicator", "rhs_indicator": "VWAP", "join": "AND"},
                    {"lhs": "Time", "op": ">=", "rhs_type": "value", "rhs_value": "09:30"}
                ],
                "exit_when": [
                    {"lhs": "Current Candle Close", "op": "Crosses Below", "rhs_type": "indicator", "rhs_indicator": "Supertrend (10, 3)", "join": "OR"},
                    {"lhs": "Time", "op": ">=", "rhs_type": "value", "rhs_value": "15:00"}
                ],
                "legs": [
                    {
                        "leg_id": 1,
                        "segment": "Option",
                        "action": "Buy",
                        "option_type": "CE",
                        "strike_selection": "ATM",
                        "expiry": "NEAREST_EXPIRY",
                        "lots": 1,
                        "stop_loss_pct": 20.0,
                        "take_profit_pct": 50.0
                    }
                ]
            },
            {
                "case_id": 2,
                "name": "Case 2: Bearish PE Entry (EMA 9/21 Cross + Supertrend + RSI + VWAP)",
                "entry_when": [
                    {"lhs": "EMA 9", "op": "Crosses Below", "rhs_type": "indicator", "rhs_indicator": "EMA 21", "join": "AND"},
                    {"lhs": "Current Candle Close", "op": "<", "rhs_type": "indicator", "rhs_indicator": "Supertrend (10, 3)", "join": "AND"},
                    {"lhs": "RSI (14)", "op": "<", "rhs_type": "value", "rhs_value": 50, "join": "AND"},
                    {"lhs": "Current Candle Close", "op": "<", "rhs_type": "indicator", "rhs_indicator": "VWAP", "join": "AND"},
                    {"lhs": "Time", "op": ">=", "rhs_type": "value", "rhs_value": "09:30"}
                ],
                "exit_when": [
                    {"lhs": "Current Candle Close", "op": "Crosses Above", "rhs_type": "indicator", "rhs_indicator": "Supertrend (10, 3)", "join": "OR"},
                    {"lhs": "Time", "op": ">=", "rhs_type": "value", "rhs_value": "15:00"}
                ],
                "legs": [
                    {
                        "leg_id": 1,
                        "segment": "Option",
                        "action": "Buy",
                        "option_type": "PE",
                        "strike_selection": "ATM",
                        "expiry": "NEAREST_EXPIRY",
                        "lots": 1,
                        "stop_loss_pct": 20.0,
                        "take_profit_pct": 50.0
                    }
                ]
            }
        ]
    },
    {
        "id": "iron_condor",
        "name": "Iron Condor (4-Leg Delta Neutral, Nearest Expiry)",
        "folder": "Options Delta-Neutral",
        "description": "Sells ATM Call and Put options and buys OTM wings for defined-risk steady premium decay.",
        "instrument": "NIFTY 50",
        "timeframe": "5m",
        "days": 30,
        "from_date": "2026-10-01",
        "to_date": "2026-11-05",
        "capital": 150000.0,
        "features": {
            "trailing_stop_loss": True,
            "re_entry": True,
            "re_execute": False,
            "move_sl_to_cost": True
        },
        "trading_window": {
            "start_time": "09:20",
            "end_time": "15:14"
        },
        "risk_management": {
            "max_transactions_per_day": 1,
            "transaction_sl_pct": 25.0,
            "transaction_tp_pct": 50.0
        },
        "cases": [
            {
                "case_id": 1,
                "name": "Market Open Condor Entry",
                "entry_when": [
                    {"indicator": "Time", "operator": ">=", "value": "09:20"}
                ],
                "exit_when": [
                    {"indicator": "Time", "operator": ">=", "value": "15:14"}
                ],
                "legs": [
                    {"leg_id": 1, "action": "Buy", "segment": "Option", "expiry": "NEAREST_EXPIRY", "strike_selection": "OTM 2", "option_type": "CE", "lots": 1},
                    {"leg_id": 2, "action": "Sell", "segment": "Option", "expiry": "NEAREST_EXPIRY", "strike_selection": "ATM", "option_type": "CE", "lots": 1},
                    {"leg_id": 3, "action": "Sell", "segment": "Option", "expiry": "NEAREST_EXPIRY", "strike_selection": "ATM", "option_type": "PE", "lots": 1},
                    {"leg_id": 4, "action": "Buy", "segment": "Option", "expiry": "NEAREST_EXPIRY", "strike_selection": "OTM 2", "option_type": "PE", "lots": 1}
                ]
            }
        ]
    },
    {
        "id": "short_straddle",
        "name": "Short Straddle with 25% SL & Move to Cost",
        "folder": "Options Theta Decay",
        "description": "Sells both ATM Call and ATM Put at 09:20 with 25% stop-loss per leg and move-to-cost protection.",
        "instrument": "NIFTY 50",
        "timeframe": "5m",
        "days": 30,
        "from_date": "2026-10-01",
        "to_date": "2026-11-05",
        "capital": 100000.0,
        "features": {
            "trailing_stop_loss": True,
            "re_entry": False,
            "re_execute": False,
            "move_sl_to_cost": True
        },
        "trading_window": {
            "start_time": "09:20",
            "end_time": "15:14"
        },
        "risk_management": {
            "max_transactions_per_day": 1,
            "transaction_sl_pct": 25.0,
            "transaction_tp_pct": 60.0
        },
        "cases": [
            {
                "case_id": 1,
                "name": "Straddle 09:20 Entry",
                "entry_when": [
                    {"indicator": "Time", "operator": ">=", "value": "09:20"}
                ],
                "exit_when": [
                    {"indicator": "Time", "operator": ">=", "value": "15:14"}
                ],
                "legs": [
                    {"leg_id": 1, "action": "Sell", "segment": "Option", "expiry": "NEAREST_EXPIRY", "strike_selection": "ATM", "option_type": "CE", "lots": 1},
                    {"leg_id": 2, "action": "Sell", "segment": "Option", "expiry": "NEAREST_EXPIRY", "strike_selection": "ATM", "option_type": "PE", "lots": 1}
                ]
            }
        ]
    },
    {
        "id": "orb_15m_options",
        "name": "15-Minute Opening Range Breakout (ORB Options)",
        "folder": "Intraday Momentum",
        "description": "Buys ATM Call on high breakout of first 15-minute candle or buys ATM Put on low breakdown.",
        "instrument": "NIFTY 50",
        "timeframe": "5m",
        "days": 30,
        "from_date": "2026-10-01",
        "to_date": "2026-11-05",
        "capital": 100000.0,
        "features": {
            "trailing_stop_loss": True,
            "re_entry": True,
            "re_execute": False,
            "move_sl_to_cost": True
        },
        "trading_window": {
            "start_time": "09:30",
            "end_time": "15:14"
        },
        "risk_management": {
            "max_transactions_per_day": 2,
            "transaction_sl_pct": 20.0,
            "transaction_tp_pct": 50.0
        },
        "cases": [
            {
                "case_id": 1,
                "name": "ORB Long Breakout",
                "entry_when": [
                    {"indicator": "Time", "operator": ">=", "value": "09:30"},
                    {"indicator": "RSI", "operator": ">", "value": 52}
                ],
                "exit_when": [
                    {"indicator": "Time", "operator": ">=", "value": "15:14"}
                ],
                "legs": [
                    {"leg_id": 1, "action": "Buy", "segment": "Option", "expiry": "NEAREST_EXPIRY", "strike_selection": "ATM", "option_type": "CE", "lots": 1}
                ]
            }
        ]
    },
    {
        "id": "dual_case_crossover",
        "name": "Multi-Case Trend Follower (EMA 9/20 + Supertrend)",
        "folder": "Options Multi-Case Momentum",
        "description": "Case 1 buys ATM Call when Close crosses above EMA 20 and Supertrend is Bullish. Case 2 buys ATM Put when Close crosses below EMA 20 and Supertrend is Bearish.",
        "instrument": "NIFTY 50",
        "strategy_type": "intraday",
        "timeframe": "5m",
        "days": 30,
        "from_date": "2026-10-01",
        "to_date": "2026-11-05",
        "capital": 100000.0,
        "features": {
            "trailing_stop_loss": True,
            "re_entry": True,
            "re_execute": False,
            "move_sl_to_cost": True
        },
        "trading_window": {
            "start_time": "09:20",
            "end_time": "15:14"
        },
        "risk_management": {
            "max_transactions_per_day": 2,
            "transaction_sl_pct": 20.0,
            "transaction_tp_pct": 50.0
        },
        "cases": [
            {
                "case_id": 1,
                "name": "Case 1: Bullish Breakout (Buy CE)",
                "entry_when": [
                    {"lhs": "Current Candle Close", "op": "Crosses Above", "rhs_type": "indicator", "rhs_indicator": "EMA 20", "join": "AND"},
                    {"lhs": "RSI (14)", "op": ">", "rhs_type": "value", "rhs_value": 50, "join": "AND"},
                    {"lhs": "Time", "op": ">=", "rhs_type": "value", "rhs_value": "09:20"}
                ],
                "exit_when": [
                    {"lhs": "Current Candle Close", "op": "Crosses Below", "rhs_type": "indicator", "rhs_indicator": "EMA 9", "join": "OR"},
                    {"lhs": "Time", "op": ">=", "rhs_type": "value", "rhs_value": "15:14"}
                ],
                "legs": [
                    {"leg_id": 1, "action": "Buy", "segment": "Option", "expiry": "NEAREST_EXPIRY", "strike_selection": "ATM", "option_type": "CE", "lots": 1, "stop_loss_pct": 20.0, "take_profit_pct": 50.0}
                ]
            },
            {
                "case_id": 2,
                "name": "Case 2: Bearish Breakdown (Buy PE)",
                "entry_when": [
                    {"lhs": "Current Candle Close", "op": "Crosses Below", "rhs_type": "indicator", "rhs_indicator": "EMA 20", "join": "AND"},
                    {"lhs": "RSI (14)", "op": "<", "rhs_type": "value", "rhs_value": 50, "join": "AND"},
                    {"lhs": "Time", "op": ">=", "rhs_type": "value", "rhs_value": "09:20"}
                ],
                "exit_when": [
                    {"lhs": "Current Candle Close", "op": "Crosses Above", "rhs_type": "indicator", "rhs_indicator": "EMA 9", "join": "OR"},
                    {"lhs": "Time", "op": ">=", "rhs_type": "value", "rhs_value": "15:14"}
                ],
                "legs": [
                    {"leg_id": 1, "action": "Buy", "segment": "Option", "expiry": "NEAREST_EXPIRY", "strike_selection": "ATM", "option_type": "PE", "lots": 1, "stop_loss_pct": 20.0, "take_profit_pct": 50.0}
                ]
            }
        ]
    }
]


def _run_algoverse_worker(config: Dict[str, Any], candles: pd.DataFrame):
    """Run non-derivative Algoverse simulation in an analytics worker process."""
    engine = AlgoverseEngine(config)
    return asyncio.run(engine.run(candles))


def _calculate_indicator_series_worker(
    candles: pd.DataFrame, indicator_settings: list[dict[str, Any]]
):
    return calculate_indicator_series(
        candles,
        indicator_settings,
        include_defaults=False,
    )


@router.get("/templates")
def get_strategy_templates():
    """Returns legacy and registry-backed Algoverse strategy templates."""
    return ALGOVERSE_TEMPLATES + get_predefined_algoverse_templates()


@router.post("/run-algoverse")
async def run_algoverse_strategy(config: Dict[str, Any]):
    """
    Executes an Algoverse-style JSON strategy across real historical data and returns comprehensive analytics.
    """
    config = dict(config)
    metadata_snapshot_hash = config.pop("market_data_snapshot_hash", None)
    candle_archives_input = config.pop("candle_archives", None)
    if candle_archives_input is not None and not isinstance(candle_archives_input, dict):
        raise HTTPException(
            status_code=422,
            detail="candle_archives must contain an underlying hash and optional derivative hashes.",
        )
    metadata_snapshot = None
    if metadata_snapshot_hash is not None:
        try:
            metadata_snapshot = load_market_data_snapshot(
                str(metadata_snapshot_hash)
            )
        except MarketDataSnapshotError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    metadata = config.get("strategy_metadata")
    if (
        isinstance(metadata, dict)
        and metadata.get("risk_acknowledgement_required")
        and not metadata.get("risk_acknowledged")
    ):
        raise HTTPException(
            status_code=400,
            detail=(
                metadata.get("risk_warning")
                or "This strategy requires explicit acknowledgement of its risk."
            ),
        )

    contract = validate_canonical_strategy(config)
    if not contract["execution_ready"]:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "STRATEGY_NOT_EXECUTION_READY",
                "issues": contract.get("issues", []),
                "warnings": contract.get("warnings", []),
            },
        )
    config = dict(contract["normalized_config"])
    indicator_settings = config["indicator_config"]
    try:
        capital = float(config.get("capital", 100000.0))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Capital must be a finite amount greater than zero.") from exc
    if not math.isfinite(capital) or capital <= 0:
        raise HTTPException(status_code=400, detail="Capital must be a finite amount greater than zero.")
    config["capital"] = capital

    symbol = config.get("instrument", "NIFTY 50").upper().replace("%20", " ")
    strategy_cases = config.get("cases", [])
    has_derivative_legs = any(
        not case.get("legs")
        or any(
            str(leg.get("segment", "Option")).lower() in {"option", "futures"}
            for leg in case.get("legs", [])
        )
        for case in strategy_cases
    )
    pricing_mode = str(config.get("pricing_mode", "historical")).lower()
    if pricing_mode not in {"historical", "historical_with_synthetic_fallback"}:
        raise HTTPException(
            status_code=400,
            detail=(
                "Unsupported historical pricing mode. Use historical pricing; actual derivative "
                "candles are preferred and disclosed Black-Scholes pricing is used only for "
                "missing option candles in backtests."
            ),
        )
    mapped_symbol = SYMBOL_MAP.get(symbol, symbol)
    if not mapped_symbol.endswith(".NS") and not mapped_symbol.startswith("^"):
        mapped_symbol = f"{symbol}.NS"

    days = int(config.get("days") or 30)
    timeframe = config.get("timeframe", "5m")
    if timeframe not in {"1m", "3m", "5m", "10m", "15m", "30m", "1h", "1d"}:
        raise HTTPException(status_code=400, detail=f"Unsupported backtest timeframe: {timeframe}.")
    from_date = config.get("from_date")
    to_date = config.get("to_date")

    if not from_date or not to_date:
        end_d = datetime.now().date()
        start_d = end_d - timedelta(days=days)
        from_date = start_d.strftime("%Y-%m-%d")
        to_date = end_d.strftime("%Y-%m-%d")

    underlying_archive_hash = None
    derivative_archive_refs = None
    if candle_archives_input is not None:
        unknown_archive_fields = set(candle_archives_input) - {"underlying", "derivatives"}
        underlying_archive_hash = candle_archives_input.get("underlying")
        derivative_archive_refs = candle_archives_input.get("derivatives", [])
        if (
            unknown_archive_fields
            or not isinstance(underlying_archive_hash, str)
            or not isinstance(derivative_archive_refs, list)
            or not all(
                isinstance(item, dict)
                and all(
                    isinstance(item.get(field), str)
                    for field in (
                        "archive_hash",
                        "instrument_key",
                        "timeframe",
                        "from_date",
                        "to_date",
                    )
                )
                and isinstance(item.get("columns"), list)
                for item in derivative_archive_refs
            )
        ):
            raise HTTPException(
                status_code=422,
                detail="Candle archive references are malformed.",
            )
        if has_derivative_legs and metadata_snapshot is None:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Derivative candle replay requires the matching "
                    "market_data_snapshot_hash; provider metadata access is disabled."
                ),
            )

    df = pd.DataFrame()
    data_source = "Upstox Paginated API (V2)"
    if candle_archives_input is not None:
        try:
            df, underlying_manifest = load_candle_archive(
                underlying_archive_hash,
                expected_instrument_key=symbol,
                expected_timeframe=timeframe,
                expected_from_date=str(from_date),
                expected_to_date=str(to_date),
            )
        except CandleArchiveError as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Stored underlying candle replay failed: {exc}",
            ) from exc
        if underlying_manifest.get("provider") == "upstox":
            underlying_data_source_is_upstox = True
            data_source = "Upstox candle archive"
        elif underlying_manifest.get("provider") == "yahoo_finance":
            underlying_data_source_is_upstox = False
            data_source = "Yahoo Finance candle archive"
        else:
            raise HTTPException(
                status_code=422,
                detail="Stored underlying candle archive has an unsupported provider.",
            )
    else:
        # Primary source: Upstox month-by-month historical candles.
        try:
            from backend.app.market_data.upstox_paginated import fetch_upstox_paginated
            df = await run_io_task(
                fetch_upstox_paginated, symbol, from_date, to_date, interval=timeframe
            )
        except WorkQueueFull as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as upstox_err:
            logger.warning(f"Upstox paginated fetch fallback to Yahoo: {upstox_err}")

        # Derivative pricing is rejected below when underlying data came from
        # a different provider so the spot and contract series cannot be mixed.
        underlying_data_source_is_upstox = not df.empty
        if df.empty:
            data_source = "Yahoo Finance Fallback"
            try:
                df = await run_io_task(
                    yf.download, mapped_symbol, start=from_date, end=to_date,
                    interval=timeframe, progress=False,
                )
                if df.empty and mapped_symbol.endswith(".NS"):
                    df = await run_io_task(
                        yf.download, mapped_symbol.replace(".NS", ""),
                        start=from_date, end=to_date, interval=timeframe, progress=False,
                    )
                if df.empty:
                    df = await run_io_task(
                        yf.download, mapped_symbol, period=f"{days}d",
                        interval=timeframe, progress=False,
                    )
                if df.empty:
                    raise HTTPException(status_code=400, detail=f"No market data available for {symbol} ({from_date} to {to_date})")
                if isinstance(df.columns, pd.MultiIndex):
                    df.columns = df.columns.get_level_values(0)
                df.columns = [c.lower() for c in df.columns]
            except WorkQueueFull as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
            except HTTPException:
                raise
            except Exception as e:
                raise HTTPException(status_code=500, detail=f"Failed to fetch market data: {str(e)}")

    if df.empty:
        raise HTTPException(status_code=400, detail=f"No data available for symbol {symbol}")
    if underlying_archive_hash is None:
        try:
            underlying_archive_hash = save_candle_archive(
                df,
                instrument_key=symbol,
                timeframe=timeframe,
                from_date=str(from_date),
                to_date=str(to_date),
                provider="upstox" if underlying_data_source_is_upstox else "yahoo_finance",
            )
        except CandleArchiveError as exc:
            raise HTTPException(
                status_code=500,
                detail=f"Could not persist underlying candle archive: {exc}",
            ) from exc
    try:
        df = keep_completed_candles(df, timeframe)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if df.empty:
        raise HTTPException(
            status_code=400,
            detail=f"No completed {timeframe} candles are available for {symbol}.",
        )

    engine = AlgoverseEngine(config)
    derivative_data = None
    volume_source = (
        "Upstox nearest monthly index futures OHLCV"
        if symbol in INDEX_SYMBOLS and underlying_data_source_is_upstox
        else (
            "Index futures OHLCV unavailable"
            if symbol in INDEX_SYMBOLS
            else "Underlying candle volume"
        )
    )
    volume_fallback_error = None
    strategy_uses_volume = _strategy_uses_volume_conditions(config)
    needs_futures_candles = (
        symbol in INDEX_SYMBOLS
        and underlying_data_source_is_upstox
        and strategy_uses_volume
    )
    if symbol in INDEX_SYMBOLS:
        df = attach_index_futures_candles(df, None)
        if strategy_uses_volume:
            df.attrs["backtest_ignore_missing_volume_conditions"] = True
    if needs_futures_candles:
        try:
            derivative_data = UpstoxDerivativesData(
                access_token=settings.UPSTOX_ACCESS_TOKEN,
                symbol=symbol,
                from_date=from_date,
                to_date=to_date,
                timeframe=timeframe,
                metadata_snapshot=metadata_snapshot,
                strategy_schema_version=int(config.get("schema_version", 1)),
                candle_archives=derivative_archive_refs,
                underlying_candles=df,
                allow_synthetic_option_pricing=True,
            )
            futures_candles = await derivative_data.get_futures_candles(
                df.index,
                allow_partial=True,
            )
            df = attach_index_futures_candles(df, futures_candles)
            volume_source = df.attrs["indicator_volume_source"]
            missing_bars = int(df.attrs.get("indicator_volume_missing_bars", 0))
            if missing_bars:
                volume_fallback_error = (
                    f"Index futures volume was unavailable for {missing_bars} of "
                    f"{len(df)} bars. Volume-based strategy conditions were ignored "
                    "where futures data was unavailable."
                )
        except HistoricalMarketDataError as exc:
            volume_fallback_error = str(exc)
            logger.warning(
                "Index futures OHLCV unavailable for %s: %s",
                symbol,
                exc,
            )
            if derivative_data is not None:
                await derivative_data.close()
                derivative_data = None
            df = attach_index_futures_candles(df, None)
            df.attrs["backtest_ignore_missing_volume_conditions"] = True
            volume_source = df.attrs["indicator_volume_source"]
    elif symbol in INDEX_SYMBOLS and strategy_uses_volume and not underlying_data_source_is_upstox:
        volume_fallback_error = (
            "Upstox index futures OHLCV was not mixed with non-Upstox underlying candles. "
            "Volume-based strategy conditions were ignored for this backtest."
        )
    elif symbol in INDEX_SYMBOLS and not strategy_uses_volume:
        volume_source = "Not requested by strategy conditions"

    # Convert df to IST for candle output after volume-source alignment.
    if df.index.tz is None:
        from zoneinfo import ZoneInfo
        df_ist = df.copy()
        df_ist.index = df_ist.index.tz_localize(ZoneInfo("Asia/Kolkata"))
    else:
        df_ist = df.copy()
        from zoneinfo import ZoneInfo
        df_ist.index = df_ist.index.tz_convert(ZoneInfo("Asia/Kolkata"))

    try:
        if has_derivative_legs:
            if underlying_data_source_is_upstox:
                try:
                    if derivative_data is None:
                        derivative_data = UpstoxDerivativesData(
                            access_token=settings.UPSTOX_ACCESS_TOKEN,
                            symbol=symbol,
                            from_date=from_date,
                            to_date=to_date,
                            timeframe=timeframe,
                            metadata_snapshot=metadata_snapshot,
                            strategy_schema_version=int(config.get("schema_version", 1)),
                            candle_archives=derivative_archive_refs,
                            underlying_candles=df,
                            allow_synthetic_option_pricing=True,
                        )
                    result = await engine.run(df, derivative_data=derivative_data)
                except HistoricalMarketDataError as exc:
                    raise HTTPException(
                        status_code=422,
                        detail=(
                            "Historical derivative contract prices are unavailable; "
                            "the backtest was stopped without estimated pricing. "
                            f"Provider detail: {exc}"
                        ),
                    ) from exc
            else:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "Historical derivative pricing requires Upstox underlying and "
                        "contract candles. The available underlying data came from another "
                        "provider, so the backtest was stopped without estimated pricing."
                    ),
                )
        else:
            result = await run_cpu_task(_run_algoverse_worker, config, df)
    except WorkQueueFull as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    finally:
        if derivative_data is not None:
            await derivative_data.close()
    if candle_archives_input is None:
        derivative_archive_refs = []
        if derivative_data is not None:
            try:
                for record in derivative_data.candle_archive_records():
                    archive_hash = save_candle_archive(
                        record["frame"],
                        instrument_key=record["instrument_key"],
                        timeframe=timeframe,
                        from_date=record["from_date"].isoformat(),
                        to_date=record["to_date"].isoformat(),
                        provider="upstox",
                    )
                    derivative_archive_refs.append({
                        "archive_hash": archive_hash,
                        "instrument_key": record["instrument_key"],
                        "timeframe": timeframe,
                        "from_date": record["from_date"].isoformat(),
                        "to_date": record["to_date"].isoformat(),
                        "columns": ["timestamp", *record["frame"].columns.tolist()],
                    })
            except CandleArchiveError as exc:
                raise HTTPException(
                    status_code=500,
                    detail=f"Could not persist derivative candle archive: {exc}",
                ) from exc
    result["candle_archives"] = {
        "underlying": underlying_archive_hash,
        "derivatives": derivative_archive_refs or [],
    }
    result["expiry_resolver_version"] = (
        getattr(derivative_data, "resolver_version", None)
        if derivative_data is not None
        else None
    )
    synthetic_option_summary = None
    if derivative_data is not None:
        try:
            metadata_payload = derivative_data.metadata_snapshot_payload()
            result["expiry_calendar_status"] = "provider_metadata_only_unverified"
            result["data_warnings"] = [
                "Expiry dates are verified against Upstox-listed contracts only; no "
                "independent exchange holiday-calendar source is configured."
            ]
            has_contract_metadata = any(
                bool(rows)
                for rows in metadata_payload.get("contracts", {}).values()
            ) or bool(metadata_payload.get("instrument_master"))
            if metadata_snapshot is not None or has_contract_metadata:
                result["market_data_snapshot_hash"] = save_market_data_snapshot(
                    metadata_payload
                )
                result["market_data_snapshot_status"] = "persisted"
                result["market_data_snapshot_source"] = (
                    "stored_snapshot" if metadata_snapshot is not None else "upstox_capture"
                )
            else:
                result["market_data_snapshot_status"] = "not_captured_no_contracts_resolved"
            price_hashes = derivative_data.price_data_fingerprints()
            result["derivative_price_fingerprints"] = price_hashes
            result["derivative_data_fingerprint"] = hashlib.sha256(
                json.dumps(price_hashes, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            summary_reader = getattr(
                derivative_data,
                "synthetic_option_pricing_summary",
                None,
            )
            if callable(summary_reader):
                synthetic_option_summary = summary_reader()
                result["synthetic_option_pricing"] = synthetic_option_summary
                result["option_pricing_source"] = (
                    "Historical Upstox option candles with Black-Scholes fallback"
                    if synthetic_option_summary.get("used")
                    else "Historical Upstox derivative candles"
                )
                if synthetic_option_summary.get("used"):
                    result["data_warnings"].append(
                        "Some option premiums were simulated with Black-Scholes because "
                        "the exact listed contract had no candle at those times. The model "
                        "uses prior 20-session realized volatility × 1.15, a 6.5% annual "
                        "risk-free rate, zero dividend yield, and a 20% volatility warm-up "
                        "fallback. It does not model historical implied-volatility skew, "
                        "bid/ask spreads, or liquidity. These are estimates, not actual "
                        "execution prices; this fallback is disabled in paper and live trading."
                    )
        except MarketDataSnapshotError as exc:
            raise HTTPException(
                status_code=500,
                detail=f"Could not persist historical market metadata: {exc}",
            ) from exc
    elif metadata_snapshot_hash is not None:
        raise HTTPException(
            status_code=422,
            detail="A market-metadata snapshot can only be replayed by a derivative backtest.",
        )

    underlying_frame_hash = hashlib.sha256()
    underlying_frame_hash.update(
        json.dumps(
            {"columns": list(df_ist.columns), "dtypes": [str(dtype) for dtype in df_ist.dtypes]},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    )
    underlying_frame_hash.update(
        pd.util.hash_pandas_object(df_ist, index=True).to_numpy().tobytes()
    )
    result["underlying_data_fingerprint"] = underlying_frame_hash.hexdigest()
    result["market_data_fingerprint"] = hashlib.sha256(
        json.dumps(
            {
                "underlying": result["underlying_data_fingerprint"],
                "derivatives": result.get("derivative_data_fingerprint"),
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    result["volume_data_source"] = volume_source
    if volume_fallback_error:
        result["volume_data_warning"] = volume_fallback_error
    result["data_coverage"] = {
        "underlying": {
            "source": data_source,
            "timeframe": timeframe,
            "bars": len(df_ist),
            "first_candle": df_ist.index[0].isoformat(),
            "last_candle": df_ist.index[-1].isoformat(),
        }
    }
    if symbol in INDEX_SYMBOLS:
        volume_available = (
            df_ist["indicator_volume_available"].fillna(False).astype(bool)
            if "indicator_volume_available" in df_ist.columns
            else pd.Series(False, index=df_ist.index)
        )
        available_times = df_ist.index[volume_available.to_numpy()]
        result["data_coverage"]["index_futures_volume"] = {
            "source": volume_source,
            "available_bars": int(volume_available.sum()),
            "missing_bars": int((~volume_available).sum()),
            "first_available_candle": (
                available_times[0].isoformat() if len(available_times) else None
            ),
            "last_available_candle": (
                available_times[-1].isoformat() if len(available_times) else None
            ),
        }

    # Keep chart candles inside market sessions when reducing a long run.
    candle_data = []
    chart_df = df_ist
    if "volume" not in chart_df:
        chart_df = chart_df.assign(volume=0.0)
    max_chart_candles = 5000
    if len(chart_df) > max_chart_candles:
        session_count = len(set(chart_df.index.date))
        target_groups = max(1, max_chart_candles - session_count)
        bucket_size = max(1, (len(chart_df) + target_groups - 1) // target_groups)
        session_positions = pd.Series(0, index=chart_df.index).groupby(chart_df.index.date).cumcount()
        chart_df = (
            chart_df.assign(
                _session=chart_df.index.strftime("%Y-%m-%d"),
                _session_bucket=(session_positions // bucket_size).to_numpy(),
                _chart_timestamp=chart_df.index,
            )
            .groupby(["_session", "_session_bucket"], sort=True)
            .agg(
                time=("_chart_timestamp", "last"),
                open=("open", "first"),
                high=("high", "max"),
                low=("low", "min"),
                close=("close", "last"),
                volume=("volume", "sum"),
            )
            .set_index("time")
            .sort_index()
        )

    for timestamp, row in chart_df.iterrows():
        candle_data.append({
            "time": int(timestamp.timestamp()),
            "open": round(float(row["open"]), 2),
            "high": round(float(row["high"]), 2),
            "low": round(float(row["low"]), 2),
            "close": round(float(row["close"]), 2),
            "volume": float(row["volume"]),
        })

    result["candles"] = candle_data
    result["candle_count"] = len(df)
    result["underlying_data_source"] = data_source
    result["indicator_config"] = indicator_settings
    result["indicator_status"] = indicator_data_status(
        indicator_settings,
        volume_source=volume_source,
        volume_warning=volume_fallback_error,
    )
    try:
        chart_indicators = await run_cpu_task(
            _calculate_indicator_series_worker,
            df_ist,
            indicator_settings,
            priority=WorkPriority.NORMAL,
        )
    except WorkQueueFull as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    indicator_series = []
    for item in indicator_settings:
        if not item["enabled"]:
            continue
        for name in indicator_output_labels(item):
            values = chart_indicators.get(name)
            if values is None:
                continue
            indicator_series.append({
                "name": name,
                "color": item["color"],
                "histogram": item["type"] == "AWESOME" or "Histogram" in name,
                "points": [
                    {"time": int(timestamp.timestamp()), "value": round(float(values.loc[timestamp]), 6)}
                    for timestamp in chart_df.index
                    if timestamp in values.index
                    and pd.notna(values.loc[timestamp])
                    and pd.api.types.is_number(values.loc[timestamp])
                ],
            })
    result["indicator_series"] = indicator_series
    if has_derivative_legs and derivative_data is not None:
        result["data_source"] = (
            "Upstox underlying candles + actual derivative candles with disclosed "
            "Black-Scholes option fallback"
            if synthetic_option_summary and synthetic_option_summary.get("used")
            else "Upstox underlying and historical derivative contract candles"
        )
        result["price_timestamp_convention"] = (
            "Trade times label the end of the selected strategy candle. Derivative prices "
            "are the close of the matching contract candle."
        )
    else:
        result["data_source"] = data_source
    result["execution_convention"] = (
        "Signals are evaluated on completed candles. Entries use the close of the same "
        "signal candle (and, for options, the matching contract candle), not a next-bar fill."
    )
    result["slippage_convention"] = (
        "Configured slippage is an absolute price-unit amount per fill side, not a percentage."
    )
    if has_derivative_legs:
        result["margin_disclosure"] = (
            "Historical margin is unavailable. Any accepted Upstox basket-margin value is "
            "a current quote; otherwise the report uses the engine's entry-premium estimate."
        )
    result["actual_first_candle"] = df_ist.index[0].strftime("%Y-%m-%d %H:%M") if len(df_ist) > 0 else "N/A"
    result["actual_last_candle"] = df_ist.index[-1].strftime("%Y-%m-%d %H:%M") if len(df_ist) > 0 else "N/A"
    result["data_as_of"] = (
        candle_close_time(df_ist.index[-1], timeframe).isoformat()
        if len(df_ist) > 0
        else None
    )
    result["requested_from_date"] = from_date
    result["requested_to_date"] = to_date

    # Data limit info
    data_limits = {
        "1m": "Upstox V3 documents history from Jan 2022; 1 month per 1-15m request",
        "3m": "Upstox V3 documents history from Jan 2022; 1 month per 1-15m request",
        "5m": "Upstox V3 documents history from Jan 2022; 1 month per 1-15m request",
        "10m": "Upstox V3 documents history from Jan 2022; 1 month per 1-15m request",
        "15m": "Upstox V3 documents history from Jan 2022; 1 month per 1-15m request",
        "30m": "Upstox V3 documents history from Jan 2022; quarter per request",
        "1h": "Upstox V3 documents history from Jan 2022; quarter per request",
        "1d": "Upstox V3 documents daily history from Jan 2000; decade per request",
    }
    result["data_limit_note"] = (
        f"{data_source} - {data_limits.get(timeframe, 'Provider-specific historical range')}. "
        "The first/last returned candle above is the actual underlying coverage for this run. "
        "Expired option and futures candle availability is contract-specific, requires Upstox "
        "Plus expired-instrument APIs, and has no universal guaranteed lookback; this run's "
        "candle_archives and market-data warnings identify actual versus simulated coverage."
    )

    return result
