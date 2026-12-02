# StockLab development tracker

## Agent optimizer archive handoff

Status: **IMPLEMENTED AND VERIFIED**

- Historical AI backtest jobs persist their actual candle archive references
  and market-metadata snapshot hash while keeping tool output bounded.
- The agent can discover matching local archives for an exact immutable
  strategy version, or run a historical baseline for that same version when
  no local source is found. The baseline uses the existing backtest engine and
  never places orders.
- Proposal preparation resolves source IDs server-side, checks baseline
  version ID and fingerprint, and runs existing archive verification and
  per-variant price-coverage preflight. It creates a pending approval only;
  submission still requires the explicit application approval action.
- Updated the agent instructions to follow discovery → optional baseline →
  preflighted proposal, and not to invent archive hashes or treat manifest
  matches as proven price coverage.
- Focused AI agent/API/job tests: **31 passed**. Full backend suite:
  **376 passed, 38 subtests passed**, with one existing Pydantic deprecation
  warning.

## Backtest failure: raw derivative archive export

Status: **FIXED**. A backtest with provider-fetched derivative candles failed
after engine execution while exporting those candles to the archive. The
five-part shared-cache key was accidentally stored in the per-provider raw
frame map, whose records use four-part keys. `candle_archive_records()` then
raised `ValueError: too many values to unpack (expected 4)`. The local cache
keys now have distinct names and the export regression test passes.

## Optimizer usability and agent-output follow-up

Status: **DONE**

- Added a visible **Optimize a strategy** entry point on the optimizer page. It
  opens Algoverse AI with a guided request, leaves submission to the user, and
  returns to the exact job after explicit approval.
- Saved-strategy tool results now provide compact, paginated eligibility
  summaries instead of full strategy JSON. The verified dimension catalog is
  filterable and paginated; proposal results include only selected dimensions,
  and archive coverage is summarized with exact counts plus bounded contract
  and gap previews. The complete rejected-variant list remains persisted with
  the approval.
- Validation: frontend standalone build/tests/app-shell probe passed
  (24 tests); focused backend AI-tool tests passed (14 tests before the final
  focused rerun; the three affected tool tests passed afterward). Local browser
  verification confirmed the optimizer entry point and prefilled AI request.

## Prompt Phase 3b-lite: archive reuse and no-edge validation

Status: **PARTIAL — Step 1 complete; Step 2 and large-archive equivalence are
blocked by missing actual option candles; no Phase 4 work started**

- **Step 1 — load once per job: DONE.** Each optimization job shares one
  bounded archive-frame cache between preflight, coverage, and replay. The
  end-to-end job test asserts one load and fingerprint verification per
  supplied underlying/derivative archive, with later accesses counted as
  cache hits. On the current local `data/candle_archives` directory, a
  verification pass loaded all 222 manifests; the next pass produced 222
  hits, zero evictions, and retained 15,964,768 bytes.
- **Step 2 — per-variant profile: PARTIAL/BLOCKED.** The current local
  underlying archive contains 4,650 genuine 5-minute bars across 62 sessions
  (2026-08-14 through 2026-11-13); 215 derivative contracts contain 257,180
  rows over the requested archive range. The full-range standard Iron Condor
  profile stops at the actual missing price
  `NSE_FO|45099|18-08-2026` at 2026-08-14 09:25 IST. Its local archive has
  candles only on 2026-08-18, so no price was substituted. The profiling
  harness now selects chunked underlying archives, accepts an explicit
  metadata-snapshot directory, and aggregates only complete minute buckets
  when the source really is 1-minute data.
- **Step 3 — equivalence and benchmark: PARTIAL.** The 62-session standard
  run cannot finish with incomplete contract prices, so there is no valid
  large-archive equivalence or before/after throughput measurement. Do not
  compare this run with the historical Phase 3 20-session benchmark. The
  existing fixture equivalence tests remain the release gate; no provider
  fetch or theoretical-price fallback was used.
- **Step 4 — no-edge sanity test: DONE.** An end-to-end durable-job test runs
  the real split, grid-selection, validation robustness, and candidate-status
  path across 20 deterministic seeds. It holds flat underlying and option
  prices, fees, and contract data fixed while randomizing the entry start.
  Each job tries 4 variants. All finalists are
  `INSUFFICIENT_EVIDENCE` because validation has 4 sessions against the
  configured minimum of 5; **0 of 20** jobs marked a candidate
  `RECOMMENDED`. Test data is touched only after train/validation selection.
