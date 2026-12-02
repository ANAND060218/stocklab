# Phase 3: Search, validation, and AI optimizer

## Status

Implementation steps 0–9 are complete, subject to the limitations recorded
below. Phase 3 does not include research ingestion, distributed infrastructure,
or live trading. No local Ollama check or external model call was made, per the
user's instruction; model-based natural-language evaluation remains deferred
until the user configures a provider.

## Prompt Phase 3b-lite — archive reuse and no-edge validation

Status: **PARTIAL — load-once and no-edge control complete; full-range profiling
and large-archive equivalence blocked by missing actual option candles. Phase 4
was not started.**

### Step 1 — load once per job

Optimization jobs pass one bounded `CandleArchiveFrameCache` through preflight,
coverage inventory, and each timeframe's replay provider. The end-to-end job
test asserts that the supplied underlying and derivative archives are each
loaded and fingerprint-verified once; later accesses are cache hits.

On the current local `data/candle_archives` directory, a measured verification
pass loaded and verified all **222** manifests (285,086 rows). Re-reading every
hash produced **222 cache hits**, **0 additional loads/verifications**, and
**0 evictions**. The retained DataFrames occupied **15,964,768 bytes** under a
64 MiB cache cap. This proves local cache reuse and bounded retention; it is
not a throughput benchmark.

### Current local archive and profile attempt

- The usable underlying archive is NIFTY 50, 5-minute candles, manifest range
  2026-08-14–2026-11-14, with **4,650 bars over 62 observed sessions**
  (last session 2026-11-13).
- There are **215 derivative contract archives** with **257,180 rows** and
  manifest coverage spanning 2026-08-14–2026-11-14. The local metadata
  snapshot used for the attempt was hash
  `21e774cfee689cc44c00557fcb53908c0b80c9664b1e4ff11ad1c65e7619362a`; it is
  stored at the data-directory root, so the profile harness now accepts an
  explicit `--snapshot-directory`.
- The root also contains four overlapping index-key archives whose manifests
  say `5m` but whose observations are 1-minute spaced. The profiling harness
  prefers the exact NIFTY 50 archive when available; otherwise it aggregates
  only complete 1-minute buckets and reports that transformation. It never
  fills missing bars.
- A standard-engine full-range profile was attempted with network access
  disabled. It stopped at `NSE_FO|45099|18-08-2026` for 2026-08-14 09:25 IST.
  The matching local contract archive contains data only on 2026-08-18, not
  for the requested 2026-08-14 price. The engine correctly failed rather than
  estimating a price.

### Steps 2–3 — per-variant profile, equivalence, and benchmark

The full-range failure means there is no completed one-variant stage profile,
large-archive equivalence result, or before/after variants-per-second
measurement for the current 62-session data. No recomputation beyond the
verified archive-cache work was removed based on a successful profile. The
historical Phase 3 throughput figures in this report used a different
20-session workload and are not comparable to the current archive. Fixture
equivalence tests still pass in the backend suite, but do not substitute for
the blocked large-archive run. No provider fetch was made.

### Step 4 — no-edge sanity test

Added a durable-job end-to-end test that runs split generation, grid trials,
train/validation selection, held-out test evaluation, validation-only
robustness probes, and candidate assessment across **20 deterministic seeds**.
The same fixed, flat underlying and option candles, contract metadata, fee
profile, and slippage are reused; the entry-window start is randomized by
seed. Each job tries 4 variants. All selected candidates were labelled
`INSUFFICIENT_EVIDENCE` because validation had 4 sessions versus the configured
5-session minimum. **0/20** jobs marked a candidate `RECOMMENDED`. The test
also verifies zero gross profit, negative net validation profit, actual
historical price provenance, exact per-job archive-cache counters, and that
the selection source is train/validation only; test data is touched afterward.
This is a deterministic thin-data control, not a real-market false-discovery
rate estimate.

### Phase 3b-lite validation

- Backend: **370 passed, 38 subtests passed**, with one existing Pydantic
  deprecation warning.
- Frontend: **22 passed across 7 files**.
- Production build (`tsc` + Vite): passed.
- Profile source-aggregation tests and the 20-seed end-to-end no-edge test
  passed. The full-range profile attempt is blocked by the exact missing
  historical price above.

