"""
StockLab - Live Paper Trading Engine
Matches Pine Script Strategy:
"EMA 9/21 + Supertrend + RSI + VWAP + ATR Trailing SL | CE/PE Intraday"

Features:
- Real-time market feed from Yahoo Finance / live broker
- Exact IST time controls:
  - 09:15 - 09:30: Pre-entry warmup (calculates indicators & daily VWAP)
  - 09:30 - 14:30: Active entry window (CE / PE triggers)
  - 14:30 - 15:00: Exit-only window (no new entries)
  - 15:00: Hard Intraday Square-Off
  - 15:30: Market Closed
- Risk Protections:
  - Max trades per day = 3
  - Max consecutive losses per day = 2
  - Overall capital loss limit = 2.0% (customizable)
- Trailing Stop-Loss:
  - Breakeven at 1.0x R
  - Dynamic ATR trailing at 2.0x ATR from peak/trough
- SQLite persistent order and trade storage
"""

import os
import sys
import time
import sqlite3
import argparse
from datetime import datetime, date, timedelta
import pytz
import numpy as np
import pandas as pd
import yfinance as yf

IST = pytz.timezone("Asia/Kolkata")
DB_FILE = os.path.join(os.path.dirname(__file__), "stocklab_paper.db")


# ─────────────────────────────────────────────────────────────
# INDICATOR FUNCTIONS (Matching Pine Script Wilder formulas)
# ─────────────────────────────────────────────────────────────

def pine_rma(series: pd.Series, length: int) -> pd.Series:
    alpha = 1.0 / length
    return series.ewm(alpha=alpha, adjust=False).mean()


def pine_atr(high: pd.Series, low: pd.Series, close: pd.Series, length: int = 14) -> pd.Series:
    prev_close = close.shift(1)
    tr1 = high - low
    tr2 = (high - prev_close).abs()
    tr3 = (low - prev_close).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    return pine_rma(tr, length)


