"""
Pine Script Strategy 1-to-1 Reproduction Engine & Multi-Strategy Backtesting Suite
Matches:
1. "EMA 9/21 + Supertrend + RSI + VWAP + ATR Trailing SL | CE/PE Intraday" (Flagship)
2. "15-Minute Opening Range Breakout (ORB) + ATR Trailing SL"
3. "Central Pivot Range (CPR) + 20 EMA Breakout"
4. "Bollinger Bands Mean Reversion + RSI Scalper"
5. "MACD Histogram Expansion + Supertrend Trend Follower"

Supports:
- Execution Modes: 'underlying' (Futures / Spot points) and 'options_atm' (ATM Option Delta 0.50 scaling)
- Next-bar open execution
- Risk management (Max trades per day, Max consecutive losses, Max capital drawdown)
- Dynamic ATR Trailing SL & Breakeven at 1.0x R
- 15:00 IST Square-off
- Returning candles, markers, equity curve, indicator lines for Lightweight Charts
"""

import numpy as np
import pandas as pd
from datetime import datetime, time
from typing import Dict, List, Optional
import pytz
from backend.app.market_data.live_candles import candle_close_time

IST = pytz.timezone("Asia/Kolkata")
IST_OFFSET_SEC = int(5.5 * 3600)  # 19800 seconds to render IST on UTC-based chart timeframes


def _live_signal_is_eligible(
    bar_time: pd.Timestamp,
    timeframe: str,
    live_start: Optional[pd.Timestamp],
    live_windows: List[tuple[pd.Timestamp, Optional[pd.Timestamp]]],
) -> bool:
    signal_time = pd.Timestamp(candle_close_time(bar_time.to_pydatetime(), timeframe))
    return (
        (live_start is None or signal_time >= live_start)
        and (
            not live_windows
            or any(
                start <= signal_time and (end is None or signal_time <= end)
                for start, end in live_windows
            )
        )
    )


def pine_rma(series: pd.Series, length: int) -> pd.Series:
    """Pine Script ta.rma (Running Moving Average / Wilder's Smoothing)"""
    alpha = 1.0 / length
    return series.ewm(alpha=alpha, adjust=False).mean()


def pine_atr(high: pd.Series, low: pd.Series, close: pd.Series, length: int = 14) -> pd.Series:
    """Pine Script ta.atr (RMA of True Range)"""
    prev_close = close.shift(1)
    tr1 = high - low
    tr2 = (high - prev_close).abs()
    tr3 = (low - prev_close).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    return pine_rma(tr, length)


def pine_rsi(close: pd.Series, length: int = 14) -> pd.Series:
    """Pine Script ta.rsi"""
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = (-delta).clip(lower=0)
    
    avg_gain = pine_rma(gain, length)
    avg_loss = pine_rma(loss, length)
    
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    rsi = rsi.fillna(100.0)
    return rsi


def pine_supertrend(high: pd.Series, low: pd.Series, close: pd.Series, length: int = 10, factor: float = 3.0):
    """
    Pine Script ta.supertrend(factor, length)
    Returns: (st_line, st_dir)
    Pine convention: st_dir = -1 (Bullish/Up, stLine is lower band)
                    st_dir = 1 (Bearish/Down, stLine is upper band)
    """
    atr = pine_atr(high, low, close, length)
    hl2 = (high + low) / 2.0
    
    basic_upper = hl2 + factor * atr
    basic_lower = hl2 - factor * atr
    
    n = len(close)
    final_upper = np.zeros(n)
    final_lower = np.zeros(n)
    trend = np.zeros(n, dtype=int)
    st_line = np.zeros(n)
    
    c = close.values
    bu = basic_upper.values
    bl = basic_lower.values
    
    final_upper[0] = bu[0]
    final_lower[0] = bl[0]
    trend[0] = 1
    st_line[0] = final_upper[0]
    
    for i in range(1, n):
        prev_fu = final_upper[i-1]
        prev_fl = final_lower[i-1]
        prev_c = c[i-1]
        prev_trend = trend[i-1]
        
        # Upper band
        if bu[i] < prev_fu or prev_c > prev_fu:
            curr_fu = bu[i]
        else:
            curr_fu = prev_fu
        final_upper[i] = curr_fu
        
        # Lower band
        if bl[i] > prev_fl or prev_c < prev_fl:
            curr_fl = bl[i]
        else:
            curr_fl = prev_fl
        final_lower[i] = curr_fl
        
        # Trend evaluation
        if prev_trend == -1:  # Bullish
            if c[i] < curr_fl:
                curr_trend = 1   # Flip to Bearish
                curr_line = curr_fu
            else:
                curr_trend = -1  # Stay Bullish
                curr_line = curr_fl
        else:  # Bearish
            if c[i] > curr_fu:
                curr_trend = -1  # Flip to Bullish
                curr_line = curr_fl
            else:
                curr_trend = 1   # Stay Bearish
                curr_line = curr_fu
                
        trend[i] = curr_trend
        st_line[i] = curr_line
        
    return pd.Series(st_line, index=close.index), pd.Series(trend, index=close.index)