**Checkpoint:** Step 1 done; Steps 2–3 partial/blocked; Step 4 done; Step 5
reported here and in `DEVELOPMENT_TRACKER.md`. Defer the real-data pilot until
the user archives the actual contract candles required by the strategy. Do not
start Phase 4.

## Step 0 — audit

The Phase 1 and Phase 2 reports mark those phases **PARTIAL**, not complete.
The existing archive-backed optimization API is available, but the AI
optimizer is a separate synchronous loop capped at five trials. AI research
job records persist, while execution tasks are in-process and running jobs
are marked interrupted at restart rather than resumed. `WorkloadManager` has
bounded in-memory queues, not durable scheduling. Strategy definitions can
be edited in place and do not have immutable version lineage. The agent has
no paper-deploy or live-order tool; a separate live-order path is gated by
`ENABLE_LIVE_TRADING`, currently false.

The focused audit suite passed **33 tests** (one existing Pydantic deprecation
warning). No LLM was contacted, and no credential was printed or disclosed.

## Step 1 — archive coverage

Completed:

- The resumable archive-builder command accepts `--strike-window N` (1–20).
  For each session and configured expiry selection it uses the first observed
  underlying candle's actual open as spot, then requests both option types for
  the nearest N listed strike levels. It does not interpolate missing data.
- Archive-builder reports include machine-readable observed sessions,
  per-contract ranges, gaps, and failures.
- `POST /api/optimization/coverage/preflight` runs each concrete variant
  through the standard engine against only supplied verified archives and
  lists runnable and rejected variants with reasons. It does not persist
  results or contact the provider.
- Derivative gap reporting uses the source candle interval (one minute for
  strategy timeframes below 30 minutes), not the strategy's aggregated bar
  interval.

The focused archive-builder and coverage-API suite passed **14 tests**.
No archive fetch was made. The endpoint checks exact runnable behavior rather
than estimating availability from contract metadata.

## Step 2 — grouped replay profile and optimization

### Fixed workload

- NIFTY 50, 5-minute strategy timeframe, 2026-10-15 through 2026-11-13.
- 1,500 underlying bars across 20 observed sessions.
- 82 overlapping derivative candle archives and the verified local metadata
  snapshot; archive-only, network disabled.
- Four variants: stop percentage 25/30 and one leg's lot count 1/2.
- Full standard and grouped result objects were equal.

This is the largest local archive found; it is not the requested 6–12-month
range. No performance claim is extrapolated beyond it.

### Standard-engine component profile

One run took **19.042 s end to end**, produced 20 trades, and returned
₹31,787.42 net profit. The profile separates stages as follows:

| Component | Seconds | Share of total |
|---|---:|---:|
| Archive discovery, verification, loading, and setup | 12.942 | 67.96% |
| Indicator calculation | 4.225 | 22.19% |
| Price lookup, excluding archive loads | 0.739 | 3.88% |
| Trade simulation | 0.636 | 3.34% |
| Contract resolution, excluding price lookup | 0.292 | 1.53% |
| Signal evaluation | 0.115 | 0.61% |
| Charges | 0.067 | 0.35% |
| Serialization | 0.021 | 0.11% |
| Metrics | 0.003 | 0.01% |

Archive loading includes manifest discovery and content verification; it is
not only Parquet I/O. The profile found that indicator preparation and
verified archive loading dominate the single-run time.

### Repeated-work evidence and change

On the four-variant grouped workload, instrumentation observed one indicator
calculation, four standard-engine simulations, 72 raw contract archive loads,
and 78 verified archive-file loads. Price lookup was invoked 7,091 times but
only 1,773 distinct `(contract, timestamp)` keys were requested; **5,318
lookups (75.0%) repeated** across variants. DataFrame copies took about 0.11 s
in the instrumented run, so they were not targeted.

Archived providers now use a bounded exact-price lookup cache keyed by
contract and timestamp. It is configurable through
`OPTIMIZATION_PRICE_LOOKUP_CACHE_MB` (default 32 MiB), exposes hit/miss/memory
counts, and is included in optimizer pre-run memory estimates and runtime
memory-cap checks. Missing actual prices still fail; price provenance is
unchanged.

An in-process A/B run, with one unmeasured warm-up for each configuration,
measured four grouped variants at **19.925 s with the cache disabled** and
**16.949 s with the cache enabled** (1.176×, or 17.6% faster). Results were
identical. The enabled run recorded 5,318 hits, 1,773 misses, and 603,862
estimated cache bytes under the 32 MiB limit.

