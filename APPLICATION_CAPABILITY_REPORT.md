# StockLab application capability report

**Status snapshot:** 2026-11-17  
**Scope:** Application-wide, source- and documentation-based capability audit.

## How to read this report

- **DONE** means a supported code path exists and has focused test evidence.
- **PARTIAL** means the path exists but has material data, behavior, coverage, or
  workflow limits.
- **NOT IMPLEMENTED** means no supported end-to-end path was found.
- **NOT VERIFIED** means source inspection or recorded tests cannot establish
  runtime behavior for the full advertised scope.

This is not a line-by-line formal verification, security review, production
readiness sign-off, or live-provider test. No broker credentials were inspected
and no external market-data calls or real orders were made for this report.
Code being present does not prove that provider access, deployment
configuration, and every UI workflow work in a live environment.

## Overall assessment

StockLab is a multi-page market-data, strategy, paper-trading, backtesting, and
optimization application. The strongest verified paths are canonical strategy
validation, historical backtests using the existing Algoverse engine, paper
strategy runtime, persisted optimizer jobs, and the explicit approval flow for
agent-proposed optimization.

It is **not** an exchange execution simulator or a broadly certified live
trading system. Market-data availability is provider-dependent; historical
option prices are incomplete for the current local archive; new paper option
entries, marks, engine-driven exits, and realized paper results use actual
Upstox option quotes when fresh quotes are available. Configured slippage and
charges remain estimates; this is not broker-confirmed execution. Full browser E2E and
maximum-scale runtime verification remain incomplete.

## User-facing application areas

The frontend exposes these routes in `frontend/src/App.tsx`:

| Area | Status | What is present and the main limitation |
|---|---|---|
| Dashboard | PARTIAL | Application overview exists; full behavior depends on stored data and configured providers. |
| Market Terminal | PARTIAL | Market charts, indicators, and live-update paths exist. Freshness and chart behavior depend on provider/WebSocket delivery; full browser E2E is not recorded. |
| Option Chain | PARTIAL | Option-chain and expiry endpoints/UI exist; contract availability and refresh behavior depend on Upstox metadata and data access. |
| Fundamentals and News | PARTIAL | Instrument search, equity financial sections, quote, and news requests exist. Fundamentals are limited to supported equity instruments with an ISIN; provider errors can leave individual sections unavailable. |
| Strategy Studio / Strategies | PARTIAL | Strategy creation, validation, deployment, runtime status, orders, trades, signals, archive/restore, and order details exist. Full UI workflow certification is not recorded. |
| Portfolio | PARTIAL | Portfolio state, allocations, equity curve, paper positions, and trades are exposed; availability depends on persisted snapshots and runtime records. |
| Backtest | PARTIAL | The UI focuses on Algoverse. A legacy `/api/backtest/run` endpoint remains, but Pine Chart Lab was removed from the Backtest page. Historical price coverage and fill assumptions constrain results. |
| Indicator Studio | PARTIAL | Indicator registry/calculation and chart-panel paths exist; individual indicators require different history, volume, order-book, or other source data. |
| Algoverse AI and Settings | PARTIAL | Configurable provider, conversations, tools, strategy help, and approval interactions exist. Model-provider quality and complete prompt behavior are not verified. |
| Optimizer Results | PARTIAL | Durable jobs, trial/result views, status, cancellation, and strategy-version handoff exist. Full-range replay is blocked by missing actual derivative prices in the current local archive. |

## Capability matrix