- **Step 5 — report: DONE.** Details and exact local coverage are in
  `docs/PHASE_3_OPTIMIZATION_REPORT.md`. The real-data pilot remains deferred
  until the archive has sufficient actual contract candles. Phase 4 has not
  started.

## Prompt Phase 3: Search, validation, and the AI optimizer

Status: **IMPLEMENTED — Steps 0–9 complete; provider-based AI evaluation deferred**

- **Step 0 — audit: DONE.** Phase 1 and Phase 2 are documented as partial.
  The existing AI optimizer is synchronous and capped at five trials;
  persisted AI job rows are not resumable after restart; workload queues are
  in-memory; strategy definitions have no immutable version lineage. The
  agent has no deploy or live-order tool. The audit-focused suite passed 33
  tests. No model was probed or used, per the user's instruction.
- **Step 1 — archive coverage: DONE.** Added the opt-in `--strike-window`
  archive-builder option and verified archive coverage reports. Added
  `/api/optimization/coverage/preflight`, which runs variants through the
  standard engine and explicitly reports runnable and rejected variants.
  Derivative gaps use the actual source candle interval. Focused tests:
  14 passed. No provider fetch or fabricated data.
- **Step 2 — grouped replay: DONE on the largest local archive.** The
  2026-10-15–2026-11-13 workload contains 1,500 NIFTY 5-minute bars over 20
  observed sessions and 82 derivative archives. A single standard run took
  19.042 s; archive discovery/verification/loading took 12.942 s and
  indicators 4.225 s. Instrumentation found one indicator calculation but
  5,318 repeated contract-time lookups among 7,091 calls. Added a bounded
  32-MiB-default cache, included it in memory estimates/caps, and retained exact
  standard-engine results. Same-run four-variant benchmark: 39.555 s standard
  versus 34.825 s grouped (0.101 versus 0.115 variants/s; 1.136×), exact
  results. Cache-disabled/enabled A/B: 19.925 s versus 16.949 s, 1.176×.
  Memory/equivalence evidence and the complete profile table are in
  `docs/PHASE_3_OPTIMIZATION_REPORT.md`.
- **Archive limitation:** no 6–12-month local archive exists. No provider
  request was made; do not extrapolate the 20-session measurements.
- **Step 3 — persistent jobs and trials: DONE.** Added durable job/trial
  records; background bounded execution; startup recovery; skip-completed
  resumption; transactional per-trial storage; job status, trial list/detail,
  and cancellation APIs. Limits cover trials, runtime (including preflight),
  memory, per-process concurrency, and data range. Progress is counted from
  persisted trial records. Focused API, replay, and worker tests: 30 passed
  (one pre-existing Pydantic warning). No AI model or external provider was
  used. Step 4 now stores per-segment metrics and evidence.
- **Step 4 — chronological splits/evidence: DONE.** Jobs support configurable
  train/validation/test ratios or rolling walk-forward windows. Splits use
  observed trading-session dates only and store realized boundaries. Trials
  persist segment metrics and evidence flags (defaults: 5 sessions, 10 trades);
  empty segments are marked `NOT_RUN`. Completed progress excludes partial
  segment rows, and restart skips already-persisted segments. Combined
  optimizer API, replay, and split tests: 33 passed (one existing Pydantic
  warning).
- **Step 5 — search and leakage guard: DONE.** Grid, seeded random,
  one-at-a-time sensitivity, and condition-ablation search are available.
  Finalists are selected from train/validation only using the arithmetic mean
  of direction-adjusted objective percentile ranks; incomplete objective
  metrics cannot produce a score and single-objective selection is rejected.
  The frozen selection and test-touch state are persisted, and only selected
  finalists are evaluated on held-out test segments. Focused search,
  selection, and job-resume tests: 11 passed (one existing Pydantic warning).