### Same-run standard versus grouped benchmark

The reproducible benchmark now warms up each path once before timing to avoid
the prior standard-first cold-file-cache bias. On the fixed workload above,
the measured run was:

| Measurement | Standard engine | Grouped replay |
|---|---:|---:|
| Four-variant elapsed time | 39.555 s | 34.825 s |
| Throughput | 0.101 variants/s | 0.115 variants/s |
| Peak traced Python allocations | 20,369,263 bytes | 18,119,664 bytes |
| Full-result equivalence | Pass | Pass |

Measured speedup for this run was **1.136×**. Tracemalloc memory does not
include native-extension allocations or the operating-system page cache.
These results are local to the stated archive and machine.

The focused archive, optimizer, API-cap, and exit-equivalence suites passed
**41 tests** (one existing Pydantic deprecation warning). No dependencies
were added.

## Step 3 — persistent jobs and trials

Completed:

- Added durable optimization-job and per-variant trial tables. The job record
  stores the full request/variant space, strategy identifier and canonical
  version fingerprint, search method/seed, objectives, split configuration,
  limits, lifecycle timestamps, status, and explicit error text.
- Added `POST /api/optimization/jobs`, job status, trial listing/detail, and
  cancellation endpoints. Progress is computed from persisted trial rows.
- A bounded in-process scheduler runs jobs outside HTTP requests, enforces the
  configured concurrent-job cap, resumes queued/interrupted jobs at startup,
  and replays only variant IDs without completed trial records.
- Each trial is committed as soon as the authoritative standard-engine replay
  finishes; settings and trades are compressed, while metrics, cost basis,
  provenance, fingerprints, duration, and rejection reasons remain queryable.
  Expected unavailable historical prices are recorded as rejected trials;
  unexpected failures mark the job failed with an error.
- Runtime limits include archive preflight time. Job-level memory limits are
  checked before replay and during replay. Shutdown requeues interrupted work.
  No live-order tool or model call was added.
- Focused job/API/replay validation: **30 passed** (one existing Pydantic
  deprecation warning), including trial cap checks, exact persisted progress,
  cancellation, startup recovery, and resume without repeating completed
  trial IDs.

Checkpoint: Step 3 complete. Step 4 below now records chronological and
walk-forward segments for each stored trial.

## Step 4 — chronological splits and evidence guard

Completed:

- Job split configuration supports chronological train/validation/test fractions
  and rolling walk-forward windows, with configurable session/trade evidence
  minimums (defaults: 5 sessions and 10 trades per segment).
- The worker splits only on dates with observed archived candles. Realized
  session lists and segment boundaries are stored on the job. Empty segments
  are marked `NOT_RUN`; no bars, trades, or metrics are fabricated.
- Trial rows store per-segment metrics and evidence status/reasons. Segments
  below either threshold are labelled `INSUFFICIENT_EVIDENCE`; the candidate
  selection gate in Step 7 must use these persisted labels.
- Interrupted jobs persist segment outputs and skip already-computed segments
  on resume; completed trial progress excludes partially persisted trials.
- Deterministic split, walk-forward, evidence, and resumed-segment tests pass.

Checkpoint: Step 4 complete. The test/validation boundaries are stored and
there is no path that fills missing sessions with synthetic data. Candidate
recommendation enforcement remains in Step 7.

## Step 5 — search methods and held-out test guard

Completed:

- Durable jobs accept grid, seeded random, one-at-a-time sensitivity, and
  condition-ablation search. Random samples use the stored seed; ablation
  generates the baseline and one variant per omitted entry/exit condition.
- Finalist selection aggregates only the configured train/validation segments
  and requires every configured objective metric to be present. Each objective
  is converted to a direction-adjusted percentile rank among trials; the
  selection score is the arithmetic mean of those ranks. A single objective
  is rejected.
- The frozen selection record stores its source segments, objective scores,
  finalist IDs, trial count, and timestamp. Only those frozen finalists are
  replayed on held-out test segments; test results cannot update selection.
  Test-touch state is persisted before replay and completion is recorded after.
