import sys
sys.path.append('c:/Users/anand/Desktop/stock/stocklab')
import pandas as pd
import yfinance as yf
from pine_strategy_engine import PineBacktester

def main():
    symbol = "^NSEI"
    print(f"Downloading {symbol} 5m real market data from Yahoo Finance...")
    df = yf.download(symbol, period="60d", interval="5m", progress=False)

    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    print(f"Fetched {len(df)} candles from {df.index[0]} to {df.index[-1]}")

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
        start_hour=9, start_min=30,
        last_entry_hour=14, last_entry_min=30,
        exit_hour=15, exit_min=0,
        max_trades_per_day=3,
        max_consecutive_losses=2,
        max_overall_loss_pct=2.0
    )
    
    trades_df, final_eq = bt.run(df)

    print("\n" + "="*50)
    print("  STOCKLAB - PINE SCRIPT EXACT BACKTEST RESULTS")
    print("="*50)
    print(f"Symbol: NIFTY 50 (5-min)")
    print(f"Initial Capital: Rs. 100,000.00")
    print(f"Final Equity:    Rs. {final_eq:,.2f}")
    net_pnl = final_eq - 100000.0
    print(f"Net P&L:         Rs. {net_pnl:+,.2f} ({(net_pnl/100000.0)*100:+.2f}%)")
    print(f"Total Trades:    {len(trades_df)}")

    if not trades_df.empty:
        wins = trades_df[trades_df['pnl'] > 0]
        losses = trades_df[trades_df['pnl'] < 0]
        win_rate = (len(wins) / len(trades_df)) * 100
        tot_profit = wins['pnl'].sum() if not wins.empty else 0
        tot_loss = abs(losses['pnl'].sum()) if not losses.empty else 1e-9
        pf = tot_profit / tot_loss
        
        print(f"Win Rate:        {win_rate:.1f}% ({len(wins)} wins / {len(losses)} losses)")
        print(f"Profit Factor:   {pf:.2f}")
        print(f"Gross Profit:    Rs. {tot_profit:,.2f}")
        print(f"Gross Loss:      Rs. {tot_loss:,.2f}")
        
        print("\n--- Exit Reason Breakdown ---")
        print(trades_df['reason'].value_counts().to_string())

        print("\n--- All Executed Trades ---")
        for idx, row in trades_df.iterrows():
            print(f"[{row['type']}] Entry: {row['entry_time'].strftime('%Y-%m-%d %H:%M')} @ {row['entry_price']} | Exit: {row['exit_time'].strftime('%H:%M')} @ {row['exit_price']} | PnL: Rs. {row['pnl']:+8.2f} | Reason: {row['reason']}")

if __name__ == "__main__":
    main()