- **Step 6 — finalist robustness: DONE for supplied archives.** Adjacent
  declared parameter values and 1.5×/2× slippage are replayed through the
  standard engine on validation data only; the fixed fee profile is retained.
  Stored reports include minimum trade counts, top-three positive-profit
  concentration, weekday/time/expiry breakdowns, and an explicitly heuristic
  multiple-testing Sharpe adjustment. Archived alternate timeframes are
  checked when supplied; cross-instrument checks are `NOT_RUN` because jobs do
  not accept alternate-instrument archives. Robustness and optimizer backend
  tests: 47 passed (one existing Pydantic warning). Full formulas and limits
  are in `docs/PHASE_3_OPTIMIZATION_REPORT.md`.
- **Step 7 — Pareto assessment and immutable versions: DONE.** Candidate
  assessment uses train/validation metrics only across net return, drawdown,
  Sharpe, Sortino, profit factor, expectancy, and neighbor stability. Evidence
  gaps, sharp peaks, negative stressed return, non-positive in-sample return,
  and domination are explicit non-recommendation states. Added a versioned,
  append-only strategy-version store and idempotent save/list APIs; saving
  requires `RECOMMENDED` and canonical validation and never deploys. Focused
  selection/version tests passed; the full optimizer-focused suite passed
  50 tests (one existing Pydantic warning).
- **Step 8 — approved agent tools/planner: DONE.** Added tools to inspect
  optimizer capabilities and strategy versions, prepare archive-preflighted
  proposals, and read persisted job status/results. Proposal preparation does
  not submit a job; a separate explicit approval action does. Removed the
  legacy synchronous optimizer tool from the agent surface and added evidence
  labeling instructions. The agent has no live-order tool. API and agent
  approval regression suites passed. No provider was configured or called, so
  the 20-description natural-language quality run remains unverified.
- **Step 9 — results UI and paper handoff: DONE.** Added optimizer job/results
  navigation, persisted progress and trial details, candidate evidence/status,
  segment metrics, robustness/coverage data, and recommended-candidate
  save/version and separate paper-deploy actions through the existing
  paper-only route. Frontend regression tests cover the integration.
- **Final validation: DONE.** Backend suite: 370 passed and 38 subtests passed
  (one pre-existing Pydantic deprecation warning); frontend: 22 passed across
  7 files; production build (`tsc` + Vite) passed. Standalone runtime plan:
  build, tests, and optimizer-route HTTP probe all passed (3/3).
- **Known limits:** the current local archive spans 62 NIFTY sessions
  (2026-08-14 through 2026-11-13), but the canonical strategy is missing
  required actual option prices, so no full-range equivalence or throughput
  claim is made. The historical Phase 3 benchmark used 20 sessions.
  Cross-instrument robustness is `NOT_RUN`; AI prompt quality awaits a
  user-configured provider. No research ingestion, distributed infrastructure,
  or live trading was started. Details and formulas are in
  `docs/PHASE_3_OPTIMIZATION_REPORT.md`.

## Prompt Phase 2: Variant space and fast replay

Status: **PARTIAL — Phase 3 is now in progress**

- **Step 0 — fee schedule: DONE.** Post-copy-date trades use the latest
  configured rates and are labelled `APPROXIMATED_WITH_CURRENT_RATES`;
  genuinely unspecified rates remain `UNCONFIGURED`. The fee profile stays
  fixed per batch.
- **Step 1 — profile and benchmark: PARTIAL.** The corrected single standard
  run took 3.528 s end to end (2.964 s in-engine). Exclusive profile stages:
  archive/setup 2.190 s, indicators 0.996 s, simulation 0.149 s, price lookup
  0.117 s, contract resolution 0.045 s, signals 0.021 s, charges 0.0050 s,
  metrics 0.0006 s, serialization 0.0041 s. On the same 225-bar,
  11-derivative-archive workload, four standard variants took 8.204 s
  (0.488 variants/s); grouped replay took 2.452 s (1.631 variants/s), or
  3.35x. Full result objects matched. This is only a three-session benchmark.
- **Larger available archive check:** The 20-session/1,500-bar/72-derivative
  run profiled at 11.437 s end to end. Four variants took 18.794 s standard
  versus 15.843 s grouped (0.213 versus 0.252 variants/s; 1.19x), with exact
  result equality. The profile, date range, and memory evidence are in the
  Phase 2 report. This does not substitute for the requested 6–12 months.
- **Step 2 — resumable archive: PARTIAL.** The resumable chunked builder,
  backoff, verified reuse, and per-contract coverage reporting are implemented
  and tested. Existing local NIFTY data has 1,500 five-minute bars over 20
  sessions (2026-10-15–2026-11-13); 72 derivative contracts have partial
  windows. No provider fetch was made, so 6–12-month coverage and results are
  not claimed. Rerunning the documented command resumes verified chunks.
