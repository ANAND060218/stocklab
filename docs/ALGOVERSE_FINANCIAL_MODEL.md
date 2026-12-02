# Algoverse financial model

## Data provenance

Historical derivative replay uses the Upstox integration in
`backend/app/market_data/upstox_derivatives.py`. The project-level Upstox
reference is `upstox_document.txt`, whose relevant sections are:

- Historical Candle Data V3 and Intraday Candle Data V3
- Expired Instruments: expiries, expired option/future contracts, and expired
  historical candle data
- Charges and Brokerage Details
- Margins and Margin Details
- Option Contracts and market quotes

When an actual derivative contract candle is missing, the integration raises
`HistoricalMarketDataError`. It does not substitute Black-Scholes pricing for
historical contract execution.

Historical underlying and contract candles are normalized to Asia/Kolkata and
weekend provider-padding rows are discarded before resampling. This prevents a
closed-session date from being treated as a tradable candle while preserving an
explicit error for missing weekday contract prices.

Black-Scholes remains available only as an explicitly labeled theoretical mode.
It must not be reported as actual historical contract execution.

## Content-addressed candle archives

Backtests persist the underlying candles and each fetched derivative contract
series as local Parquet files under the configured `PARQUET_DATA_DIR`, alongside
a JSON manifest. The SHA-256 archive identity covers instrument, timeframe,
requested date range, provider, columns, and candle content. The API response
returns a `candle_archives` object containing the underlying archive hash and
the derivative archive references.

To replay through the API, submit the prior `candle_archives` object and, for
derivative strategies, the matching `market_data_snapshot_hash`. Replay
validates identity and content fingerprints and does not fall back to provider
candle requests. A missing file, altered content, mismatched request identity,
or missing derivative contract archive stops the run with an error. Algoverse
also offers a “Replay stored candles” action for the most recent result.

The expired-contract endpoint response observed during validation accepts
`1minute`, `30minute`, and `day`; it rejects `5minute` with `UDAPI1020`.
Strategies below 30 minutes therefore fetch 1-minute contract candles and
aggregate locally. 30-minute and hourly strategies use 30-minute source
candles, and daily strategies use daily candles. Price history for a selected
contract starts at its first actual entry-candle date rather than the start of
the entire backtest range. This reduces unnecessary provider data transfer;
the first uncached run still depends on provider response time and coverage.

## Dated transaction costs

Every backtest applies the versioned Upstox public fee profile stored at
`backend/app/backtest/charge_profiles/upstox_2026_11_14.json`. The profile
records `https://upstox.com/brokerage-charges/` and the copy date
`2026-11-14`. Existing saved strategy fee fields are preserved but do not
override this schedule. `transaction_costs.exchange` can identify the exchange
for underlying equity legs when contract metadata does not provide it;
derivative contract keys are used to infer NSE or BSE when possible.

The schedule is effective-dated by trade date and instrument and applies
side-specific STT and stamp duty. Brokerage is calculated per executed order.
GST is applied only to brokerage, exchange transaction charges, and IPFT—not
to STT, stamp duty, SEBI, or demat charges. IPFT and SEBI use the per-crore
rates from the supplied source.

```json
{
  "exchange": "NSE"
}
```

Dates before the earliest rates in the profile use the earliest available
rates and are labeled `APPROXIMATED_WITH_CURRENT_RATES`. Trade dates after the
copy date use the latest known rates with the same approximation label.
Coverage genuinely missing from the source (BSE equity delivery/intraday
transaction charges, which vary by scrip group) remains `UNCONFIGURED`.
Every fill includes charge details and a cost-basis label. The combined label
is present in each trade, the API result, Algoverse UI, and PDF summary.

Trade results expose:

- `gross_profit`
- `slippage_cost`
- `transaction_costs`
- `profit` (net result after slippage and configured charges)
- `underlying_entry_price` and `underlying_exit_price` for the spot used by
  the strategy; option premium fields remain on each leg.
- `legs`, `remaining_legs`, and `partial_exits` for a complete strategy
  position ledger. Each leg includes contract identity, expiry, quantity,
  entry/exit fills, exit reason, charges, and net `pnl`.
  Each trade also retains its `margin_requirement` object.

## Margin model

Algoverse accepts an optional `margin_model` object:

```json
{
  "margin_per_lot": 25000,
  "margin_percent": 20
}
```

Long option/equity premium notional is directly measurable. Short options and
futures require explicit per-leg or model-level margin configuration. If it is
missing, the result is marked `approximate` with the affected legs listed;
the engine does not invent an exchange-confirmed margin.

## Metrics

The engine exposes deterministic financial metrics for net trade profits and
the equity curve:

- Gross profit and gross loss
- Profit factor
- Expectancy
- Sharpe ratio
- Sortino ratio
- Maximum drawdown

Existing Algoverse analytics additionally expose win rate, average win/loss,
streaks, drawdown days, trade type, and monthly summaries.

## Position lifecycle controls

