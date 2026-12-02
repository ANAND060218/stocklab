import sys
sys.path.append('c:/Users/anand/Desktop/stock/stocklab')
import pandas as pd
import yfinance as yf
from pine_strategy_engine import pine_rma, pine_atr, pine_rsi, pine_supertrend, pine_vwap, IST

df = yf.download('^NSEI', period='60d', interval='5m', progress=False)
if isinstance(df.columns, pd.MultiIndex):
    df.columns = df.columns.get_level_values(0)
df.columns = [c.lower() for c in df.columns]

if df.index.tz is None:
    df.index = df.index.tz_localize("UTC").tz_convert(IST)
else:
    df.index = df.index.tz_convert(IST)

df["ema_fast"] = df["close"].ewm(span=9, adjust=False).mean()
df["ema_slow"] = df["close"].ewm(span=21, adjust=False).mean()
fast_prev = df["ema_fast"].shift(1)
slow_prev = df["ema_slow"].shift(1)
df["cross_up"] = (fast_prev <= slow_prev) & (df["ema_fast"] > df["ema_slow"])
df["cross_down"] = (fast_prev >= slow_prev) & (df["ema_fast"] < df["ema_slow"])

df["st_line"], df["st_dir"] = pine_supertrend(df["high"], df["low"], df["close"], length=10, factor=3.0)
df["rsi"] = pine_rsi(df["close"], length=14)
df["atr"] = pine_atr(df["high"], df["low"], df["close"], length=14)
df["vwap"] = pine_vwap(df)
df["vwap_bullish"] = df["close"] > df["vwap"]
df["vwap_bearish"] = df["close"] < df["vwap"]

tod = df.index.hour * 60 + df.index.minute
df["can_enter"] = (tod >= 9*60 + 30) & ((tod + 5) <= 14*60 + 30)

print(f"Total bars: {len(df)}")
print(f"cross_up count: {df['cross_up'].sum()}")
print(f"cross_down count: {df['cross_down'].sum()}")
print(f"st_dir == -1 (bullish count): {(df['st_dir'] == -1).sum()}")
print(f"st_dir == 1 (bearish count): {(df['st_dir'] == 1).sum()}")
print(f"can_enter count: {df['can_enter'].sum()}")

# Cross up and can_enter
cross_enter = df[df["cross_up"] & df["can_enter"]]
print(f"\ncross_up & can_enter count: {len(cross_enter)}")
if len(cross_enter) > 0:
    for idx, row in cross_enter.head(10).iterrows():
        print(f"Time: {idx} | Fast: {row['ema_fast']:.2f} | Slow: {row['ema_slow']:.2f} | st_dir: {row['st_dir']} | rsi: {row['rsi']:.2f} | close: {row['close']:.2f} | vwap: {row['vwap']:.2f} | vwap_bull: {row['vwap_bullish']}")