- **Step 2 — contract selectors: PARTIAL.** Schema v2 adds fixed-distance,
  percent-of-spot, nearest actual-premium, and actual-premium-range selectors.
  Premium selectors fail without actual archived prices; no theoretical
  fallback is used. Delta remains unavailable without real historical Greeks.
- **Step 3 — variant space: PARTIAL.** Versioned concrete variants,
  canonical validation, exact counts, caps, fingerprints, and the complete
  support catalog are available. Point stops/targets, reward-to-risk,
  max-holding time, square-off, and fixed-step trailing are supported with
  focused proof/equivalence tests. Unsupported dimensions remain rejected.
- **Step 4 — grouped replay: PARTIAL.** Indicators and condition masks are
  prepared once per signal configuration, and execution variants are
  re-simulated by the standard engine; trade-affecting limits are never masked.
  Archived data and contract-price lookups are shared under configured memory
  limits. Runs remain sequential and the engine is still invoked per variant.
- **Step 5 — equivalence: PARTIAL pending 6–12-month archive.** Focused fixture
  comparisons cover the supported dimensions and priority exit edge cases.
  Small and 20-session four-variant archive runs produced identical full
  results. No 6–12-month equivalence result exists because no long archive was
  fetched.
- **Step 6 — combinatorial controls: DONE.** Exact counts, seeded samples,
  one-at-a-time mode, and variant/runtime/memory caps are exposed and tested.
- **Step 7 — compact storage: DONE.** Batch and variant settings, metrics,
  compressed trades/reference, cost basis, provenance, and archive fingerprints
  are persisted.
- **Step 8 — API: DONE.** Validation, estimate, bounded batch run, listing,
  and result retrieval are exposed under `/api/optimization`.

Validation details, archive coverage, and the measured profile/benchmark are
recorded in `docs/PHASE_2_OPTIMIZATION_REPORT.md`. Known limits include no
6–12-month archive, data-conditional premium selection, no large-archive
equivalence beyond 20 observed sessions, and a sequential grouped runner that
still invokes the canonical engine once per variant.

Closeout validation: backend **331 passed, 38 subtests passed** (one existing
Pydantic deprecation warning); frontend **19 passed across 6 files**; production
build (`tsc` + Vite) **passed**.

## Prompt Phase 1: Optimization-readiness gaps

Status: **PARTIAL — Phase 1 closeout; details retained**

Requirement status:

- **Fees — PARTIAL:** Added the user's pasted Upstox public schedule to
  `backend/app/backtest/charge_profiles/upstox_2026_11_14.json` with source URL,
  copied date, effective periods, per-instrument rates, and NSE/BSE coverage.
  The engine applies the dated schedule to entry and exit fills; GST uses only
  brokerage, exchange transaction charges, and IPFT. Results expose
  `EXACT_DATED_RATES`, `APPROXIMATED_WITH_CURRENT_RATES`, or `UNCONFIGURED` in
  the API/UI.   The source does not specify BSE equity transaction charges, which remain
  `UNCONFIGURED`. Prompt Phase 2 Step 0 corrected post-copy-date behavior to
  use the latest known rates as `APPROXIMATED_WITH_CURRENT_RATES`.
- **Trading-day and expiry validation — DONE:** entry dates are limited to
  dates with underlying index candles; expiries and contracts are resolved
  from provider metadata. Missing/conflicting evidence blocks entry. No
  holiday calendar or invented metadata is used.
- **Candle archive and replay — DONE:** underlying and derivative candles are
  archived as Parquet with manifests and verified fingerprints. Replay
  validates archive identity and fails rather than falling back to the
  provider.
- **Required test matrix — DONE:** Added hand-calculated options/futures
  fixtures for buy/sell on NSE/BSE, March 2026 exchange-fee and April 2026 STT
  boundaries, earliest-period approximation, missing BSE equity transaction
  charges, post-copy-date behavior, and charge-basis combination. Candle
  archive/fingerprint and candle-index trading-date tests remain covered.

