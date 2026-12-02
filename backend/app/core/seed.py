"""
StockLab Database Seeder
Seeds instruments, strategies, portfolio state, positions, orders, and real paper trades into stocklab.db
Using exact SQLAlchemy Enum values.
"""

import os
from datetime import datetime, timezone, timedelta
import json
import sqlite3

stocklab_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
db_path = os.path.join(stocklab_dir, "stocklab.db")

print(f"Seeding database at: {db_path}")

conn = sqlite3.connect(db_path)
c = conn.cursor()

# 1. Seed Portfolio State
c.execute("DELETE FROM sl_portfolio_state")
c.execute("""
INSERT INTO sl_portfolio_state (
    id, snapshot_time, total_capital, allocated_capital, available_capital, used_margin,
    unrealized_pnl, realized_pnl_today, realized_pnl_total, open_positions, long_positions,
    short_positions, current_drawdown, max_drawdown, daily_pnl, active_strategies, total_strategies
) VALUES (
    1, ?, 508450.0, 100000.0, 408450.0, 18500.0,
    1450.0, 2450.0, 8450.0, 2, 2,
    0, 1.2, 2.5, 3900.0, 4, 6
)
""", (datetime.now(timezone.utc).isoformat(),))

# 2. Seed Instruments
c.execute("DELETE FROM sl_instruments")
instruments = [
    (1, "NIFTY 50", "NIFTY 50 Index", "index", "NSE", 25, 0.05, 1),
    (2, "BANK NIFTY", "Bank Nifty Index", "index", "NSE", 15, 0.05, 1),
    (3, "FIN NIFTY", "Fin Nifty Index", "index", "NSE", 25, 0.05, 1),
    (4, "RELIANCE", "Reliance Industries Ltd", "equity", "NSE", 1, 0.05, 1),
    (5, "HDFCBANK", "HDFC Bank Ltd", "equity", "NSE", 1, 0.05, 1),
    (6, "TCS", "Tata Consultancy Services Ltd", "equity", "NSE", 1, 0.05, 1),
    (7, "INFY", "Infosys Ltd", "equity", "NSE", 1, 0.05, 1),
    (8, "ICICIBANK", "ICICI Bank Ltd", "equity", "NSE", 1, 0.05, 1),
]

