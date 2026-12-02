# Canonical Strategy Contract

StockLab uses the versioned contract in
`backend/app/strategies/canonical_schema.py` as the authoritative boundary for
the visual builder, AI tools, backtests, and paper runtime.

## Contract endpoints

- `GET /api/ai/strategy-schema` returns the Pydantic-generated JSON Schema and
  capability metadata.
- `POST /api/ai/strategy/validate` runs schema, semantic, capability, and data
  readiness checks.
- `POST /api/ai/strategy/execution-plan` returns a deterministic plan only for
  an execution-ready strategy.
- `GET /api/ai/strategy/capabilities` returns machine-readable support status.

Validation issues contain `field_path`, `error_code`, `description`,
`severity`, `suggested_correction`, and `blocks_execution`. Legacy strategies
without `schema_version` are interpreted as version 1. Unknown fields are
rejected and reported; they are never silently discarded.

The execution plan includes required instruments, timeframes, indicators,
historical/live data requirements, case priority, risk checks, pricing
requirements, and a strategy fingerprint. Historical option data and
historical margin remain explicitly data-dependent or approximate, respectively.

## Schema v2 selectors and legacy conditions

Schema v2 supports fixed-distance and percentage-of-underlying contract
selectors, in addition to legacy ATM/OTM/ITM selectors. Nearest-premium and
premium-range selectors require actual archived contract candles for every
candidate; missing prices block resolution and never trigger theoretical
pricing. Delta selectors are rejected unless real historical Greeks are
available. Existing saved strategies retain their legacy selector behavior.

Legacy conditions may provide `indicator`/`operator`/`value` instead of
`lhs`/`op`/`rhs_value`. During canonicalization, optional `rhs_value` fields
can be present with a `null` value while the legacy `value` remains populated.
The engine therefore falls back to `value` when `rhs_value` is null, preserving
saved-strategy condition semantics.

## Backward-compatible exit rules

The optional `exit_rules` object preserves existing behavior when omitted.
It supports aggregate signed net premium points per share across configured
legs, weighted by leg lots, for point stops and targets; a reward-to-risk
target derived from a required point stop, maximum holding candles, square-off
time, and fixed step-based trailing stop. If stop and target both cross during
the same candle, stop takes precedence. Point exits use actual contract OHLC to
detect a crossing and actual per-leg candle closes as fills; square-off uses the
first candle at or after the configured time. Missing historical contract
prices fail explicitly, with no theoretical fallback.

Fixed trailing is evaluated on candle closes. It arms at the configured
activation profit, moves to the break-even offset, then advances by the
configured step for each additional step of peak profit; it never moves down.
These exit rules change execution, not indicator or entry-signal generation.
They are compared against the standard engine in the focused exit-equivalence
tests.

## Optimization API

The versioned optimization contract is `spec_version: 1` and accepts only
backend-allowlisted dimension paths. Concrete variants are validated with the
canonical strategy validator before execution. The dimension catalog marks
each dimension `SUPPORTED`, `PARTIAL`, or `NOT_SUPPORTED`, includes proof-test
references, and identifies whether it changes signals or execution.

Endpoints under `/api/optimization`:

- `GET /dimensions` — executable-dimension support catalog.
- `POST /variant-space/validate` — validate a space and return exact counts.
- `POST /variant-space/estimate` — validate archive/snapshot identity, count
  variants, and enforce runtime and memory caps before execution.
- `POST /coverage/preflight` — replay each concrete variant against only the
  supplied verified archives and return runnable/rejected variants with
  reasons, observed sessions, date ranges, contracts, and timestamp gaps.
- `POST /batches` — run a bounded archive-only batch; signal indicators and
  condition masks are prepared per distinct signal configuration, then each
  variant is re-simulated through the standard engine.
- `GET /batches/{batch_id}` and `GET /batches/{batch_id}/variants` — retrieve
  batch and variant summaries.
- `GET /batches/{batch_id}/variants/{variant_id}` — retrieve settings, trades,
  metrics, provenance, and reproduction fingerprints.
- `POST /jobs` — persist and queue a bounded optimization job. Request fields
  include the strategy ID, versioned variant space, archive references, search
  mode/seed, objectives, split configuration, and optional limits. A requested
  limit cannot exceed the configured trial, runtime, or memory cap.
- `GET /jobs/{job_id}` — return lifecycle state and progress counted from
  persisted trials.
- `GET /jobs/{job_id}/trials` and
  `GET /jobs/{job_id}/trials/{variant_id}` — retrieve trial summaries or the
  compressed, reproducible strategy/trade payload and provenance.
- `POST /jobs/{job_id}/cancel` — cancel a queued or running job.

Runs require verified candle archives and, for derivative legs, a matching
provider metadata snapshot plus archived contract candles. The optimizer does
not make provider requests, use theoretical fallback prices, or place live
orders. The grouped runner still calls the standard engine for each variant's
execution simulation; it is not a separate vectorized engine. Large-archive
equivalence passed on the largest local archive (20 observed sessions), but
6–12-month coverage and performance remain unverified. For a contract, replay
merges all overlapping verified candle chunks, rejects conflicting values for
overlapping timestamps, and fails at a requested timestamp when its actual
price is absent.

For archived replay, exact `(contract, timestamp)` price lookups are memoized
in a bounded LRU cache (`OPTIMIZATION_PRICE_LOOKUP_CACHE_MB`, 32 MiB by
default). Cache usage is included in the optimizer's memory-cap checks and
reported with hit, miss, and memory counts; it does not change price
provenance or missing-price behavior.

The coverage preflight uses the standard engine and may take about one
backtest per variant; it does not persist results or request provider data.

Jobs are persisted before they are queued and executed by a bounded in-process
worker outside the request handler. On application startup, queued and
interrupted running jobs are scheduled again; trial IDs already stored are
skipped. A completed or explicitly rejected trial is committed immediately,
and status progress is derived from those records. The scheduler limit is
per application process, not a distributed lock. Jobs support configurable
chronological train/validation/test splits and rolling walk-forward windows.
Realized observed-session boundaries and per-segment metrics/evidence are
stored with each job/trial; empty segments are marked `NOT_RUN`, not filled
with synthetic candles. Evidence defaults to at least five sessions and ten
trades per segment, and undersized segments are labelled
`INSUFFICIENT_EVIDENCE`.
The resumable archive-builder command accepts `--strike-window N` (1–20) to
archive both option types for the N strike levels nearest the first observed
underlying spot of each session, for each expiry selection in the strategy.
Contracts are unioned across sessions, and actual gaps or failed contract
requests remain visible in its machine-readable coverage report.
