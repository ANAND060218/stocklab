# Algoverse backtest pricing and P&L

## Historical pricing and automatic fallback

Algoverse first tries **Upstox API contract metadata and historical contract candles** for option and futures legs. When those actual contract records are available, underlying candles drive signals and strike selection, and derivative P&L is marked from the selected contract's historical candle close.

If Upstox cannot supply the needed expiry, contract, or candle, the entire run automatically restarts using underlying candles and **estimated Black-Scholes option prices** (futures legs use the underlying price as a proxy). This mode is prominently labeled in the result and includes the reason actual derivative replay was unavailable. The fallback is a simulation, not historical derivative P&L, and is never mixed trade-by-trade with actual contract prices. It uses the engine's assumed 16% volatility and Thursday expiry calculation for options, so expiry holidays, changing implied volatility, futures basis, and actual market liquidity are not reproduced.

## Index volume indicators

Upstox index candles can contain no traded volume. For any Upstox index session with no positive underlying volume, StockLab fetches the nearest eligible NIFTY-family futures contract volume from Upstox's expired-contract API or active instrument catalog. One-minute futures volume is resampled to the strategy interval and aligned to the underlying index candle end timestamps. The index OHLC remains the price input; the aligned futures volume weights VWAP, VWMA, and other volume-dependent indicators. Sessions with actual index volume retain their original volume.

This is explicitly reported as an **index-futures-volume proxy**, not spot-traded index volume or tick-exact spot VWAP. The original underlying volume remains unchanged in candle data and diagnostics. Stocks with actual positive candle volume continue using their own volume. If Upstox cannot provide usable, aligned futures volume, the indicator remains invalid and the backtest reports the reason; it does not fabricate volume or substitute VWMA for VWAP.

### Theoretical fallback formulas

At each strategy candle, `S` is the underlying close and the option strike is selected once at entry. For the estimated expiry, the engine counts days to Thursday; if it is already past the configured intraday end on Thursday, it advances to the following Thursday. It adds the fraction of a day until 15:30 IST, applies a minimum of 0.1 days, then sets `T = DTE / 365`. This is a fixed weekday estimate, not the actual historical exchange expiry.

Constants: `r = 0.07`, `sigma = 0.16`, and standard normal cumulative distribution function `N(x)`.

```text
d1 = [ln(S / K) + (r + sigma^2 / 2) * T] / (sigma * sqrt(T))
d2 = d1 - sigma * sqrt(T)
Call estimate = S * N(d1) - K * exp(-r * T) * N(d2)
Put estimate  = K * exp(-r * T) * N(-d2) - S * N(-d1)
```

The estimate is floored at ₹0.05. When `T <= 0.0001`, it instead uses `max(₹0.05, intrinsic value)`, where call intrinsic value is `max(S-K, 0)` and put intrinsic value is `max(K-S, 0)`.

Fallback strikes use the engine's fixed per-instrument strike step: `ATM = round(S / step) * step`; CE OTM/ITM strikes add/subtract the selected number of steps, and PE OTM/ITM strikes subtract/add them. Quantity uses the engine's configured lot-size table, not date-specific exchange lot metadata. Futures are marked directly at `S`, without futures basis.

For each leg, `Q = lots * lot size`, and `s = slippage percent / 100`:

```text
BUY entry fill = entry estimate * (1 + s)
BUY exit fill  = exit estimate  * (1 - s)
BUY P&L        = Q * (BUY exit fill - BUY entry fill)

SELL entry fill = entry estimate * (1 - s)
SELL exit fill  = exit estimate  * (1 + s)
SELL P&L        = Q * (SELL entry fill - SELL exit fill)

Strategy P&L per trade = sum of its leg P&Ls
Cumulative P&L         = previous cumulative P&L + closed trade P&L
```

The strategy stop/target notional is `max(₹100, sum(entry estimate * Q across legs))`. A stop is triggered at P&L `<= -notional * stop_loss_pct / 100`; a target at P&L `>= notional * take_profit_pct / 100`. A trailing stop activates after peak P&L reaches `notional * trail_when_pct / 100`, then its threshold is `peak P&L - notional * trail_by_pct / 100`. These checks use candle-close marks, not intrabar prices.

Upstox's expired contracts and expired historical-candle endpoints require an **Upstox Plus** subscription and a valid access token configured as `UPSTOX_ACCESS_TOKEN` in the StockLab backend `.env`. Historical expiry metadata may also have limited lookback. As shown by the API response for a January 2024 request returning only an October 2024 expiry, a multi-year underlying history does not guarantee equivalent options-contract history.