- Leakage tests reject test segments as selection inputs and verify that
  changing held-out test metrics does not change train/validation selection.
  Search, variant generation, job-resume, and selection tests passed:
  **11 passed** in the focused Step 5 run (one existing Pydantic deprecation
  warning).

Checkpoint: Step 5 complete. Step 6 robustness work must use validation data
or another non-test segment so it cannot re-evaluate or influence the held-out
test segment.

## Step 6 — finalist robustness checks

Completed:

- Finalist neighbor probes replay adjacent declared values through the
  authoritative engine on validation segments only. A neighbor is a plateau
  when its net profit remains non-negative and retains at least 50% of a
  positive baseline validation net profit; otherwise it is marked `SHARP_PEAK`.
  A non-positive baseline is marked `NOT_COMPARABLE`, not treated as a pass.
- Slippage stress probes replay at 1.5× and 2× configured slippage. The fee
  profile is unchanged. With a zero or unavailable configured slippage,
  sensitivity is explicitly `NOT_RUN` rather than inventing a baseline.
- Stored validation trades provide minimum-trade evidence, top-three positive
  net-trade profit concentration, and net/gross/cost breakdowns by weekday,
  session-time bucket, and expiry versus non-expiry day. Expiry breakdown is
  `NOT_RUN` when actual leg expiry metadata is absent.
- The multiple-testing-aware Sharpe field is explicitly an approximation:
  `raw_sharpe - sqrt(2 * ln(max(total_variants_tried, 2)) / max(trade_count, 1))`.
  It is an informational penalty, not canonical deflated Sharpe and not a
  recommendation rule. The count includes the original search variants and
  executed robustness probes.
- Alternate timeframe checks use the archived timeframe candles supplied to
  the job, and are `NOT_RUN` when no alternate timeframe archive exists.
  Cross-instrument checks are `NOT_RUN` because the job archive contract does
  not supply alternate-instrument data. All checks use validation segments;
  held-out test results are not reread or used.
- Robustness summaries are persisted in each finalist's trial record.
  Deterministic diagnostics/probe tests and the optimizer-focused backend
  suite passed: **47 passed** (one existing Pydantic deprecation warning).

Checkpoint: Step 6 complete for the available archive inputs. Neighbor
classification and the multiple-testing penalty are documented heuristics;
they are evidence fields for Step 7, not standalone statistical guarantees.

## Step 7 — candidate status, Pareto metrics, and immutable versions

Completed:

- Finalist assessment uses train and validation only. It reports net return,
  maximum drawdown, Sharpe, Sortino, profit factor, expectancy, and neighbor
  stability. Candidates need configured session/trade evidence in every
  selection segment and all seven objective values to be assessed for the
  Pareto frontier.
- The Pareto rule compares net return, Sharpe, Sortino, profit factor,
  expectancy, and stability as maximize objectives; maximum drawdown is
  minimized. A candidate is dominated only when another is at least as good
  on every metric and strictly better on at least one.
- Candidate status is `INSUFFICIENT_EVIDENCE` when segment thresholds or
  required metrics are missing; `REJECTED` for sharp-neighbor results,
  negative slippage-stressed outcomes, non-positive train/validation return,
  or Pareto domination; and `RECOMMENDED` only for sufficiently evidenced,
  non-dominated candidates passing those checks. Test-segment values are
  explicitly excluded from the assessment.
- The repository did not contain immutable strategy version lineage. Added
  an append-only version table and explicit save/list APIs. Saving validates
  the stored canonical config, requires a `RECOMMENDED` assessment, records
  parent fingerprint, source job/trial, original job request and exact
  settings, and is idempotent for a source trial. It does not mutate saved
  strategy configs or deploy anything.
- Deterministic Pareto, evidence, test-isolation, and immutable save/idempotency
  tests pass; the full optimizer-focused suite passed **50 tests** (one
  existing Pydantic deprecation warning).

Checkpoint: Step 7 complete. Candidate versions are persisted but paper
deployment remains an explicit separate flow; no broker/live-order path was
added.

## Step 8 — AI optimizer tools and explicit approval

Completed:

- Extended the existing agent tool registry with tools to inspect strategy
  versions and optimizer capabilities, prepare an archive-preflighted proposal,
  and read persisted job status/results. Proposal preparation creates a pending
  approval only; a separate explicit user action is required to submit it.
