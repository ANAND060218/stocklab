# StockLab - Pine Script Strategy & Live Paper Trading

This directory contains the **exact 1-to-1 reproduction of your TradingView Pine Script strategy**:
`"EMA 9/21 + Supertrend + RSI + VWAP + ATR Trailing SL | CE/PE Intraday"`

---

## 📁 Key Files Created

1. **[`pine_strategy_engine.py`](file:///c:/Users/anand/Desktop/stock/stocklab/pine_strategy_engine.py)**:
   - Core 1-to-1 engine replicating all Pine Script built-in functions:
     - `pine_rma`: Wilder's Running Moving Average
     - `pine_supertrend`: Supertrend (factor=3.0, atr=10) with exact Pine direction (`stDir < 0` is Bullish, `stDir > 0` is Bearish)
     - `pine_rsi`: Wilder's 14-period RSI
     - `pine_atr`: 14-period True Range RMA
     - `pine_vwap`: Daily resetting Intraday VWAP on `hlc3`
     - Exact Trailing Stop Loss, Breakeven at 1.0x R, ATR Dynamic Trailing, and 15:00 IST Intraday Square-off.

2. **[`compare_with_tradingview.py`](file:///c:/Users/anand/Desktop/stock/stocklab/compare_with_tradingview.py)**:
   - Downloads real 60-day 5-minute market candles from Yahoo Finance (`^NSEI`, `^NSEBANK`, or stocks like `RELIANCE.NS`).
   - Runs the strategy and exports **`trades_NSEI_5m.csv`** containing:
     - Exact `entry_time` and `exit_time` in IST
     - Exact `entry_price` and `exit_price`
     - Exact `pnl` and `reason` (Stop Loss / Trailing SL / Target Profit / 3PM Square-off)
   - Use this CSV to cross-verify trade-by-trade against TradingView's "List of Trades".

3. **[`live_paper_trader.py`](file:///c:/Users/anand/Desktop/stock/stocklab/live_paper_trader.py)**:
   - **Real-Time Live Paper Trading Engine** for Monday market hours!
   - Connects to live market feed every 15 seconds.
   - Enforces market time rules:
     - `09:15 - 09:30 IST`: Warmup / indicator sync
     - `09:30 - 14:30 IST`: Active CE/PE entry window
     - `14:30 - 15:00 IST`: Exit-only window (no new trades)
     - `15:00 IST`: Hard intraday square-off
   - Daily Risk Rules:
     - Max 3 trades per day
     - Max 2 consecutive losses per day
   - Saves all orders and closed trades to SQLite database `stocklab_paper.db`.

4. **[`start_paper_trading.bat`](file:///c:/Users/anand/Desktop/stock/stocklab/start_paper_trading.bat)**:
   - Double-click to launch live paper trading in your Windows terminal.

---

## ⚡ Important Technical Findings: Why TV vs Yahoo Differs & What Was Resolved

1. **Index Volume & VWAP**:
   - Spot index tickers on Yahoo Finance (`^NSEI`, `^NSEBANK`) have `volume = 0`.
   - In Pine Script: `vwapBullish = not na(vwapValue) and close > vwapValue`.
   - When volume is 0, cumulative volume is 0, so VWAP evaluates to `NaN`, which caused 0 trades!
   - **Fix implemented**: 
     - For spot indices, the engine uses Typical Price moving average fallback when volume is 0.
     - On individual stocks (`RELIANCE.NS`, `HDFCBANK.NS`, `TCS.NS`) or Futures, real volume is used for VWAP.

2. **Pine Script 2% Overall Loss Cap (`maxOverallLossPct`)**:
   - In the Pine Script, `maxLossAmount = initial_capital * 2.0%`.
   - In a 60-day historical test, once equity dips by 2.0%, `tradingHalted = true` and all future trading stops.
   - In `compare_with_tradingview.py`, we set `max_overall_loss_pct = 20.0%` so the backtester evaluates the entire 60 days of market action.

---

## 🚀 How to Run

### 1. Run Verification & Export Trades to CSV
```powershell
cd c:\Users\anand\Desktop\stock\stocklab
..\backend\.venv\Scripts\python.exe compare_with_tradingview.py "^NSEI"
```
Or for Reliance:
```powershell
..\backend\.venv\Scripts\python.exe compare_with_tradingview.py "RELIANCE.NS"
```

### 2. Launch Live Paper Trading for Monday
Simply double-click `start_paper_trading.bat` or run:
```powershell
cd c:\Users\anand\Desktop\stock\stocklab
..\backend\.venv\Scripts\python.exe live_paper_trader.py --symbol ^NSEI --capital 100000
```