- [Get Expiries](https://upstox.com/developer/api-documentation/get-expiries/)
- [Get Expired Option Contracts](https://upstox.com/developer/api-documentation/get-expired-option-contracts/)
- [Get Expired Future Contracts](https://upstox.com/developer/api-documentation/get-expired-future-contracts/)
- [Get Expired Historical Candle Data](https://upstox.com/developer/api-documentation/get-expired-historical-candle-data/)

The result's pricing source and warning distinguish actual contract replay from the automatic estimated fallback.

## P&L and slippage

Let `Q` be contract quantity (`lots × Upstox contract lot size`), `s` the configured slippage percentage divided by 100, and `Pentry`/`Pexit` the historical candle close used at entry/exit.

- **Buy:** entry fill = `Pentry × (1 + s)`; exit fill = `Pexit × (1 - s)`
- **Sell:** entry fill = `Pentry × (1 - s)`; exit fill = `Pexit × (1 + s)`
- **Gross trade P&L:** `+Q × (Pexit - Pentry)` for buys; `+Q × (Pentry - Pexit)` for sells
- **Trade P&L after modeled slippage:** signed quantity times exit-fill minus entry-fill for buys, reversed for sells.
- **Cumulative profit:** sum of closed-trade P&L after modeled slippage, starting at zero.

For example, `0.05` in the Slippage % field means 0.05%, i.e. `s = 0.0005`, applied adversely at both entry and exit. It is no longer treated as a flat rupee amount. Any position still open at the end of the downloaded backtest candles is closed using the final candle.

## What “actual” does and does not mean

- Option and futures prices are from Upstox historical contract OHLC candles; expiry and lot size come from Upstox contract metadata. **Options have strikes; futures do not.**
- The simulator uses candle closes, not historical bid/ask quotes or guaranteed exchange fills. Slippage is a user-configured estimate, not an observed spread.
- Intraday candles are resampled from 1-minute data with bins aligned to the 09:15 IST market open. Resampled bars are timestamped at their **end**, not their beginning, and 1-minute candles are timestamped one minute after their API start time. Thus the trade time and option premium refer to the candle close that was actually used; for example, a 5-minute bar spanning 12:10–12:15 is labeled 12:15. A broker's live LTP, candle high/low, a different interval, or another data vendor's candle can still differ; compare the same contract, timestamp, interval, and candle field.
- Stop/target checks use the candle-close mark. Intrabar order-of-events and intrabar fills are not reconstructed.
- Brokerage, STT, GST, stamp duty, exchange/SEBI charges, and account-specific fees are **not included**. Displayed P&L is after modeled slippage, not net after all transaction costs.
- If an Upstox response lacks an expiry, contract, or candle at a needed timestamp, the entire run switches to the clearly labeled theoretical fallback instead of mixing actual and estimated prices.

## Code locations

- `backend/app/market_data/upstox_derivatives.py`: Upstox expiry/contract lookup, historical candle loading, timestamp matching, and fail-fast behavior.
- Expiry discovery combines the expired-expiry API with active option contracts, since the expired-expiry list can end before the upcoming expiry needed for a recent historical trade date. Nearest and next expiries follow API-returned dates; monthly selection requires `weekly: false` from Upstox contract metadata.
- For a historical trade date, an API-returned expiry far outside the selected weekly/monthly window is rejected. This prevents a partial/limited expiry response from silently assigning a later, unrelated contract to an earlier trade date.
- Expired candle requests end no later than that contract's API-reported expiry date. This avoids Upstox `UDAPI1148 Invalid date range` when the selected backtest end date is later than the contract expiry.
- Contract candles are requested from the contract's first-needed trade date, not the overall backtest start, and longer ranges are split into bounded 28-day requests. If Upstox has no candle for the selected contract/date, the backtest stops with an explicit historical-data error.
- When contract history is missing, the API reruns the whole strategy with estimated theoretical prices and returns the original Upstox error as a visible warning instead of presenting the result as actual derivative P&L.
- Both underlying and derivative intraday resampling use the NSE session open (09:15 IST) as the interval anchor and label bars at their close, keeping trade timestamps, option prices, and chart markers aligned for 1m, 3m, 5m, 10m, 15m, 30m, and hourly intervals.
- Long-run chart downsampling groups consecutive bars within each trading session and keeps aggregated open/high/low/close at the last source timestamp. This avoids creating artificial overnight candles at wall-clock bucket boundaries. For ranges longer than 120 days the chart opens on the latest 90 calendar days; `Fit All` still shows the entire range, where candles necessarily appear smaller due to the wider time span.
- Chart markers that fall on the same displayed bar are grouped into concise entry/exit labels to reduce overlap on long ranges.
- `algoverse_unified_engine.py`: contract-based P&L, percentage slippage, cumulative profit, and backtest-end close.
- `backend/app/api/backtest.py`: selects historical versus explicit theoretical mode.
- `frontend/src/components/AlgoverseStudio.tsx`: pricing-mode selector and result source display.