Leg-level stop-loss and take-profit values are now evaluated independently.
When one leg reaches its configured risk boundary, that leg is recorded in
`partial_exits` and removed from the active leg set while unrelated legs
remain open. The final trade retains the remaining legs and the partial-exit
records. The complete `legs` collection is retained for reconciliation, while
`remaining_legs` identifies what was still open at the final strategy exit.
The sum of leg net P&L is required to reconcile to the strategy trade `profit`.

The optional canonical `exit_rules` object also supports strategy-level point
stops and targets, reward-to-risk derived from a point stop, maximum holding
candles, square-off time, and fixed step-based trailing. These point thresholds
use aggregate signed leg premium movement per share. Actual archived contract
OHLC is used to detect a threshold crossing and actual per-leg closes are the
fills. If both stop and target cross within one candle, stop wins. Square-off
uses the first candle at or after its configured time; unavailable historical
contract prices fail explicitly rather than using theoretical values. Fixed
trailing is close-based and cannot move down. The object is optional, so saved
strategies without it retain their prior exit behavior.

An optional `reentry_policy` object supports explicit re-entry enablement,
maximum re-entries per trading day, and candle cooldowns. Legacy strategies
without this object derive the policy from the legacy feature flags; re-entry
counters reset at each trading-day boundary.

## Current Upstox charge and margin integration

The backend read-only Upstox client in
`backend/app/market_data/upstox_charges.py` implements:

- `GET /v2/charges/brokerage` for a current, order-specific charge breakdown.
- `POST /v2/charges/margin` for current basket margin, with a maximum of 20
  instruments and optional lot-size validation before submission.
- `GET /v2/trade/profit-loss/charges` for realized charges reported by Upstox
  for a date range.
- `GET /v3/user/get-funds-and-margin` with the required `Api-Version: 3.0`
  header for the current account funds snapshot.

The API is exposed read-only under `/api/upstox`. Every successful response
includes the provider endpoint, sanitized request parameters, UTC retrieval
timestamp, response status, and a current-versus-historical designation.
Tokens are kept in backend settings and are never returned or logged.

For Analytics Tokens, account/funds requests must originate from the
whitelisted static IP. The StockLab funds route therefore uses the configured
static-IP gateway; a direct local request can correctly return HTTP 401 even
when the token has not expired. Current funds were verified through the
gateway with HTTP 200 on 2026-11-13.

Historical derivative expiry lists, contract lists, and loaded price series
are shared in-process by the historical data loader. This allows a batch audit
to load each unique contract once and run multiple strategies against the same
data, reducing provider rate-limit pressure. The cache is bounded by the
instrument, timeframe, and requested date range; it does not replace missing
contract data with estimates.

Provider brokerage and margin results can be passed to
`calculate_charges(..., provider_charges=...)` and
`calculate_margin_requirement(..., provider_margin=...)`. These provider
values replace configured percentage/per-lot assumptions exactly once; they
cannot be marked as historical. The trade-charge endpoint is a realized
historical account report, not a hypothetical historical fee schedule.

For historical derivative backtests, StockLab now requests one Upstox basket
margin quote for the resolved legs of each trade and stores it at
`trade.margin_requirement.upstox_current_quote`. A successful quote includes
the provider amount and retrieval provenance, and is explicitly labeled
`current_provider_quote` with `historical: false`. Upstox may reject expired
contract keys; in that case, the trade records an `unavailable` status and
provider reason rather than substituting a model estimate. This current quote
is informational only and is not used to approve historical entries or
rewrite historical equity/capital affordability. `capital_required` remains
the configured historical model amount and must not be interpreted as actual
historical broker margin.

## Current limitations

- The original frontend-only Iron Condor result cannot be reconstructed as a
  durable run because no persisted run archive or immutable input snapshot was
  found. A corrected run must use the original settings and newly retrieved
  provider data; its result must not be presented as a correction of the
  unrecoverable run.
- Historical backtests use the dated public fee schedule where supported.
  BSE equity transaction rates remain unconfigured where the source schedule
  does not specify them. Dates after the schedule copy date use the latest
  known rates and are labelled `APPROXIMATED_WITH_CURRENT_RATES`; today's
  brokerage response is never presented as a historical rate.
- Exact historical margin is not available unless supplied by the data/source
  workflow.
- Current Upstox margin is basket-specific and time-sensitive; the funds V3
  response is an account snapshot, not historical margin evidence.
- Quantity-level partial exits/position resizing still require lot-size-aware
  configuration. Current partial exits operate at the complete leg level and
  do not claim partial-lot execution.
- The engine's generic transaction risk basis remains configurable and is not
  an exchange-certified Iron Condor maximum-loss/margin calculation. A
  current Upstox basket-margin response must be supplied to certify current
  margin; it cannot be reused as historical margin.
- A controlled one-month NIFTY 50 audit for 2026-10-13 through 2026-11-13
  retrieved 1,575 completed 5-minute underlying candles and executed 26
  registered templates. Sixteen completed with actual Upstox historical
  contract candles and all reconciliation checks passed. Ten were explicitly
  unavailable because Upstox returned rate-limit error `UDAPI10005`; no
  theoretical substitute was used. Full details are in
  `reports/nifty50_one_month_all_strategy_audit.json`.
- Fully modeled broker fills remain separate follow-up work.
- Theoretical option pricing is not actual contract execution.
