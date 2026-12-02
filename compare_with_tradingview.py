"""
StockLab - TradingView Comparison & Trade Verification Tool
Exports exact trade-by-trade logs to compare against TradingView Strategy Tester
"""

import sys
import os
import pandas as pd
import yfinance as yf
from pine_strategy_engine import PineBacktester

def run_comparison(symbol="^NSEI", timeframe="5m", days=60):
    print("="*70)
    print(f"   STOCKLAB vs TRADINGVIEW VERIFICATION: {symbol} ({timeframe})")
    print("="*70)
    print(f"Downloading real market data ({days} days) from Yahoo Finance...")

    df = yf.download(symbol, period=f"{days}d", interval=timeframe, progress=False)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df.columns = [c.lower() for c in df.columns]

    print(f"Candles loaded: {len(df)} bars from {df.index[0]} to {df.index[-1]}")

    # Note: On spot index (^NSEI), Yahoo does not carry volume, so use_vwap is set to False
    # On stock equities (RELIANCE.NS, etc.), volume is available.
    has_vol = df["volume"].sum() > 0
    use_vwap = has_vol

    bt = PineBacktester(
        initial_capital=100000.0,
        commission_pct=0.03,
        sl_mult=1.5,
        rr_ratio=3.0,
        use_be=True,
        be_at_r=1.0,
        use_trail=True,
        trail_start_r=1.0,
        trail_mult=2.0,
        use_vwap=use_vwap,
        start_hour=9, start_min=30,
        last_entry_hour=14, last_entry_min=30,
        exit_hour=15, exit_min=0,
        max_trades_per_day=3,
        max_consecutive_losses=2,
        max_overall_loss_pct=20.0  # Set sufficiently high so 60-day test runs fully
    )

    trades_df, final_eq = bt.run(df)

    print(f"\nTotal Trades Generated: {len(trades_df)}")
    print(f"Final Capital:         Rs. {final_eq:,.2f}")
    net_pnl = final_eq - 100000.0
    print(f"Net P&L:               Rs. {net_pnl:+,.2f} ({(net_pnl/100000.0)*100:+.2f}%)")

    if not trades_df.empty:
        csv_path = os.path.join(os.path.dirname(__file__), f"trades_{symbol.replace('^', '')}_{timeframe}.csv")
        trades_df.to_csv(csv_path, index=False)
        print(f"\n[OK] Detailed trades saved to CSV: {csv_path}")

        wins = trades_df[trades_df['pnl'] > 0]
        losses = trades_df[trades_df['pnl'] < 0]
        win_rate = (len(wins) / len(trades_df)) * 100
        tot_profit = wins['pnl'].sum() if not wins.empty else 0
        tot_loss = abs(losses['pnl'].sum()) if not losses.empty else 1e-9

        print("\n" + "-"*70)
        print(f"Win Rate:       {win_rate:.1f}% ({len(wins)} Wins / {len(losses)} Losses)")
        print(f"Profit Factor:  {tot_profit/tot_loss:.2f}")
        print(f"Gross Profit:   Rs. {tot_profit:,.2f}")
        print(f"Gross Loss:     Rs. {tot_loss:,.2f}")
        print("-"*70)

        print("\nLast 15 Executed Trades (Compare these times & prices with TradingView):")
        cols = ['entry_time', 'exit_time', 'type', 'entry_price', 'exit_price', 'pnl', 'reason', 'bars_held']
        print(trades_df[cols].tail(15).to_string())

if __name__ == "__main__":
    sym = sys.argv[1] if len(sys.argv) > 1 else "^NSEI"
    run_comparison(symbol=sym)

