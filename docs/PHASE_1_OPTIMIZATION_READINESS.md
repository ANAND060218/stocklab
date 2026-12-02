# Phase 1: Fee accuracy, trading-day validation, and candle archives

Status: **PARTIAL — stopped at Phase 1 as requested.** Candle archiving,
candle/provider-metadata-based entry validation, and source-backed Upstox
dated charges are implemented where the supplied public schedule contains
complete rates. No rates were inferred, and Phase 2 was not started.

## Requirement status

| Requirement | Status | Evidence |
|---|---|---|
| Effective-dated fees per instrument, side, and exchange | **PARTIAL** | `backend/app/backtest/charge_profiles/upstox_2026_11_14.json` records the Upstox schedule, source URL, and copied date. `backend/app/backtest/financial.py` applies brokerage, STT, stamp duty, exchange transaction charges, IPFT, SEBI, demat fees, and GST to actual fills. BSE equity transaction charges are not specified by the source (they vary by scrip group); those fills are explicitly `UNCONFIGURED`. Rates after 14 Nov 2026 use the latest known rates and are labeled as approximations. |
| `EXACT_DATED_RATES`, `APPROXIMATED_WITH_CURRENT_RATES`, or `UNCONFIGURED` cost basis | **DONE** | Each leg fill carries fee details and basis; trade results, backtest API results, and Algoverse UI expose the combined cost basis. Dates before the earliest schedule period use the earliest available rates, and dates after the copy date use the latest known rates; both are labeled `APPROXIMATED_WITH_CURRENT_RATES`. Genuinely missing exchange/rate coverage remains `UNCONFIGURED`. |
| Trading dates evidenced by index candles; expiries from provider metadata; missing/conflicting data blocks entry | **DONE** | Entry dates are taken from the underlying candle index, and derivative expiry/contract checks use Upstox metadata. Missing or conflicting metadata fails explicitly; no holiday calendar or invented metadata is used. Regression coverage is in `backend/tests/test_algoverse_position_lifecycle.py` and derivative resolver tests. |
| Local columnar candle archive and offline replay with identity/fingerprint checks | **DONE** | `backend/app/market_data/candle_archives.py` stores Parquet plus manifests and verifies SHA-256 identity/content. `/api/backtest/run-algoverse` supports provider-free replay and fails when archives or matching fingerprints are missing. Coverage is in `backend/tests/test_candle_archives.py`. |
| Required charge, archive, and expiry/trading-day tests | **DONE** | Tests include hand-calculated options/futures buy/sell fixtures on NSE/BSE, the March 2026 transaction-charge boundary, the April 2026 STT boundary, pre-earliest approximation, unsupported BSE equity transaction charges, and no future-rate extrapolation. Archive fingerprint and candle-index trading-date tests also pass. |
| Phase 1 report and tracker updated; no Phase 2 work | **DONE** | This report and `DEVELOPMENT_TRACKER.md` record evidence, remaining fee coverage gaps, and that Phase 2 was not started. |

## Backtest interval and latency note

The expired-contract endpoint rejected `5minute` with `UDAPI1020` and reported
`1minute`, `30minute`, and `day` as supported intervals. Sub-30-minute
strategies therefore request 1-minute candles and aggregate locally. The
derivative history request now starts at the contract's first actual entry
candle rather than the beginning of the full backtest range. The first
uncached year-long run can still take time because it must retrieve many
contract series; archived replay avoids those provider candle requests on
subsequent runs. No one-year runtime benchmark is claimed.

## Verification

- Backend: 278 passed, 38 subtests passed; one existing Pydantic deprecation
  warning.
- Frontend: 19 passed across 6 test files.
- Production build: passed (`tsc` and Vite).

## Remaining blocker

The source does not specify BSE equity delivery/intraday transaction rates
because they vary by scrip group; those cases remain `UNCONFIGURED` until
verified configuration is provided. Trade dates after the 14 Nov 2026 copy
date use the latest known rates and carry the
`APPROXIMATED_WITH_CURRENT_RATES` label. Do not treat approximated results as
exactly dated fees.