| Capability | Status | Evidence and limits |
|---|---|---|
| Market data and WebSocket updates | PARTIAL | Upstox REST/feed paths, market quotes, candles, instrument catalog, and WebSocket subscriptions exist. A successful code path does not verify token, network, feed freshness, or all instruments at runtime. |
| Option contracts and expiry metadata | PARTIAL | Contract and expiry resolution exists, including common-expiry handling for multi-leg strategies. Availability and historical reproducibility depend on provider metadata; immutable historical instrument-master/holiday evidence is not complete. |
| Indicator registry and calculations | DONE / data-limited | A shared registry and calculation engine support a broad indicator set and configured outputs. Data-quality requirements mean a mathematically implemented indicator may be unavailable or incomplete for a particular instrument/range. |
| Strategy definitions and canonical validation | DONE | Canonical schema, validation, supported operators, templates, save/update/reload, and execution-plan paths exist. The visual builder remains partial: invalid JSON feedback, some recursive editing/reordering, and full browser coverage are incomplete. |
| Historical Algoverse backtest | PARTIAL | Uses the standard Algoverse engine, strategy validation, historical candles, and historical option candles where available. Missing required prices block execution; no theoretical-price fallback should be assumed. Costs, slippage, and margin are estimates/configuration-dependent, not exchange matching or historical broker margin. |
| Candle archive and replay | DONE / coverage-limited | Local Parquet archives, manifests/fingerprints, verification, replay, and optimization preflight exist. Replay uses local data and does not invent missing derivative candles. |
| Paper strategy deployment/runtime | PARTIAL | Independent deployed strategy instances, completed-candle evaluation, persisted signals/orders/trades/positions, and tick-driven marks exist. Runtime scheduling, provider latency, scale, and end-to-end behavior are not certified across all strategies. |
| Paper option entries, marks, and exits | PARTIAL | New Algoverse paper entries wait for fresh Upstox option quotes; current marks and engine-driven exits use fresh per-contract quotes. Missing/stale exit quotes block engine evaluation and keep the open position rather than falling back to theoretical prices. Complete legacy positions can reconstruct engine state only when actual entry quotes and every configured contract match; incomplete, theoretical, or partially exited positions remain blocked. Modeled option replay trades are excluded from realized paper P&L; quote-backed realized P&L uses per-leg prices with configured slippage and recorded charges. Not broker-confirmed execution; runtime/E2E coverage remains incomplete. |
| Order detail and leg P&L | PARTIAL | Entry fills and current leg marks are shown in order details; completed trades expose per-leg exit quote/fill provenance, realized leg P&L, charges, and slippage estimates. Paper quote-derived prices are not broker-confirmed fills. |
| Strategy archive and restore | DONE | Archiving hides, rather than deletes, strategy history; restore returns the strategy to stopped. Open positions and pending broker orders block archive. |
| Duplicate deployment protection | DONE | A matching deployed, non-archived configuration is rejected; changing a strategy/execution/risk setting makes it distinct, while a display-name-only change does not. Archived deployments do not block a new deployment. |
| Live broker orders | PARTIAL / disabled by default | A constrained Pine underlying strategy path can submit Upstox orders for supported NSE cash equities when explicitly enabled and confirmed. Global `ENABLE_LIVE_TRADING` defaults to false; quantity, notional, daily-loss, stale-feed, and confirmation guards exist. Multi-leg Algoverse live orders are explicitly rejected. No live order was tested for this audit. |
| Agent market/strategy tools | PARTIAL | Read-oriented market/context tools, strategy validation, backtest tools, saved-strategy versioning, archive discovery, proposal preparation, and persisted-result reading exist. Tool/provider quality and the full natural-language workflow are not certified. The AI tool surface does not provide live-order placement. |
| Agent-to-optimizer approval flow | DONE / data-limited | The agent can discover local archive/metadata candidates for an immutable strategy version, prepare an archive-preflighted pending proposal, and wait for explicit app approval before job submission. A baseline backtest fallback may request historical data from the configured provider; local discovery itself is filesystem-only. |
| Durable optimization | PARTIAL | Jobs/trials are persisted, bounded, resumable, and expose chronological splits, selection, robustness, candidate statuses, and paper-only candidate handoff. Limits include per-process concurrency and incomplete local price coverage. |
| Optimizer archive reuse | PARTIAL | Step 1 cache/load-once behavior is implemented and tested. A verification pass on the current local archive set found 222 manifests; the next pass had 222 cache hits, zero evictions, and 15,964,768 bytes retained. This cache result does not establish a successful full-range benchmark. |
| Agent/AI job recovery | PARTIAL | Startup reconciles interrupted AI jobs; optimizer jobs have a separate persisted-queue recovery path. AI jobs are not equivalent to resumable optimizer jobs. |
| Operations and scale | PARTIAL | Health and performance endpoints, startup/shutdown lifecycle, bounded worker pools, and runtime limits exist. Default configuration includes at most 20 strategies, four concurrent strategy evaluations, one concurrent optimization job, 256 optimizer variants, 120 seconds, 512 MiB estimated memory, and a 365-day maximum requested range. These are limits, not capacity guarantees. Work queues/concurrency are process-local; distributed scaling is not established. |

## Optimizer evidence and current data limits

