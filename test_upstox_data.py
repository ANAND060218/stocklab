import urllib.request
import urllib.parse
import json
import os

token = os.environ.get("UPSTOX_ACCESS_TOKEN")
if not token:
    raise SystemExit("Set UPSTOX_ACCESS_TOKEN before running this script.")
headers = {
    "Authorization": f"Bearer {token}",
    "Accept": "application/json",
    "User-Agent": "Mozilla/5.0"
}

# Test 1minute intraday
url_candle = "https://api.upstox.com/v2/historical-candle/intraday/NSE_INDEX%7CNifty%2050/1minute"
req = urllib.request.Request(url_candle, headers=headers)
with urllib.request.urlopen(req) as resp:
    data = json.loads(resp.read().decode())
    candles = data.get("data", {}).get("candles", [])
    print(f"Intraday 1-min candles count: {len(candles)}")
    if candles:
        print(f"Latest 1-min candle: {candles[0]}")
        print(f"Oldest 1-min candle: {candles[-1]}")

# Test historical candle (to_date/from_date)
# /v2/historical-candle/{instrument_key}/{interval}/{to_date}/{from_date}
url_hist = "https://api.upstox.com/v2/historical-candle/NSE_INDEX%7CNifty%2050/30minute/2026-11-05/2026-10-01"
req2 = urllib.request.Request(url_hist, headers=headers)
try:
    with urllib.request.urlopen(req2) as resp2:
        data2 = json.loads(resp2.read().decode())
        candles2 = data2.get("data", {}).get("candles", [])
        print(f"Historical 30-min candles count: {len(candles2)}")
        if candles2:
            print(f"Sample historical candle: {candles2[0]}")
except Exception as e:
    print(f"Hist error: {e}")