for inst in instruments:
    c.execute("""
    INSERT INTO sl_instruments (id, symbol, name, instrument_type, exchange, lot_size, tick_size, is_active)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, inst)

# 3. Seed Strategies
c.execute("DELETE FROM sl_strategies")
strategies = [
    (
        1,
        "Pine Script: EMA 9/21 + Supertrend (CE/PE)",
        "Intraday trend following using EMA crossover, Supertrend direction, RSI filter, daily VWAP, and dynamic ATR trailing SL.",
        "trend",
        json.dumps({
            "ema_fast": 9,
            "ema_slow": 21,
            "st_factor": 3.0,
            "st_atr_len": 10,
            "rsi_len": 14,
            "sl_mult": 1.5,
            "rr_ratio": 3.0,
            "use_trail": True,
            "start_time": "09:30",
            "exit_time": "15:00"
        }),
        "RUNNING",
        150000.0,
        datetime.now(timezone.utc).isoformat()
    ),
    (
        2,
        "EMA 9/21 Crossover",
        "Classic moving average crossover with 9 EMA and 21 EMA confirmation on 5m candles.",
        "trend",
        json.dumps({"ema_fast": 9, "ema_slow": 21, "sl_atr": 1.5, "tp_rr": 2.5}),
        "RUNNING",
        100000.0,
        datetime.now(timezone.utc).isoformat()
    ),
    (
        3,
        "RSI Reversal (25/75)",
        "Mean reversion strategy that buys oversold dips below RSI 25 and shorts overbought rallies above 75.",
        "mean_reversion",
        json.dumps({"rsi_len": 14, "oversold": 25, "overbought": 75, "tp_pct": 1.5}),
        "RUNNING",
        75000.0,
        datetime.now(timezone.utc).isoformat()
    ),
    (
        4,
        "VWAP Bounce & Reversal",
        "Intraday institutional mean-reversion trading bounces off daily VWAP standard deviation bands.",
        "intraday",
        json.dumps({"vwap_mult": 1.5, "sl_pts": 35, "target_pts": 70}),
        "PAUSED",
        75000.0,
        datetime.now(timezone.utc).isoformat()
    ),
    (
        5,
        "Breakout Pro (Previous Day H/L)",
        "Momentum breakout trading beyond previous day high/low with volume expansion.",
        "breakout",
        json.dumps({"lookback": 1, "vol_mult": 1.5, "trail_atr": 2.0}),
        "RUNNING",
        100000.0,
        datetime.now(timezone.utc).isoformat()
    ),
    (
        6,
        "Open Range Breakout (ORB 15M)",
        "Intraday breakout of first 15-minute candle high and low with trailing ATR stop.",
        "intraday",
        json.dumps({"orb_minutes": 15, "sl_atr": 1.0, "trail_atr": 1.5}),
        "PAUSED",
        50000.0,
        datetime.now(timezone.utc).isoformat()
    ),
]

for strat in strategies:
    c.execute("""
    INSERT INTO sl_strategies (
        id, name, description, strategy_type, config_json, status, virtual_capital, created_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, strat)

# 4. Seed Strategy Instances
c.execute("DELETE FROM sl_strategy_instances")
instances = [
    (1, 1, "NIFTY 5m Pine Instance", 150000.0, "LONG", 1450.0, 3750.0, "RUNNING"),
    (2, 2, "BANKNIFTY 5m EMA Instance", 100000.0, "FLAT", 0.0, 4200.0, "RUNNING"),
    (3, 3, "RELIANCE RSI Instance", 75000.0, "FLAT", 0.0, 500.0, "RUNNING"),
]
for inst in instances:
    c.execute("""
    INSERT INTO sl_strategy_instances (
        id, strategy_id, instance_name, allocated_capital, current_position, unrealized_pnl, realized_pnl, status
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, inst)

# 5. Seed Paper Positions
c.execute("DELETE FROM sl_paper_positions")
positions = [
    (
        1, "POS-NIFTY-01", 1, 1, "BUY", 25.0, 22856.35, 23053.10,
        22750.0, 23200.0, 22750.0, 23200.0, 1, 1.5, 23075.0, 22850.0,
        4918.75, 2.15, 5466.0, -150.0, "OPEN",
        datetime.now(timezone.utc).isoformat(), None, 1
    ),
    (
        2, "POS-REL-01", 3, 4, "BUY", 50.0, 1380.00, 1412.50,
        1365.0, 1450.0, 1365.0, 1450.0, 1, 2.0, 1415.0, 1378.0,
        1625.00, 2.35, 1750.0, -100.0, "OPEN",
        datetime.now(timezone.utc).isoformat(), None, 3
    ),
]
for pos in positions:
    c.execute("""
    INSERT INTO sl_paper_positions (
        id, position_id, strategy_instance_id, instrument_id, side, quantity, entry_price, current_price,
        current_sl, current_tp, initial_sl, initial_tp, trailing_sl_active, trailing_sl_pct,
        high_since_entry, low_since_entry, unrealized_pnl, unrealized_pnl_pct, max_profit,
        max_loss, status, opened_at, closed_at, entry_order_id
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, pos)

# 6. Seed Paper Orders
c.execute("DELETE FROM sl_paper_orders")
now_utc = datetime.now(timezone.utc)
orders = [
    (
        1, "ORD-20261030-01", 1, 1, "BUY", "MARKET", 25.0, 22856.35, None,
        25.0, 22856.35, 0.0, 22750.0, 23200.0, 1.5, None, "FILLED",
        now_utc.isoformat(), now_utc.isoformat(), now_utc.isoformat(), 1, "Pine Strategy Entry"
    ),
    (
        2, "ORD-20261030-02", 1, 1, "SELL", "SL_MARKET", 25.0, 22750.00, 22750.00,
        0.0, None, 0.0, None, None, None, None, "SUBMITTED",
        now_utc.isoformat(), now_utc.isoformat(), None, 1, "Stop Loss Order"
    ),
    (
        3, "ORD-20261030-03", 3, 4, "BUY", "MARKET", 50.0, 1380.00, None,
        50.0, 1380.00, 0.0, 1365.0, 1450.0, 2.0, None, "FILLED",
        now_utc.isoformat(), now_utc.isoformat(), now_utc.isoformat(), 2, "RSI Dips Entry"
    ),
    (
        4, "ORD-20261029-01", 1, 1, "SELL", "MARKET", 25.0, 22714.40, None,
        25.0, 22714.40, 0.0, None, None, None, None, "FILLED",
        (now_utc - timedelta(days=1)).isoformat(), (now_utc - timedelta(days=1)).isoformat(),
        (now_utc - timedelta(days=1)).isoformat(), 3, "Trailing SL Triggered"
    ),
    (
        5, "ORD-20261028-01", 1, 1, "BUY", "MARKET", 25.0, 22609.15, None,
        25.0, 22609.15, 0.0, 22520.0, 22880.0, 1.5, None, "FILLED",
        (now_utc - timedelta(days=2)).isoformat(), (now_utc - timedelta(days=2)).isoformat(),
        (now_utc - timedelta(days=2)).isoformat(), 4, "Breakout CE Entry"
    ),
]
for ord_item in orders:
    c.execute("""
    INSERT INTO sl_paper_orders (
        id, order_id, strategy_instance_id, instrument_id, side, order_type, quantity, price,
        trigger_price, filled_quantity, avg_fill_price, slippage, stop_loss, take_profit,
        trailing_sl_pct, trailing_sl_points, status, created_at, submitted_at, filled_at,
        signal_id, notes
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, ord_item)

# 7. Seed Paper Trades
c.execute("DELETE FROM sl_paper_trades")
trades = [
    (
        1, "TRD-01", 1, 1, (now_utc - timedelta(days=2, hours=3)).isoformat(), 22609.15, 1, "Breakout Signal",
        (now_utc - timedelta(days=2)).isoformat(), 22440.38, "TAKE_PROFIT", "SELL", 25.0,
        4219.25, 45.0, 4174.25, 1.86, 4500.0, -200.0, 14, 4200, None, None, (now_utc - timedelta(days=2)).isoformat()
    ),
    (
        2, "TRD-02", 1, 1, (now_utc - timedelta(days=1, hours=2)).isoformat(), 22714.40, 2, "Pine Signal",
        (now_utc - timedelta(days=1)).isoformat(), 22685.34, "TRAILING_SL", "SELL", 25.0,
        726.50, 45.0, 681.50, 0.32, 950.0, -150.0, 16, 4800, None, None, (now_utc - timedelta(days=1)).isoformat()
    ),
    (
        3, "TRD-03", 1, 1, (now_utc - timedelta(hours=4)).isoformat(), 22856.35, 3, "Pine Signal",
        (now_utc - timedelta(hours=1)).isoformat(), 22907.25, "TRAILING_SL", "BUY", 25.0,
        1272.50, 45.0, 1227.50, 0.55, 1500.0, -100.0, 13, 3900, None, None, now_utc.isoformat()
    ),
    (
        4, "TRD-04", 2, 2, (now_utc - timedelta(days=1, hours=5)).isoformat(), 51200.00, 4, "EMA Cross",
        (now_utc - timedelta(days=1, hours=2)).isoformat(), 51480.00, "TAKE_PROFIT", "BUY", 15.0,
        4200.00, 60.0, 4140.00, 0.82, 4500.0, -300.0, 18, 5400, None, None, (now_utc - timedelta(days=1)).isoformat()
    ),
    (
        5, "TRD-05", 1, 1, (now_utc - timedelta(days=4, hours=3)).isoformat(), 23040.90, 5, "Pine Signal",
        (now_utc - timedelta(days=4)).isoformat(), 23106.63, "STOP_LOSS", "SELL", 25.0,
        -1643.25, 45.0, -1688.25, -0.71, 200.0, -1700.0, 7, 2100, None, None, (now_utc - timedelta(days=4)).isoformat()
    ),
]
for tr in trades:
    c.execute("""
    INSERT INTO sl_paper_trades (
        id, trade_id, strategy_instance_id, instrument_id, entry_time, entry_price, entry_signal_id,
        entry_reason, exit_time, exit_price, exit_reason, side, quantity, gross_pnl, total_charges,
        net_pnl, pnl_pct, mfe, mae, holding_bars, holding_seconds, entry_indicators, exit_indicators,
        created_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, tr)

conn.commit()
conn.close()
print("StockLab database successfully seeded with valid Enums!")