def pine_vwap(
    df: pd.DataFrame,
    *,
    fallback_to_typical_price: bool = True,
) -> pd.Series:
    """Intraday Daily Session VWAP"""
    hlc3 = (df["high"] + df["low"] + df["close"]) / 3.0
    vol = df["volume"] if "volume" in df else pd.Series(1, index=df.index)
    
    dates = df.index.tz_convert(IST).date if df.index.tz else df.index.date
    dates_series = pd.Series(dates, index=df.index)
    
    pv = hlc3 * vol
    cum_pv = pv.groupby(dates_series).cumsum()
    cum_vol = vol.groupby(dates_series).cumsum()
    
    vwap = cum_pv / cum_vol.replace(0, np.nan)
    return vwap.fillna(hlc3) if fallback_to_typical_price else vwap


class PineBacktester:
    def __init__(
        self,
        strategy_type: str = "pine_ema_supertrend",
        execution_mode: str = "underlying",  # "underlying" or "options_atm"
        initial_capital: float = 100000.0,
        commission_pct: float = 0.03,
        ema_fast: int = 9,
        ema_slow: int = 21,
        st_atr_len: int = 10,
        st_factor: float = 3.0,
        rsi_len: int = 14,
        rsi_buy_min: float = 50.0,
        rsi_buy_max: float = 75.0,
        rsi_sell_max: float = 50.0,
        rsi_sell_min: float = 25.0,
        use_vwap: bool = True,
        atr_len: int = 14,
        sl_mult: float = 1.5,
        rr_ratio: float = 3.0,
        use_target: bool = True,
        use_be: bool = True,
        be_at_r: float = 1.0,
        use_trail: bool = True,
        trail_start_r: float = 1.0,
        trail_mult: float = 2.0,
        use_st_flip: bool = False,
        start_hour: int = 9,
        start_min: int = 30,
        last_entry_hour: int = 14,
        last_entry_min: int = 30,
        exit_hour: int = 15,
        exit_min: int = 0,
        max_trades_per_day: int = 3,
        max_consecutive_losses: int = 2,
        max_overall_loss_pct: float = 20.0,
        days_of_week: Optional[List[int]] = None,
        live_start_time: Optional[datetime] = None,
        live_windows: Optional[List[Dict[str, Optional[str]]]] = None,
        live_timeframe: str = "5m",
    ):
        self.strategy_type = strategy_type
        self.execution_mode = execution_mode
        self.initial_capital = initial_capital
        self.commission_pct = commission_pct
        self.ema_fast = ema_fast
        self.ema_slow = ema_slow
        self.st_atr_len = st_atr_len
        self.st_factor = st_factor
        self.rsi_len = rsi_len
        self.rsi_buy_min = rsi_buy_min
        self.rsi_buy_max = rsi_buy_max
        self.rsi_sell_max = rsi_sell_max
        self.rsi_sell_min = rsi_sell_min
        self.use_vwap = use_vwap
        self.atr_len = atr_len
        self.sl_mult = sl_mult
        self.rr_ratio = rr_ratio
        self.use_target = use_target
        self.use_be = use_be
        self.be_at_r = be_at_r
        self.use_trail = use_trail
        self.trail_start_r = trail_start_r
        self.trail_mult = trail_mult
        self.use_st_flip = use_st_flip
        self.start_hour = start_hour
        self.start_min = start_min
        self.last_entry_hour = last_entry_hour
        self.last_entry_min = last_entry_min
        self.exit_hour = exit_hour
        self.exit_min = exit_min
        self.max_trades_per_day = max_trades_per_day
        self.max_consecutive_losses = max_consecutive_losses
        self.max_overall_loss_pct = max_overall_loss_pct
        if days_of_week is not None and (
            not isinstance(days_of_week, list)
            or any(type(day) is not int or not 0 <= day <= 6 for day in days_of_week)
            or len(set(days_of_week)) != len(days_of_week)
        ):
            raise ValueError(
                "days_of_week must be a duplicate-free list of weekday numbers "
                "from 0 (Monday) to 6 (Sunday)."
            )
        self.days_of_week = None if days_of_week is None else frozenset(days_of_week)
        self.live_start_time = live_start_time
        self.live_windows = live_windows or []
        self.live_timeframe = live_timeframe
        self.open_position = None

    def run(self, df_input: pd.DataFrame):
        self.open_position = None
        df = df_input.copy()
        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC").tz_convert(IST)
        else:
            df.index = df.index.tz_convert(IST)
        live_start = None
        if self.live_start_time is not None:
            live_start = pd.Timestamp(self.live_start_time)
            live_start = (
                live_start.tz_localize(IST)
                if live_start.tzinfo is None
                else live_start.tz_convert(IST)
            )
        live_windows = []
        for window in self.live_windows:
            start = pd.Timestamp(window["start"])
            start = start.tz_localize(IST) if start.tzinfo is None else start.tz_convert(IST)
            end_value = window.get("end")
            end = pd.Timestamp(end_value) if end_value else None
            if end is not None:
                end = end.tz_localize(IST) if end.tzinfo is None else end.tz_convert(IST)
            live_windows.append((start, end))
            
        # Standard Indicators
        df["ema_fast"] = df["close"].ewm(span=self.ema_fast, adjust=False).mean()
        df["ema_slow"] = df["close"].ewm(span=self.ema_slow, adjust=False).mean()
        
        fast_prev = df["ema_fast"].shift(1)
        slow_prev = df["ema_slow"].shift(1)
        df["cross_up"] = (fast_prev <= slow_prev) & (df["ema_fast"] > df["ema_slow"])
        df["cross_down"] = (fast_prev >= slow_prev) & (df["ema_fast"] < df["ema_slow"])
        
        df["st_line"], df["st_dir"] = pine_supertrend(
            df["high"], df["low"], df["close"], length=self.st_atr_len, factor=self.st_factor
        )
        
        df["rsi"] = pine_rsi(df["close"], length=self.rsi_len)
        df["atr"] = pine_atr(df["high"], df["low"], df["close"], length=self.atr_len)
        futures_columns = {
            f"futures_{column}"
            for column in ("high", "low", "close", "volume")
        }
        has_futures_candles = futures_columns.issubset(df.columns)
        if has_futures_candles:
            futures_frame = pd.DataFrame(
                {
                    column: df[f"futures_{column}"]
                    for column in ("high", "low", "close", "volume")
                },
                index=df.index,
            )
            df["vwap"] = pine_vwap(
                futures_frame,
                fallback_to_typical_price=False,
            )
            if "indicator_volume_available" in df.columns:
                available = df["indicator_volume_available"].fillna(False).astype(bool)
                df["vwap"] = df["vwap"].where(available)
            vwap_close = df["futures_close"]
        elif df.attrs.get("vwap_requires_futures"):
            df["vwap"] = np.nan
            vwap_close = pd.Series(np.nan, index=df.index)
        else:
            df["vwap"] = pine_vwap(df)
            vwap_close = df["close"]
        
        # MACD (12, 26, 9)
        ema12 = df["close"].ewm(span=12, adjust=False).mean()
        ema26 = df["close"].ewm(span=26, adjust=False).mean()
        macd = ema12 - ema26
        macd_signal = macd.ewm(span=9, adjust=False).mean()
        df["macd_hist"] = macd - macd_signal
        macd_prev = df["macd_hist"].shift(1)
        df["macd_cross_up"] = (macd_prev <= 0) & (df["macd_hist"] > 0)
        df["macd_cross_down"] = (macd_prev >= 0) & (df["macd_hist"] < 0)

        # Bollinger Bands (20, 2)
        sma20 = df["close"].rolling(20).mean()
        std20 = df["close"].rolling(20).std()
        df["bb_upper"] = sma20 + 2 * std20
        df["bb_lower"] = sma20 - 2 * std20

        # CPR (Central Pivot Range) Calculation per day
        dates_s = pd.Series(df.index.date, index=df.index)
        daily_h = df["high"].groupby(dates_s).transform("max")
        daily_l = df["low"].groupby(dates_s).transform("min")
        daily_c = df["close"].groupby(dates_s).transform("last")
        prev_daily_h = daily_h.shift(1).fillna(daily_h)
        prev_daily_l = daily_l.shift(1).fillna(daily_l)
        prev_daily_c = daily_c.shift(1).fillna(daily_c)
        pivot = (prev_daily_h + prev_daily_l + prev_daily_c) / 3.0
        bc = (prev_daily_h + prev_daily_l) / 2.0
        tc = (pivot - bc) + pivot
        df["cpr_top"] = np.maximum(tc, bc)
        df["cpr_bottom"] = np.minimum(tc, bc)

        # Opening Range 15-min (09:15 to 09:30) High / Low
        orb_highs = {}
        orb_lows = {}
        for d, grp in df.groupby(dates_s):
            m15 = grp[(grp.index.hour == 9) & (grp.index.minute < 30)]
            if not m15.empty:
                orb_highs[d] = m15["high"].max()
                orb_lows[d] = m15["low"].min()
            else:
                orb_highs[d] = grp["high"].iloc[0]
                orb_lows[d] = grp["low"].iloc[0]
        df["orb_high"] = [orb_highs.get(d, 0.0) for d in dates_s]
        df["orb_low"] = [orb_lows.get(d, 0.0) for d in dates_s]

        volume = (
            df["futures_volume"]
            if has_futures_candles
            else df["volume"]
        )
        has_vol = volume.sum() > 0
        if has_vol and self.use_vwap:
            df["vwap_bullish"] = vwap_close > df["vwap"]
            df["vwap_bearish"] = vwap_close < df["vwap"]
            if df.attrs.get("backtest_ignore_missing_volume_conditions"):
                availability = df.get("indicator_volume_available")
                if availability is not None:
                    missing_volume = ~availability.fillna(False).astype(bool)
                else:
                    missing_volume = ~np.isfinite(df["vwap"])
                df["vwap_bullish"] |= missing_volume
                df["vwap_bearish"] |= missing_volume
        elif self.use_vwap and df.attrs.get("vwap_requires_futures"):
            missing_volume_allowed = bool(
                df.attrs.get("backtest_ignore_missing_volume_conditions")
            )
            df["vwap_bullish"] = missing_volume_allowed
            df["vwap_bearish"] = missing_volume_allowed
        else:
            df["vwap_bullish"] = True
            df["vwap_bearish"] = True

        equity = self.initial_capital
        max_loss_amount = self.initial_capital * (self.max_overall_loss_pct / 100.0)
        trading_halted = False
        
        trades = []
        markers = []
        
        position = 0  # 1: Long (CE), -1: Short (PE), 0: None
        position_qty = 0
        entry_price = 0.0
        entry_time = None
        entry_idx = 0
        sl_price = 0.0
        tp_price = 0.0
        peak = 0.0
        trough = 0.0
        risk = 0.0
        
        pending_entry = None  # ('BUY' or 'SELL', atr_val)
        
        current_date = None
        trades_today = 0
        consecutive_losses = 0
        
        start_tod = self.start_hour * 60 + self.start_min
        last_tod = self.last_entry_hour * 60 + self.last_entry_min
        exit_tod = self.exit_hour * 60 + self.exit_min
        
        times = df.index
        opens = df["open"].values
        highs = df["high"].values
        lows = df["low"].values
        closes = df["close"].values
        atrs = df["atr"].values
        cross_ups = df["cross_up"].values
        cross_downs = df["cross_down"].values
        st_dirs = df["st_dir"].values
        rsis = df["rsi"].values
        vwap_bulls = df["vwap_bullish"].values
        vwap_bears = df["vwap_bearish"].values
        macd_ups = df["macd_cross_up"].values
        macd_downs = df["macd_cross_down"].values
        bb_uppers = df["bb_upper"].values
        bb_lowers = df["bb_lower"].values
        cpr_tops = df["cpr_top"].values
        cpr_bottoms = df["cpr_bottom"].values
        orb_hs = df["orb_high"].values
        orb_ls = df["orb_low"].values
        
        n = len(df)
        bar_min = 5
        if n > 1:
            diff_min = int((times[1] - times[0]).total_seconds() / 60)
            if diff_min > 0:
                bar_min = diff_min
                
        # Option Delta scaling
        delta_multiplier = 0.50 if self.execution_mode == "options_atm" else 1.0

        for i in range(1, n):
            t = times[i]
            cur_date = t.date()
            unix_t = int(t.timestamp()) + IST_OFFSET_SEC
            
            # Reset daily trade limits at new day
            if cur_date != current_date:
                current_date = cur_date
                trades_today = 0
                consecutive_losses = 0
                if self.days_of_week is not None:
                    pending_entry = None

            allowed_weekday = (
                self.days_of_week is None or t.weekday() in self.days_of_week
            )
                
            loss_limit_reached = (consecutive_losses >= self.max_consecutive_losses)
            tod = t.hour * 60 + t.minute
            
            # Check Capital Drawdown Stop
            if (self.initial_capital - equity) >= max_loss_amount:
                trading_halted = True
                if position != 0:
                    exit_p = opens[i]
                    pnl = (exit_p - entry_price) * position * position_qty * delta_multiplier
                    comm = (entry_price + exit_p) * position_qty * (self.commission_pct / 100.0)
                    net_pnl = pnl - comm
                    equity += net_pnl
                    trades.append({
                        "entry_time": entry_time,
                        "exit_time": t,
                        "type": "CE (Long)" if position == 1 else "PE (Short)",
                        "entry_price": round(entry_price, 2),
                        "exit_price": round(exit_p, 2),
                        "pnl": round(net_pnl, 2),
                        "return_pct": round((net_pnl / equity) * 100.0, 2),
                        "reason": "Overall Capital Stop",
                        "bars_held": i - entry_idx
                    })
                    position = 0
                    pending_entry = None
                    
            # 1. Fill pending entry at Open of bar i
            just_entered = False
            if pending_entry is not None and not trading_halted and allowed_weekday:
                side, ord_atr = pending_entry
                pending_entry = None
                position = 1 if side == "BUY" else -1
                entry_idx = i
                entry_time = t
                entry_price = opens[i]
                risk = ord_atr * self.sl_mult
                sl_price = entry_price - risk if position == 1 else entry_price + risk
                tp_price = entry_price + risk * self.rr_ratio if position == 1 else entry_price - risk * self.rr_ratio
                peak = highs[i]
                trough = lows[i]
                position_qty = max(1, int(equity / entry_price))
                trades_today += 1
                just_entered = True
                
                markers.append({
                    "time": unix_t,
                    "position": "belowBar" if position == 1 else "aboveBar",
                    "color": "#10b981" if position == 1 else "#ec4899",
                    "shape": "arrowUp" if position == 1 else "arrowDown",
                    "text": f"{'CE' if position == 1 else 'PE'} +{position_qty}"
                })
                
            can_enter = (tod >= start_tod) and ((tod + bar_min) <= last_tod)
            square_off = (tod + bar_min) >= exit_tod
            
            # 2. Check Exits on current bar
            if position != 0:
                exit_triggered = False
                exit_p = 0.0
                reason = ""
                
                # Check intra-bar Stop Loss
                if position == 1 and lows[i] <= sl_price:
                    exit_triggered = True
                    exit_p = min(opens[i], sl_price)
                    reason = "Stop Loss"
                elif position == -1 and highs[i] >= sl_price:
                    exit_triggered = True
                    exit_p = max(opens[i], sl_price)
                    reason = "Stop Loss"
                    
                # Check intra-bar Take Profit
                if not exit_triggered and self.use_target:
                    if position == 1 and highs[i] >= tp_price:
                        exit_triggered = True
                        exit_p = max(opens[i], tp_price)
                        reason = "Target Profit"
                    elif position == -1 and lows[i] <= tp_price:
                        exit_triggered = True
                        exit_p = min(opens[i], tp_price)
                        reason = "Target Profit"
                        
                # 3PM Square-off
                if not exit_triggered and square_off:
                    exit_triggered = True
                    exit_p = closes[i]
                    reason = "3PM Square-off"
                    
                if exit_triggered:
                    pnl = (exit_p - entry_price) * position * position_qty * delta_multiplier
                    comm = (entry_price + exit_p) * position_qty * (self.commission_pct / 100.0)
                    net_pnl = pnl - comm
                    equity += net_pnl
                    
                    if net_pnl < 0:
                        consecutive_losses += 1
                    else:
                        consecutive_losses = 0
                        
                    trades.append({
                        "entry_time": entry_time,
                        "exit_time": t,
                        "type": "CE (Long)" if position == 1 else "PE (Short)",
                        "entry_price": round(entry_price, 2),
                        "exit_price": round(exit_p, 2),
                        "pnl": round(net_pnl, 2),
                        "return_pct": round((net_pnl / equity) * 100.0, 2),
                        "reason": reason,
                        "bars_held": i - entry_idx
                    })
                    
                    is_ce = (position == 1)
                    markers.append({
                        "time": unix_t,
                        "position": "aboveBar" if is_ce else "belowBar",
                        "color": "#10b981" if net_pnl > 0 else "#f43f5e",
                        "shape": "circle",
                        "text": f"{'CE' if is_ce else 'PE'} Exit ({reason})"
                    })
                    position = 0
                    
                # 3. Update Trailing SL at bar close
                if position != 0 and not just_entered:
                    if position == 1:
                        peak = max(peak, highs[i])
                        if self.use_be and (peak - entry_price) >= (risk * self.be_at_r):
                            sl_price = max(sl_price, entry_price)
                        if self.use_trail and (peak - entry_price) >= (risk * self.trail_start_r):
                            sl_price = max(sl_price, peak - atrs[i] * self.trail_mult)
                    elif position == -1:
                        trough = min(trough, lows[i])
                        if self.use_be and (entry_price - trough) >= (risk * self.be_at_r):
                            sl_price = min(sl_price, entry_price)
                        if self.use_trail and (entry_price - trough) >= (risk * self.trail_start_r):
                            sl_price = min(sl_price, trough + atrs[i] * self.trail_mult)
                            
            # 4. Generate Entry Signals at Bar Close (executed next open)
            if position == 0 and pending_entry is None:
                strat = self.strategy_type
                ce_signal = False
                pe_signal = False

                if strat == "orb_15m":
                    # 15-Minute Opening Range Breakout
                    ce_signal = (closes[i] > orb_hs[i]) and (closes[i-1] <= orb_hs[i]) and (rsis[i] > 50)
                    pe_signal = (closes[i] < orb_ls[i]) and (closes[i-1] >= orb_ls[i]) and (rsis[i] < 50)
                elif strat == "cpr_momentum":
                    # Central Pivot Range + 20 EMA Breakout
                    ce_signal = (closes[i] > cpr_tops[i]) and (closes[i] > df["ema_slow"].iloc[i]) and (rsis[i] > 52)
                    pe_signal = (closes[i] < cpr_bottoms[i]) and (closes[i] < df["ema_slow"].iloc[i]) and (rsis[i] < 48)
                elif strat == "bollinger_rsi":
                    # Bollinger Bands Mean Reversion + RSI Oversold Scalp
                    ce_signal = (lows[i] <= bb_lowers[i]) and (rsis[i] < 38) and (closes[i] > opens[i])
                    pe_signal = (highs[i] >= bb_uppers[i]) and (rsis[i] > 62) and (closes[i] < opens[i])
                elif strat == "macd_supertrend":
                    # MACD Cross + Supertrend
                    ce_signal = macd_ups[i] and (st_dirs[i] < 0)
                    pe_signal = macd_downs[i] and (st_dirs[i] > 0)
                else:
                    # Default: Flagship Pine Script EMA 9/21 + Supertrend + RSI + VWAP
                    ce_signal = (
                        cross_ups[i]
                        and (st_dirs[i] < 0)
                        and (rsis[i] > self.rsi_buy_min)
                        and (rsis[i] < self.rsi_buy_max)
                        and ((not self.use_vwap) or vwap_bulls[i])
                    )
                    pe_signal = (
                        cross_downs[i]
                        and (st_dirs[i] > 0)
                        and (rsis[i] < self.rsi_sell_max)
                        and (rsis[i] > self.rsi_sell_min)
                        and ((not self.use_vwap) or vwap_bears[i])
                    )

                # Filter by trading controls
                allowed = (
                    can_enter
                    and allowed_weekday
                    and (trades_today < self.max_trades_per_day)
                    and (not loss_limit_reached)
                    and (not trading_halted)
                    and _live_signal_is_eligible(
                        t,
                        self.live_timeframe,
                        live_start,
                        live_windows,
                    )
                )
                
                if ce_signal and allowed:
                    pending_entry = ("BUY", atrs[i])
                elif pe_signal and allowed:
                    pending_entry = ("SELL", atrs[i])

        # Prepare Lightweight Chart datasets with IST alignment
        candles_data = []
        ema_fast_data = []
        ema_slow_data = []
        supertrend_data = []
        vwap_data = []
        rsi_data = []
        
        for i in range(n):
            unix_t = int(times[i].timestamp()) + IST_OFFSET_SEC
            candles_data.append({
                "time": unix_t,
                "open": round(float(opens[i]), 2),
                "high": round(float(highs[i]), 2),
                "low": round(float(lows[i]), 2),
                "close": round(float(closes[i]), 2),
                "volume": float(df["volume"].iloc[i]) if "volume" in df else 0.0
            })
            ema_fast_data.append({"time": unix_t, "value": round(float(df["ema_fast"].iloc[i]), 2)})
            ema_slow_data.append({"time": unix_t, "value": round(float(df["ema_slow"].iloc[i]), 2)})
            supertrend_data.append({
                "time": unix_t,
                "value": round(float(df["st_line"].iloc[i]), 2),
                "color": "#10b981" if st_dirs[i] < 0 else "#ef4444"
            })
            if "vwap" in df:
                vwap_data.append({"time": unix_t, "value": round(float(df["vwap"].iloc[i]), 2)})
            rsi_data.append({"time": unix_t, "value": round(float(rsis[i]), 2)})

        if position != 0:
            current_price = float(closes[-1])
            gross_pnl = (
                (current_price - entry_price)
                * position
                * position_qty
                * delta_multiplier
            )
            commission = (
                (entry_price + current_price)
                * position_qty
                * (self.commission_pct / 100.0)
            )
            self.open_position = {
                "side": "LONG" if position > 0 else "SHORT",
                "entry_price": round(float(entry_price), 2),
                "current_price": round(current_price, 2),
                "quantity": int(position_qty),
                "unrealized_pnl": round(gross_pnl - commission, 2),
                "stop_loss": round(float(sl_price), 2),
                "take_profit": round(float(tp_price), 2),
                "entry_time": entry_time.isoformat() if entry_time is not None else None,
            }

        trades_df = pd.DataFrame(trades)
        return trades_df, equity, candles_data, markers, ema_fast_data, ema_slow_data, supertrend_data, vwap_data, rsi_data