Backtest interval note: the expired-contract endpoint rejected `5minute`
(`UDAPI1020`) and listed `1minute`, `30minute`, and `day` as accepted values.
Sub-30-minute strategies therefore fetch 1-minute candles and aggregate
locally. Derivative requests start at each contract's first actual entry
candle. The first uncached year-long run can still be provider-heavy; archive
replay avoids those candle requests on subsequent runs. No one-year runtime
benchmark is claimed.

- Backend: 278 passed, 38 subtests passed; one existing Pydantic deprecation
  warning.
- Frontend: 19 passed across 6 test files.
- Production build (`tsc` + Vite): passed.

See `docs/PHASE_1_OPTIMIZATION_READINESS.md` for requirement evidence and
remaining schedule coverage. Phase 3 progress is tracked above.

## Prompt 1: Financial accuracy and existing Algoverse engine

Status: In progress

Completed in this phase:

- Audited the Upstox derivative integration and project Upstox documentation.
- Confirmed actual historical derivative prices fail explicitly when unavailable.
- Preserved the no-fabricated-historical-fill rule.
- Added configurable transaction-cost calculation.
- Added side-aware brokerage, exchange, GST, STT, SEBI, stamp-duty, and other
  charge fields.
- Added explicit margin requirement calculation and unconfigured-margin status.
- Added net/gross/slippage/charge fields to Algoverse trade results.
- Added expectancy, profit-factor, Sharpe, Sortino, and drawdown metrics.
- Added independent leg-level stop-loss/take-profit exits with partial-exit
  records.
- Added explicit re-entry enablement, cooldown, and maximum re-entry controls.
- Added deterministic financial calculation tests.
- Added strategy-schema fields for transaction costs, margin model, and re-entry
  policy configuration.
- Fixed worker cleanup across closed asyncio event loops.
- Added authenticated read-only Upstox charge integration for current brokerage,
  basket margin, realized trade charges, and V3 funds/margin.
- Added sanitized provider provenance and explicit current-versus-historical
  labels.
- Added 20-instrument and optional lot-size validation for margin baskets.
- Integrated provider totals into the financial model without applying local
  configured charges a second time.
- Removed weekend/provider-padding timestamps before historical resampling and
  derivative contract pricing, preventing closed-session dates from being sent
  to Upstox contract candle lookup.
- Corrected multi-leg result retention so independently exited legs remain in
  the final ledger while `remaining_legs` identifies the live remainder.
- Fixed realized partial-leg P&L persistence across later candles; previously,
  a final strategy exit could omit earlier partial-leg P&L.
- Added cent-level ledger reconciliation so displayed leg P&L totals equal the
  authoritative strategy result without hiding larger mismatches.
- Routed funds/margin snapshots through the static-IP gateway for Analytics
  Tokens. Direct local requests may return 401 by design.
- Deployed the updated gateway to EC2 and verified health, funds, and the
  date-bounded historical-candle route.
- Added shared in-process caching for expiry lists, contract metadata, and
  historical contract price series so batch strategy audits reuse data.
- Added per-leg net P&L, charges, fills, exit reason, contract provenance, and
  reconciliation coverage.
- Expanded the PDF report ledger with underlying-price labels, engine/schema
  provenance, daily P&L, margin status, and complete leg details.

Validation:

- Focused financial and Algoverse tests: 14 passed, 28 subtests passed.
- Complete backend suite: 209 passed, 38 subtests passed, 1 existing Pydantic
  deprecation warning.
- Latest complete backend suite: 210 passed, 38 subtests passed.
- Frontend tests: 15 passed.
- Frontend production build: passed.
- One-month NIFTY 50 audit: 1,575 completed 5-minute candles; 26 templates
  attempted, 16 completed and 10 explicitly rate-limited by Upstox. All
  reconciliation checks passed for completed runs.

Known remaining work in Prompt 1:

- Lot-size-aware quantity partial exits and position resizing.
- Bid/ask spread, market/limit fill rules, and partial-fill simulation.
- Backtest-versus-paper behavioral comparison certification.
- Immutable Algoverse run persistence and a complete cached all-strategy audit.
- Full browser E2E proof of the complete Builder-to-Backtest workflow.
- Automatic current Upstox brokerage/margin schedule retrieval.
- Browser E2E proof of the complete Builder-to-Backtest workflow.
- Deterministic fixtures for every financial segment and metric.
- Reconstructing the reported Iron Condor run remains unavailable because no
  immutable persisted run record was found and the configured Upstox token
  previously returned HTTP 401.