- The local underlying archive covers **2026-08-14 through 2026-11-13**, with
  4,650 genuine 5-minute bars across 62 observed sessions. The local derivative
  archive contains 215 contracts and 257,180 rows, but those counts do not mean
  every required contract/date is covered.
- The full-range standard Iron Condor replay is blocked by a missing actual
  contract price (`NSE_FO|45099|18-08-2026` at 2026-08-14 09:25 IST); the local
  contract archive has candles only on 2026-08-18. No fallback price was used.
- The previous completed benchmark used **2026-10-15 through 2026-11-13**:
  four-variant standard replay took 39.555 seconds (0.101 variants/second),
  grouped replay took 34.825 seconds (0.115 variants/second), with exact
  results. This is a 20-session result, not a long-range performance claim.
- The Phase 3b-lite archive-reuse step is implemented, but a valid
  before/after full-range throughput and equivalence benchmark remains blocked
  by missing actual derivative candles. Do not claim a measured large-archive
  speedup or extrapolate from the 20-session result.
- The deterministic no-edge test runs the real split/selection/robustness/
  candidate-status path on 20 seeds and four variants per job. It marked
  **0 of 20** candidates `RECOMMENDED`; all finalists were
  `INSUFFICIENT_EVIDENCE` because validation had four sessions against a
  configured minimum of five.
- The real-data pilot is deferred until a longer archive with the needed actual
  contract prices exists. **Phase 4 has not started.**

## Explicitly not implemented or not supported

- AI live-order placement is not exposed as an agent tool.
- Live broker orders for multi-leg Algoverse strategies are rejected.
- Pine Chart Lab is not part of the current Backtest page.
- The legacy `re_execute` behavior has no confirmed strategy-engine
  implementation.
- Cross-instrument optimizer robustness is not run because jobs do not accept
  alternate-instrument archives.
- Phase 4 of the optimization work has not started.

## Not verified end to end

- Live Upstox provider connectivity, credentials, feed freshness, option
  contracts, and current provider errors.
- Real broker order submission/reconciliation; the narrow code path is
  disabled by default and was not exercised.
- Full browser flows across strategy creation, backtest, deploy, order details,
  restore, and optimizer approval/results.
- Maximum configured strategy/job scale and behavior under sustained tick or
  database pressure.
- Every indicator/data-source/instrument combination and long-range optimizer
  equivalence with complete actual derivative candles.

## Test and verification evidence

Recorded in `DEVELOPMENT_TRACKER.md` and prior focused validation:

- Full backend suite: 376 passed and 38 subtests passed, with one existing
  Pydantic deprecation warning. This recorded suite result predates the latest
  strategy changes; the full suite was not rerun here.
- Latest focused strategy-archive/backend regression run: 9 passed.
- Frontend tests: 26 passed; production TypeScript/Vite build passed.
- Optimizer no-edge control: 0 recommended candidates across 20 deterministic
  seeds.
- No live provider request, real broker order, full-browser app workflow, or
  maximum-scale load test was performed for this report.

## Main remaining work

1. Acquire or build a sufficiently long local archive containing the actual
   option contracts required by the canonical strategy, then run blocking
   standard-engine equivalence and same-workload before/after throughput and
   memory measurements.
2. Verify quote-backed paper exits across restart, stale/missing quote, partial
   exit, and full multi-leg close scenarios; preserve the explicit legacy-position
   block and paper-only execution label.
3. Complete browser E2E for builder → validate → save/reload → backtest →
   paper deploy, plus current-day closed-candle status and error handling.
4. Improve runtime observability for last evaluation/candle time, evaluation
   latency, queue depth, and skipped/coalesced work.
5. Add evidence-linked per-feature statuses to the AI capability response and
   keep it aligned with source, focused tests, and this report.
6. Continue treating costs, slippage, margin, contract metadata, and provider
   availability as explicit provenance/coverage concerns; do not imply that
   configured models are broker-confirmed historical facts.

## Important existing documentation

- `DEVELOPMENT_TRACKER.md` is the latest implementation and optimizer status
  record.
- `ALGOVERSE_CAPABILITY_REPORT.txt` contains detailed strategy/AI behavior but
  its top-level audit is dated 2026-11-14 and predates the newer archive
  handoff, optimizer cache, archive/duplicate controls, and order-detail work.
- `COMPLETE_SYSTEM.md` contains older broad “all complete” claims and setup
  instructions that conflict with current source and tracker status. Do not use
  it as the authoritative completion report.