- Removed the legacy short synchronous optimizer tool from the agent's tool
  surface. Agent instructions require claims to be grounded in stored job and
  trial records and labeled as verified results, statistical observations,
  interpretations, or proposed experiments. No live-order tool was added.
- Added approval/rejection actions for pending proposals. Approval dispatches
  the durable job flow; it does not place broker orders.
- Agent and API regression suites passed. No external model was configured or
  called, so the requested 20-description natural-language evaluation was not
  run. Tool behavior and approval boundaries were tested without an LLM.

Checkpoint: Step 8 complete for application-side tool and approval wiring.
Natural-language quality evaluation is deferred until the user supplies a
provider configuration.

### Tool-output and approval UX follow-up

Saved-strategy results are compact and paginated, with exact IDs/names and
snapshot eligibility but no full strategy JSON. The optimizer dimension
catalog is filterable and paginated; proposal results return only the selected
dimensions rather than echoing the full catalog. Rejected-variant details are
bounded to a preview in the model response, while the full list remains in the
persisted pending-approval record. Archive coverage responses include actual
counts and bounded per-contract/gap previews to avoid dropping the proposal
summary at the tool context limit.

The optimizer results page now links directly to the guided AI optimization
request. The request is prefilled but not sent automatically; approval remains
an explicit user action, and a submitted job opens in the results page. Focused
tool tests verify paginated responses stay below the 12,000-character tool
context limit. The frontend build, tests, app-shell probe, and local browser
check passed.

### Automatic archive handoff

The agent now has a complete server-side data-source handoff for a selected
immutable strategy version:

- Historical backtest records retain the actual candle archive references and
  market-data snapshot hash. The model-facing response stays compact and does
  not include the full archive-reference lists.
- `discover_optimization_data_sources` finds matching local Upstox archives and
  metadata snapshots for the exact version, returning bounded source IDs rather
  than asking the model to invent or copy hashes.
- If no local source matches, `run_optimizer_baseline_backtest` runs the exact
  immutable version through the existing historical engine and persists its
  returned references. `prepare_optimization` rejects a baseline not linked to
  the same version ID and fingerprint.
- Proposal preparation resolves the source on the server and still runs the
  existing archive verification and per-variant actual-price preflight. A
  matching manifest alone is not represented as proof of coverage. The tool
  creates only a pending approval; the explicit application approval remains
  required before any persistent optimization job is submitted.

The agent system instructions now specify this discovery → optional baseline
backtest → preflighted proposal flow. Focused agent/API/job tests passed
**31 tests**; the full backend suite passed **376 tests and 38 subtests** with
one existing Pydantic deprecation warning. No model provider or credentials
were used in the test flow, and no broker orders are available to the agent.

## Step 9 — optimizer results and paper-deploy handoff

Completed:

- Added the optimizer results route and navigation, with job progress and trial
  details sourced from persisted records, candidate statuses/evidence,
  train/validation/test metrics, robustness data, archive coverage, and
  baseline comparison when the batch contains a baseline trial.
- Candidate saving is available only for recommended candidates and creates a
  new immutable strategy version. Sending a saved candidate to paper deploy is
  a separate user action through the existing paper strategy deployment API.
  No automatic deployment or live broker path was added.
- Added frontend service/UI regression coverage for optimization results and
  candidate actions.

Checkpoint: Step 9 complete. Paper deployment remains explicit and uses the
existing paper-only application path.

## Final validation and limitations

- Backend: **370 passed, 38 subtests passed**; one pre-existing Pydantic
  deprecation warning.
- Frontend: **22 passed across 7 files**.
- Production build (`tsc` + Vite): passed.
- Standalone TypeScript runtime plan: **3 passed** — production build, frontend
  tests, and HTTP 200 from the optimizer route's app shell.
- Existing equivalence tests remain the standard-engine parity gate; no
  separate full-range run completed because the current 62-session archive
  lacks actual option prices required by the canonical strategy. No provider
  fetch was made and no coverage beyond locally verified archives is claimed.
- Cross-instrument robustness remains `NOT_RUN`; cross-timeframe checks require
  supplied archived data. Statistical neighbor and multiple-testing fields
  remain documented heuristics, not guarantees.
- AI proposal quality across realistic natural-language prompts remains
  unverified until a model provider is configured. Phase 3 did not start
  research ingestion, distributed execution, or live trading.