- Iron Condor parity audit (2026-11-13): a persisted audit position exposed a
  canonicalization regression. Pydantic emitted optional leg SL/TP fields as
  `null`; the engine treated those values as disabled instead of applying the
  legacy 25%/50% defaults. This caused canonical runs to hold all legs until
  the case close. The engine now distinguishes `null` (legacy default) from an
  explicit zero (disabled), with a lifecycle regression test. The supplied old
  +₹60,755.87 report still cannot be fully reconciled because its immutable
  report and candle snapshot are unavailable; the audit remains FAIL for full
  parity certification.
- The gateway historical-candle and V3 funds code was corrected locally, but
  the remote static-IP gateway must be redeployed before its new
  `/historical-candles` route is available. The audit used the direct
  historical endpoint successfully for the underlying and actual contract
  candles until Upstox rate limiting stopped remaining templates.

Upstox integration validation:

- Mocked brokerage, multi-leg margin, lot-size, 20-instrument, auth,
  rate-limit, timeout, trade-charge, funds, provenance, and no-double-counting
  tests were added.
- A live read-only call was not performed unless a valid backend token is
  explicitly configured; token presence/value is never reported.
- Upstox does not provide a hypothetical effective-dated historical fee or
  margin schedule through these endpoints, so historical backtests remain
  assumption-based and explicitly labeled.

Do not mark Prompt 1 complete until the remaining items are either implemented
and tested or explicitly certified as unsupported with evidence.

Prompt 1 completion remark (2026-11-13):

The items above remain intentionally incomplete. They are not certified as
implemented because the current engine does not yet support lot-aware
same-leg resizing, historical bid/ask data or deterministic order-fill
simulation, a controlled candle-for-candle paper comparison, immutable
Algoverse run snapshots, or browser-level Builder-to-Backtest evidence.
Current reports must not present these capabilities as complete.

## Prompt 2: Canonical strategy schema and execution contract

Status: Complete

Completed:

- Added the typed, versioned canonical strategy contract in
  `backend/app/strategies/canonical_schema.py`.
- Preserved legacy configurations by applying only documented schema-version
  defaults; unknown fields are reported rather than silently discarded.
- Unified AI validation and Algoverse backtest entry validation through the
  canonical validator.
- Added structured validation issues with field paths, error codes, severity,
  correction guidance, and execution-blocking status.
- Added deterministic execution-plan generation with strategy fingerprint,
  instruments, timeframes, indicators, data requirements, cases, risk checks,
  and pricing requirements.
- Added machine-readable capability status for indicators, operators,
  timeframes, historical data, margin approximation, and unsupported live
  order placement.
- Added schema, validation, execution-plan, and capability API endpoints.
- Documented the contract in
  `docs/CANONICAL_STRATEGY_CONTRACT.md`.
- Added compatibility, structured-error, deterministic-plan, and capability
  tests.

Validation:

- Complete backend suite: 214 passed, 38 subtests passed.
- Focused canonical and integration tests: 19 passed, 28 subtests passed.
- Existing strategy templates remain valid and existing backtest rejection
  behavior remains covered.

## Prompt 3: Universal visual strategy builder

Status: In progress

Completed:

- Reused the existing `AlgoverseStudio` editor and canonical strategy payload
  rather than introducing a second strategy definition.
- Added canonical backend validation, save/update/reload controls, strategy
  explanation generation, case priorities, segment selection, position-sizing
  mode, and execution fill assumptions.
- Added visual nested entry groups with AND/OR selection, child-rule editing,
  child insertion, and group removal.
- Added frontend helper tests for explanations, nested groups, and canonical
  payload versioning.

Validation:

- Frontend tests: 18 passed.
- Frontend TypeScript production build: passed.
- Backend compatibility tests: 14 passed, 28 subtests passed.

Still incomplete:

- Nested exit-group editing and full recursive reorder controls are not yet
  implemented.
- Indicator parameter/output configuration is not fully exposed in the visual
  rule editor.
- Browser-level Builder -> Validate -> Save -> Reload -> Edit -> Backtest
  evidence has not been run because Playwright/browser tooling is not configured.
- Saved-strategy listing and a dedicated visible description field remain to be
  added.