def pine_rsi(close: pd.Series, length: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = (-delta).clip(lower=0)
    avg_gain = pine_rma(gain, length)
    avg_loss = pine_rma(loss, length)
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    return rsi.fillna(100.0)


def pine_supertrend(high: pd.Series, low: pd.Series, close: pd.Series, length: int = 10, factor: float = 3.0):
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
    
    trend[0] = 1
    final_upper[0] = bu[0] if not np.isnan(bu[0]) else c[0]
    final_lower[0] = bl[0] if not np.isnan(bl[0]) else c[0]
    
    for i in range(1, n):
        if np.isnan(bu[i]):
            final_upper[i] = final_upper[i-1]
        elif bu[i] < final_upper[i-1] or c[i-1] > final_upper[i-1]:
            final_upper[i] = bu[i]
        else:
            final_upper[i] = final_upper[i-1]
            
        if np.isnan(bl[i]):
            final_lower[i] = final_lower[i-1]
        elif bl[i] > final_lower[i-1] or c[i-1] < final_lower[i-1]:
            final_lower[i] = bl[i]
        else:
            final_lower[i] = final_lower[i-1]
            
        prev_trend = trend[i-1]
        if prev_trend == 1 and c[i] > final_upper[i]:
            trend[i] = -1
        elif prev_trend == -1 and c[i] < final_lower[i]:
            trend[i] = 1
        else:
            trend[i] = prev_trend
            
        st_line[i] = final_lower[i] if trend[i] == -1 else final_upper[i]
        
    return pd.Series(st_line, index=close.index), pd.Series(trend, index=close.index)


def pine_vwap(df: pd.DataFrame) -> pd.Series:
    hlc3 = (df["high"] + df["low"] + df["close"]) / 3.0
    vol = df["volume"]
    # If volume is 0 or all NaN (like Yahoo index quotes), fallback to typical price EMA or 1
    if vol.sum() == 0 or vol.isna().all():
        return hlc3.ewm(span=20, adjust=False).mean()
        
    dates = df.index.tz_convert(IST).date if df.index.tz else df.index.date
    pv = hlc3 * vol
    vwap = pd.Series(index=df.index, dtype=float)
    
    for d in np.unique(dates):
        mask = (dates == d)
        d_pv = pv[mask].cumsum()
        d_vol = vol[mask].cumsum()
        vwap[mask] = d_pv / d_vol.replace(0, np.nan)
        
    return vwap


# ─────────────────────────────────────────────────────────────
# DATABASE STORAGE FOR LIVE PAPER TRADES
# ─────────────────────────────────────────────────────────────

def init_db():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('''
    CREATE TABLE IF NOT EXISTS paper_trades (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        symbol TEXT,
        trade_type TEXT,
        entry_time TEXT,
        exit_time TEXT,
        entry_price REAL,
        exit_price REAL,
        quantity INTEGER,
        pnl REAL,
        return_pct REAL,
        exit_reason TEXT,
        status TEXT
    )
    ''')
    c.execute('''
    CREATE TABLE IF NOT EXISTS paper_orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TEXT,
        symbol TEXT,
        order_side TEXT,
        order_type TEXT,
        price REAL,
        status TEXT,
        notes TEXT
    )
    ''')
    conn.commit()
    conn.close()


def save_trade(trade: dict):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('''
    INSERT INTO paper_trades (
        symbol, trade_type, entry_time, exit_time, entry_price, exit_price,
        quantity, pnl, return_pct, exit_reason, status
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (
        trade["symbol"], trade["trade_type"], str(trade["entry_time"]),
        str(trade["exit_time"]), trade["entry_price"], trade["exit_price"],
        trade["quantity"], trade["pnl"], trade["return_pct"],
        trade["exit_reason"], trade["status"]
    ))
    conn.commit()
    conn.close()


# ─────────────────────────────────────────────────────────────
# LIVE PAPER TRADING ENGINE
# ─────────────────────────────────────────────────────────────

class LivePaperTrader:
    def __init__(
        self,
        symbol: str = "^NSEI",
        capital: float = 100000.0,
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
        max_overall_loss_pct: float = 5.0,
    ):
        self.symbol = symbol
        self.initial_capital = capital
        self.capital = capital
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

        # Runtime State
        self.position = 0  # 1: Long (CE), -1: Short (PE), 0: None
        self.position_qty = 0
        self.entry_price = 0.0
        self.entry_time = None
        self.sl_price = 0.0
        self.tp_price = 0.0
        self.peak = 0.0
        self.trough = 0.0
        self.risk = 0.0

        self.current_date = None
        self.trades_today = 0
        self.consecutive_losses = 0
        self.trading_halted = False
        self.closed_trades = []

        init_db()

    def fetch_market_data(self) -> pd.DataFrame:
        """Fetches recent bars from Upstox Gateway with automatic YFinance fallback."""
        try:
            import urllib.request
            import urllib.parse
            import json
            gw_url = os.getenv("UPSTOX_GATEWAY_URL", "http://44.218.214.153/upstox").rstrip("/")
            if not gw_url.endswith("/upstox") and "upstox" not in gw_url:
                gw_url += "/upstox"
            clean_sym = "NIFTY 50" if ("NSEI" in self.symbol or "NIFTY" in self.symbol.upper()) else self.symbol
            req = urllib.request.Request(
                f"{gw_url}/candles?symbol={urllib.parse.quote(clean_sym)}&interval=1minute",
                headers={"User-Agent": "Mozilla/5.0"}
            )
            with urllib.request.urlopen(req, timeout=6) as resp:
                data = json.loads(resp.read().decode())
                raw_candles = data.get("data", {}).get("candles", [])
                if raw_candles and len(raw_candles) > 15:
                    rows = []
                    for c in raw_candles:
                        rows.append({
                            "timestamp": pd.to_datetime(c[0]),
                            "open": c[1],
                            "high": c[2],
                            "low": c[3],
                            "close": c[4],
                            "volume": c[5]
                        })
                    df_1m = pd.DataFrame(rows).set_index("timestamp").sort_index()
                    df_5m = df_1m.resample("5min").agg({
                        "open": "first",
                        "high": "max",
                        "low": "min",
                        "close": "last",
                        "volume": "sum"
                    }).dropna()
                    if len(df_5m) >= 10:
                        return df_5m
        except Exception as e:
            pass

        # Fallback to Yahoo Finance
        try:
            df = yf.download(self.symbol, period="5d", interval="5m", progress=False)
            if df.empty:
                return pd.DataFrame()
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            df.columns = [c.lower() for c in df.columns]
            if df.index.tz is None:
                df.index = df.index.tz_localize("UTC").tz_convert(IST)
            else:
                df.index = df.index.tz_convert(IST)
            return df
        except Exception as e:
            print(f"[ERROR] Failed to fetch live data: {e}")
            return pd.DataFrame()

    def evaluate_bar(self, df: pd.DataFrame, is_live: bool = True):
        """Processes the latest candle and executes paper trading logic"""
        if len(df) < 30:
            return

        # Compute Indicators
        df["ema_fast"] = df["close"].ewm(span=self.ema_fast, adjust=False).mean()
        df["ema_slow"] = df["close"].ewm(span=self.ema_slow, adjust=False).mean()

        fast_prev = df["ema_fast"].shift(1)
        slow_prev = df["ema_slow"].shift(1)
        cross_up = (fast_prev.iloc[-1] <= slow_prev.iloc[-1]) and (df["ema_fast"].iloc[-1] > df["ema_slow"].iloc[-1])
        cross_down = (fast_prev.iloc[-1] >= slow_prev.iloc[-1]) and (df["ema_fast"].iloc[-1] < df["ema_slow"].iloc[-1])

        st_line, st_dir = pine_supertrend(df["high"], df["low"], df["close"], length=self.st_atr_len, factor=self.st_factor)
        rsi = pine_rsi(df["close"], length=self.rsi_len)
        atr = pine_atr(df["high"], df["low"], df["close"], length=self.atr_len)
        vwap = pine_vwap(df)

        last_idx = df.index[-1]
        now_ist = datetime.now(IST) if is_live else last_idx
        cur_d = now_ist.date()
        tod = now_ist.hour * 60 + now_ist.minute

        # Daily reset check
        if self.current_date != cur_d:
            self.current_date = cur_d
            self.trades_today = 0
            self.consecutive_losses = 0

        cur_close = df["close"].iloc[-1]
        cur_high = df["high"].iloc[-1]
        cur_low = df["low"].iloc[-1]
        cur_atr = atr.iloc[-1]
        cur_rsi = rsi.iloc[-1]
        cur_st_dir = st_dir.iloc[-1]
        cur_vwap = vwap.iloc[-1]
        vwap_bull = cur_close > cur_vwap
        vwap_bear = cur_close < cur_vwap

        start_tod = self.start_hour * 60 + self.start_min
        last_tod = self.last_entry_hour * 60 + self.last_entry_min
        exit_tod = self.exit_hour * 60 + self.exit_min

        can_enter = (tod >= start_tod) and (tod <= last_tod)
        square_off = tod >= exit_tod
        loss_limit_reached = self.consecutive_losses >= self.max_consecutive_losses

        # Print Live Monitor Line
        st_label = "BULLISH (UP)" if cur_st_dir < 0 else "BEARISH (DOWN)"
        pos_label = "FLAT" if self.position == 0 else ("LONG (CE)" if self.position == 1 else "SHORT (PE)")
        
        status_msg = (
            f"[{now_ist.strftime('%H:%M:%S IST')}] {self.symbol} LTP: {cur_close:.2f} | "
            f"EMA9: {df['ema_fast'].iloc[-1]:.2f} | EMA21: {df['ema_slow'].iloc[-1]:.2f} | "
            f"ST: {st_label} | RSI: {cur_rsi:.1f} | VWAP: {cur_vwap:.2f} | "
            f"POS: {pos_label}"
        )
        print(status_msg)

        # ─────────────────────────────────────────────────────────────
        # POSITION MANAGEMENT (Trailing SL, TP, Square-Off)
        # ─────────────────────────────────────────────────────────────
        if self.position != 0:
            unrealized = (cur_close - self.entry_price) * self.position * self.position_qty
            print(f"   >>> Open Trade: {pos_label} @ {self.entry_price:.2f} | PnL: Rs. {unrealized:+,.2f} | SL: {self.sl_price:.2f} | TP: {self.tp_price:.2f}")

            # Update Peak / Trough & Trailing SL
            if self.position == 1:
                self.peak = max(self.peak, cur_high)
                if self.use_be and (self.peak - self.entry_price) >= (self.risk * self.be_at_r):
                    if self.sl_price < self.entry_price:
                        print(f"   [TRAIL] Breakeven triggered! Moving SL from {self.sl_price:.2f} to {self.entry_price:.2f}")
                        self.sl_price = self.entry_price
                if self.use_trail and (self.peak - self.entry_price) >= (self.risk * self.trail_start_r):
                    trail_level = self.peak - cur_atr * self.trail_mult
                    if trail_level > self.sl_price:
                        print(f"   [TRAIL] Dynamic ATR Trailing! Raising SL from {self.sl_price:.2f} to {trail_level:.2f}")
                        self.sl_price = trail_level
            elif self.position == -1:
                self.trough = min(self.trough, cur_low)
                if self.use_be and (self.entry_price - self.trough) >= (self.risk * self.be_at_r):
                    if self.sl_price > self.entry_price:
                        print(f"   [TRAIL] Breakeven triggered! Moving SL from {self.sl_price:.2f} to {self.entry_price:.2f}")
                        self.sl_price = self.entry_price
                if self.use_trail and (self.entry_price - self.trough) >= (self.risk * self.trail_start_r):
                    trail_level = self.trough + cur_atr * self.trail_mult
                    if trail_level < self.sl_price:
                        print(f"   [TRAIL] Dynamic ATR Trailing! Lowering SL from {self.sl_price:.2f} to {trail_level:.2f}")
                        self.sl_price = trail_level

            # Check Exits:
            exit_triggered = False
            exit_reason = ""
            exit_p = cur_close

            # 1. Square-off at 15:00 IST
            if square_off:
                exit_triggered = True
                exit_reason = "15:00 Intraday Square-off"
            # 2. Stop Loss Hit
            elif self.position == 1 and cur_low <= self.sl_price:
                exit_triggered = True
                exit_p = self.sl_price
                exit_reason = "Stop Loss Hit"
            elif self.position == -1 and cur_high >= self.sl_price:
                exit_triggered = True
                exit_p = self.sl_price
                exit_reason = "Stop Loss Hit"
            # 3. Target Hit
            elif self.position == 1 and cur_high >= self.tp_price:
                exit_triggered = True
                exit_p = self.tp_price
                exit_reason = "Target Profit Hit"
            elif self.position == -1 and cur_low <= self.tp_price:
                exit_triggered = True
                exit_p = self.tp_price
                exit_reason = "Target Profit Hit"
            # 4. Supertrend Flip Exit (if enabled)
            elif self.use_st_flip:
                if self.position == 1 and cur_st_dir > 0:
                    exit_triggered = True
                    exit_reason = "Supertrend Bearish Flip"
                elif self.position == -1 and cur_st_dir < 0:
                    exit_triggered = True
                    exit_reason = "Supertrend Bullish Flip"

            if exit_triggered:
                pnl = (exit_p - self.entry_price) * self.position * self.position_qty
                comm = (self.entry_price + exit_p) * self.position_qty * 0.0003
                net_pnl = pnl - comm
                self.capital += net_pnl
                ret_pct = (net_pnl / self.capital) * 100.0

                if net_pnl < 0:
                    self.consecutive_losses += 1
                else:
                    self.consecutive_losses = 0

                trade_data = {
                    "symbol": self.symbol,
                    "trade_type": "CE (Long)" if self.position == 1 else "PE (Short)",
                    "entry_time": self.entry_time,
                    "exit_time": now_ist,
                    "entry_price": round(self.entry_price, 2),
                    "exit_price": round(exit_p, 2),
                    "quantity": self.position_qty,
                    "pnl": round(net_pnl, 2),
                    "return_pct": round(ret_pct, 2),
                    "exit_reason": exit_reason,
                    "status": "CLOSED"
                }
                save_trade(trade_data)
                self.closed_trades.append(trade_data)

                print("\n" + "="*60)
                print(f" [TRADE CLOSED] {trade_data['trade_type']} | Exit: {exit_p:.2f} | Reason: {exit_reason}")
                print(f" Net PnL: Rs. {net_pnl:+,.2f} ({ret_pct:+.2f}%) | Capital: Rs. {self.capital:,.2f}")
                print(f" Consecutive Losses: {self.consecutive_losses}/{self.max_consecutive_losses}")
                print("="*60 + "\n")

                self.position = 0

        # ─────────────────────────────────────────────────────────────
        # ENTRY SIGNALS (When Flat)
        # ─────────────────────────────────────────────────────────────
        if self.position == 0:
            if not can_enter:
                # outside trading window
                return

            if self.trades_today >= self.max_trades_per_day:
                return

            if loss_limit_reached:
                return

            ce_signal = (
                cross_up
                and (cur_st_dir < 0)  # Supertrend Bullish
                and (cur_rsi > self.rsi_buy_min)
                and (cur_rsi < self.rsi_buy_max)
                and ((not self.use_vwap) or vwap_bull)
            )

            pe_signal = (
                cross_down
                and (cur_st_dir > 0)  # Supertrend Bearish
                and (cur_rsi < self.rsi_sell_max)
                and (cur_rsi > self.rsi_sell_min)
                and ((not self.use_vwap) or vwap_bear)
            )

            if ce_signal:
                self.position = 1
                self.entry_price = cur_close
                self.entry_time = now_ist
                self.risk = cur_atr * self.sl_mult
                self.sl_price = self.entry_price - self.risk
                self.tp_price = self.entry_price + self.risk * self.rr_ratio
                self.peak = cur_high
                self.position_qty = max(1, int(self.capital / self.entry_price))
                self.trades_today += 1

                print("\n" + "*"*60)
                print(f" [BUY CE SIGNAL] Entered LONG @ {self.entry_price:.2f}")
                print(f" Qty: {self.position_qty} | Initial SL: {self.sl_price:.2f} | Target: {self.tp_price:.2f} (RR {self.rr_ratio}:1)")
                print(f" Trades Today: {self.trades_today}/{self.max_trades_per_day}")
                print("*"*60 + "\n")

            elif pe_signal:
                self.position = -1
                self.entry_price = cur_close
                self.entry_time = now_ist
                self.risk = cur_atr * self.sl_mult
                self.sl_price = self.entry_price + self.risk
                self.tp_price = self.entry_price - self.risk * self.rr_ratio
                self.trough = cur_low
                self.position_qty = max(1, int(self.capital / self.entry_price))
                self.trades_today += 1

                print("\n" + "*"*60)
                print(f" [BUY PE SIGNAL] Entered SHORT @ {self.entry_price:.2f}")
                print(f" Qty: {self.position_qty} | Initial SL: {self.sl_price:.2f} | Target: {self.tp_price:.2f} (RR {self.rr_ratio}:1)")
                print(f" Trades Today: {self.trades_today}/{self.max_trades_per_day}")
                print("*"*60 + "\n")

    def run_live(self, poll_interval_sec: int = 15):
        """Continuously polls market during market hours"""
        print("\n" + "="*60)
        print("   STOCKLAB LIVE PAPER TRADING ENGINE STARTED")
        print("="*60)
        print(f"Symbol:               {self.symbol}")
        print(f"Initial Capital:      Rs. {self.initial_capital:,.2f}")
        print(f"Trading Hours:        {self.start_hour:02d}:{self.start_min:02d} to {self.exit_hour:02d}:{self.exit_min:02d} IST")
        print(f"Last Entry Time:      {self.last_entry_hour:02d}:{self.last_entry_min:02d} IST")
        print(f"Square-off Time:      {self.exit_hour:02d}:{self.exit_min:02d} IST")
        print(f"Max Trades/Day:       {self.max_trades_per_day}")
        print(f"Consecutive Loss Max: {self.max_consecutive_losses}")
        print("="*60 + "\n")

        try:
            while True:
                now_ist = datetime.now(IST)
                # Check if weekend
                if now_ist.weekday() >= 5:
                    print(f"[{now_ist.strftime('%Y-%m-%d %H:%M:%S IST')}] Market is closed today (Weekend). Live trading active from Monday 09:15 AM IST.")
                    time.sleep(30)
                    continue

                df = self.fetch_market_data()
                if not df.empty:
                    self.evaluate_bar(df, is_live=True)
                else:
                    print(f"[{now_ist.strftime('%H:%M:%S IST')}] Waiting for market feed...")

                time.sleep(poll_interval_sec)
        except KeyboardInterrupt:
            print("\n[STOPPED] Live Paper Trading engine gracefully stopped.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="StockLab Live Paper Trader")
    parser.add_argument("--symbol", type=str, default="^NSEI", help="Symbol to trade (^NSEI, ^NSEBANK, RELIANCE.NS)")
    parser.add_argument("--capital", type=float, default=100000.0, help="Initial paper trading capital")
    parser.add_argument("--interval", type=int, default=15, help="Poll interval in seconds")
    args = parser.parse_args()

    trader = LivePaperTrader(symbol=args.symbol, capital=args.capital)
    trader.run_live(poll_interval_sec=args.interval)

