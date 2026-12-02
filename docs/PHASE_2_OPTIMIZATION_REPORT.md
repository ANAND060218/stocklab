# Phase 2: Optimization engine

## Closeout status: PARTIAL

Phase 2 work is documented below. Phase 3 (search methods, AI planner,
overfitting validation, and results UI) has not started. The supported subset
is backend-validated and uses the standard `AlgoverseEngine`; unsupported
dimensions are not advertised as runnable.

## Step 0 — fee schedule: DONE

Post-copy-date trade dates use the latest configured effective rates and are
labelled `APPROXIMATED_WITH_CURRENT_RATES`; rates absent from the source remain
`UNCONFIGURED`. The versioned fee profile remains fixed for a batch and cannot
be overridden per variant. Focused financial tests cover dated rate changes
and all three cost-basis labels.

## Step 1 — component profile and corrected archived benchmark

The previously recorded 1.151190-second / ₹9,761.72 result is **superseded**.
The final compatibility regression test found that canonical normalization
adds `rhs_value: null` to legacy conditions while retaining `value`; the
engine then ignored the legacy value. This changed the Iron Condor's 15:14 exit
to the default 09:20. The legacy fallback is now fixed and tested, and the
benchmark was rerun on the normalized strategy.

Fixed workload:

- Iron Condor template, NIFTY 50, 5-minute strategy timeframe.
- 225 underlying bars from 2026-10-15 through 2026-10-19 (three trading days).
- 11 verified derivative candle archives and metadata snapshot
  `1dadd462a826f3b9d0a9297cac73d044239fdb63809d3a09102ac3b61e3b198f`.
- Underlying archive
  `4fc2f27b6657ab87cc739e61248986b29c287f7b91352669a558a4b1be77d1af`.
- Archive-only; no provider request or theoretical price fallback.
- Four variants: strategy stop percentage 25/30 and one leg's lot count 1/2.
- Standard runs used `AlgoverseEngine` without shared optimization caches.

The reproducible `backend/profile_archived_backtest.py` run measured one
standard-engine backtest at 3.528 s end to end (2.964 s inside the engine),
with 3 trades and ₹9,828.94 net. The exclusive stage accounting was:

| Component | Time |
|---|---:|
| Archive discovery, verification, loading, and setup | 2.190 s |
| Indicator calculation | 0.996 s |
| Trade simulation | 0.149 s |
| Contract price lookup | 0.117 s |
| Contract resolution | 0.045 s |
| Signal evaluation | 0.021 s |
| Charges | 0.0050 s |
| Metrics | 0.0006 s |
| Serialization | 0.0041 s |

The three largest measured categories are archive/setup (62.07%), indicator
calculation (28.24%), and trade simulation (4.23%). The archive/setup figure includes discovery and
verification of local manifests, not only Parquet reads. This is a small
three-session profile, not a one-year workload; timings vary with local archive
I/O.

The separate `backend/benchmark_archived_replay.py` comparison uses the same
225 bars, 11 overlapping derivative archives, metadata snapshot, and four
variants for both paths:

| Measurement | Standard engine | Grouped signal preparation + replay |
|---|---:|---:|
| Four-variant elapsed time | 8.204 s | 2.452 s |
| Throughput | 0.488 variants/s | 1.631 variants/s |
| Peak Python allocation under `tracemalloc` | 4,426,590 bytes | 4,301,443 bytes |
| Result equality | Identical complete result objects | Identical complete result objects |

Measured speedup is 3.35× for this workload only. `tracemalloc` does not include
native-extension allocations or OS page-cache memory. This is not a
production-scale or one-year speedup claim.

The largest existing local archive was also profiled and compared over
2026-10-15 through 2026-11-13 (20 observed sessions, 1,500 underlying bars,
72 overlapping derivative archives):

| Component | Time |
|---|---:|
| Archive discovery, verification, loading, and setup | 4.541 s |
| Indicator calculation | 4.657 s |
| Contract price lookup | 0.854 s |
| Trade simulation | 0.778 s |
| Contract resolution | 0.353 s |
| Signal evaluation | 0.143 s |
| Charges | 0.0848 s |
| Metrics | 0.0033 s |
| Serialization | 0.0231 s |

The single standard run took 11.437 s end to end (10.892 s inside the engine),
produced 20 trades, and netted ₹31,787.42. For the same four variants:

| Measurement | Standard engine | Grouped signal preparation + replay |
|---|---:|---:|
| Four-variant elapsed time | 18.794 s | 15.843 s |
| Throughput | 0.213 variants/s | 0.252 variants/s |
| Peak Python allocation under `tracemalloc` | 19,738,766 bytes | 16,780,174 bytes |
| Result equality | Identical complete result objects | Identical complete result objects |

The measured speedup on this larger available archive is 1.19×. Its three
largest measured stages are indicator calculation (40.72%), archive/setup
(39.70%), and contract price lookup (7.47%). It is the
relevant local larger-range comparison, but still only spans 20 observed
sessions, not the requested 6–12 months. A benchmark on a longer archive is
not claimed.

## Step 2 — contract selection

Canonical schema v2 adds fixed distance in points, percentage of underlying,
nearest actual premium, and actual-premium-range selectors while preserving
legacy selector inputs. Selection is deterministic against the archived
metadata snapshot. Premium selection requires actual historical contract
prices for all candidates and errors when they are unavailable; it never
uses theoretical prices. Delta selection is rejected because real historical
Greeks are unavailable.

### Resumable archive build and current local coverage

`backend/build_candle_archive.py` provides a resumable, chunk-checkpointed
archive job with bounded retry/backoff, atomic checkpoints, archive
fingerprint verification, and per-contract availability/coverage reporting.
Its resume and no-fabricated-data behavior is covered by
`backend/tests/test_archive_builder.py`. A live provider job was not run in
this environment: doing so would transmit the configured access credential to
an external provider. Therefore no new range or provider availability is
claimed.

Inspection of the existing local Upstox archives found:

| Instrument group | Available local coverage | Status |
|---|---|---|
| NIFTY 50, 5-minute | 1,500 bars on 20 observed sessions, 2026-10-15 through 2026-11-13; 75 bars/session and no intraday 5-minute gaps in observed sessions | Partial for the manifest's 2026-10-15 through 2026-11-14 range; no bars on 2026-10-20 or 2026-11-10, not classified here as exchange holidays |
| 72 archived derivative contracts | 1-minute source candles, recorded under the 5-minute strategy timeframe; each contract has a different start/end and 385–1,925 rows | Partial per contract; no missing 1-minute intervals inside its observed sessions; not a continuous 6–12-month contract archive |

Derivative archive cohorts: expiry 2026-10-19 (10 contracts, Oct 15–19),
2026-10-27 (16, Oct 21–27), 2026-11-03 (18, Oct 28–Nov 3), 2026-11-09
(16, Nov 4–9), and 12 contracts without an expiry suffix (Nov 11–14).
This is the per-contract inventory of what is already archived, grouped by
expiry cohort; it is not an exhaustive missing-contract matrix because the
provider archive job was not run and no complete candidate-contract universe
for every session is available locally.
The canonical provider was corrected to merge overlapping, individually
verified per-contract chunks. Conflicting overlapping candle rows fail
explicitly, and absent timestamps still fail at the requested price lookup.
The 20-session grouped/standard result comparison above passes exact result
equality. The 6–12-month archive build remains unrun in this environment
because it would transmit the configured access credential to an external
provider. Resume by rerunning the same command and arguments locally with
authorized provider credentials; completed verified chunks are reused:

```powershell
Set-Location C:\Users\anand\Desktop\stock\stocklab\backend
$env:PYTHONPATH='..'
python build_candle_archive.py --strategy-json C:\path\to\strategy.json --from-date 2026-05-14 --to-date 2026-11-14 --timeframe 5m
```

## Step 3 — declarative variant-space support catalog

The versioned `spec_version: 1` contract validates paths and values, produces
concrete canonical strategy configs, counts the exact Cartesian and
signal/execution variants, and applies caps before execution. The catalog
below is generated from the backend capability registry. `SUPPORTED` entries
have a named proof test; `PARTIAL` entries are conditional on data; entries
marked `NOT_SUPPORTED` are rejected as executable dimensions.

| Dimension | Status | Changes | Proof test | Limitation / reason |
|---|---|---|---|---|
| contract.fixed_distance_points | SUPPORTED | EXECUTION | `test_distance_and_percentage_selectors_use_nearest_listed_strike` | — |
| contract.percent_underlying | SUPPORTED | EXECUTION | `test_distance_and_percentage_selectors_use_nearest_listed_strike` | — |
| contract.premium_nearest | PARTIAL | EXECUTION | `test_premium_selectors_use_actual_candidate_contract_candles` | Needs actual archived premiums for every candidate at the selected expiry; otherwise resolution fails. |
| contract.premium_range | PARTIAL | EXECUTION | `test_premium_selectors_use_actual_candidate_contract_candles` | Needs actual archived premiums for every candidate at the selected expiry; otherwise resolution fails. |
| contract.delta_target | NOT_SUPPORTED | EXECUTION | — | No real historical option Greeks are present in the configured availability evidence. |
| contract.expiry_choice | SUPPORTED | EXECUTION | `test_nearest_expiry_selects_nearest_weekly_contract` | — |
| structure.wing_width | NOT_SUPPORTED | EXECUTION | — | Not exposed as an executable dimension in this phase. |
| structure.hedge_distance | NOT_SUPPORTED | EXECUTION | — | Not exposed as an executable dimension in this phase. |
| structure.spread_width | NOT_SUPPORTED | EXECUTION | — | Not exposed as an executable dimension in this phase. |
| structure.leg_ratios | NOT_SUPPORTED | EXECUTION | — | Not exposed as an executable dimension in this phase. |
| indicators.parameters | SUPPORTED | SIGNAL | `test_indicator_parameter_and_timeframe_variants_match_standard_engine` | — |
| indicators.type_swaps | NOT_SUPPORTED | SIGNAL | — | Not exposed as an executable dimension in this phase. |
| indicators.timeframe | SUPPORTED | SIGNAL | `test_indicator_parameter_and_timeframe_variants_match_standard_engine` | — |
| indicators.output_used | NOT_SUPPORTED | SIGNAL | — | Not exposed as an executable dimension in this phase. |
| timeframe.base | SUPPORTED | SIGNAL | `test_validation_estimate_run_and_result_fetch_are_archive_only` | — |
| conditions.thresholds | SUPPORTED | SIGNAL | `test_variant_batch_matches_standard_engine_trade_for_trade` | — |
| conditions.lookbacks | SUPPORTED | SIGNAL | `test_lookback_variants_match_standard_engine` | — |
| conditions.confirmation_candles | NOT_SUPPORTED | SIGNAL | — | Not exposed as an executable dimension in this phase. |
| conditions.and_or | SUPPORTED | SIGNAL | `test_condition_join_and_inclusion_variants_match_standard_engine` | — |
| conditions.include_omit | SUPPORTED | SIGNAL | `test_condition_join_and_inclusion_variants_match_standard_engine` | — |
| exits.stop_loss_percent | SUPPORTED | EXECUTION | `test_variant_batch_matches_standard_engine_trade_for_trade` | Strategy-level percentage stops only. |
| exits.target_percent | SUPPORTED | EXECUTION | `test_variant_batch_matches_standard_engine_trade_for_trade` | Strategy-level percentage targets only. |
| exits.atr_multiple | NOT_SUPPORTED | EXECUTION | — | ATR-multiple stop/target semantics are not implemented. |
| exits.stop_loss_points | SUPPORTED | EXECUTION | `test_priority_exit_variants_match_standard_engine_trade_for_trade` | Aggregate signed net premium points per share across configured legs, weighted by leg lots; stop takes precedence if stop and target both cross a candle. |
| exits.target_points | SUPPORTED | EXECUTION | `test_priority_exit_variants_match_standard_engine_trade_for_trade` | Uses actual per-leg candle-close fills; missing actual prices fail the run. |
| exits.reward_to_risk | SUPPORTED | EXECUTION | `test_priority_exit_variants_match_standard_engine_trade_for_trade` | Requires a point stop and derives the target; explicit target and reward-to-risk cannot both be set. |
| exits.trailing_fixed | SUPPORTED | EXECUTION | `test_fixed_step_trailing_variants_match_standard_engine` | Close-based fixed step: activation, break-even offset, and step size are explicit; stop never moves down. |
| exits.trailing_atr | NOT_SUPPORTED | EXECUTION | — | Not exposed as an executable dimension in this phase. |
| exits.trailing_parabolic_sar | NOT_SUPPORTED | EXECUTION | — | Not exposed as an executable dimension in this phase. |
| exits.trailing_moving_average_step | NOT_SUPPORTED | EXECUTION | — | Not exposed as an executable dimension in this phase. |
| exits.break_even | NOT_SUPPORTED | EXECUTION | — | Not exposed as an executable dimension in this phase. |
| exits.partial_exits | NOT_SUPPORTED | EXECUTION | — | Not exposed as an executable dimension in this phase. |
| exits.indicator_based | NOT_SUPPORTED | SIGNAL | — | Not exposed as an executable dimension in this phase. |
| exits.time_based_and_square_off | SUPPORTED | EXECUTION | `test_priority_exit_variants_match_standard_engine_trade_for_trade` | Time exit is maximum held candles; square-off uses the first candle at/after configured time and fails if actual contract prices are missing. |
| exits.leg_or_case_level | NOT_SUPPORTED | EXECUTION | — | Not exposed as an executable dimension in this phase. |
| time_filters.entry_window | SUPPORTED | SIGNAL | `test_weekday_and_direction_variants_match_standard_engine` | — |
| time_filters.time_buckets | NOT_SUPPORTED | SIGNAL | — | Not exposed as an executable dimension in this phase. |
| time_filters.no_trade_first_minutes | NOT_SUPPORTED | SIGNAL | — | Not exposed as an executable dimension in this phase. |
| time_filters.day_of_week | SUPPORTED | SIGNAL | `test_weekday_and_direction_variants_match_standard_engine` | — |
| time_filters.expiry_day | NOT_SUPPORTED | SIGNAL | — | Not exposed as an executable dimension in this phase. |
| time_filters.month | NOT_SUPPORTED | SIGNAL | — | Not exposed as an executable dimension in this phase. |
| entry_timing.signal_close_or_next_open | NOT_SUPPORTED | SIGNAL | — | Not exposed as an executable dimension in this phase. |
| entry_timing.delay_candles | NOT_SUPPORTED | SIGNAL | — | Not exposed as an executable dimension in this phase. |
| trade_count.maximum_entries_per_day | SUPPORTED | EXECUTION | `test_trade_count_and_reentry_variants_match_standard_engine` | Setting the maximum to 1 provides one-trade-per-day behavior. |
| trade_count.cooldown | SUPPORTED | EXECUTION | `test_trade_count_and_reentry_variants_match_standard_engine` | — |
| trade_count.reentry_limit | SUPPORTED | EXECUTION | `test_trade_count_and_reentry_variants_match_standard_engine` | — |
| regime.adx_strength | NOT_SUPPORTED | SIGNAL | — | Not exposed as an executable dimension in this phase. |
| regime.higher_timeframe_trend | NOT_SUPPORTED | SIGNAL | — | Not exposed as an executable dimension in this phase. |
| regime.volatility_percentile | NOT_SUPPORTED | SIGNAL | — | Not exposed as an executable dimension in this phase. |
| regime.gap_days | NOT_SUPPORTED | SIGNAL | — | Not exposed as an executable dimension in this phase. |
| regime.narrow_range_days | NOT_SUPPORTED | SIGNAL | — | Not exposed as an executable dimension in this phase. |
| regime.vix | NOT_SUPPORTED | SIGNAL | — | Not exposed as an executable dimension in this phase. |
| sizing.fixed_lots | SUPPORTED | EXECUTION | `test_variant_batch_matches_standard_engine_trade_for_trade` | — |
| sizing.percent_capital | NOT_SUPPORTED | EXECUTION | — | Not exposed as an executable dimension in this phase. |
| sizing.risk_based | NOT_SUPPORTED | EXECUTION | — | Not exposed as an executable dimension in this phase. |
| sizing.direction | SUPPORTED | SIGNAL | `test_weekday_and_direction_variants_match_standard_engine` | Supports `BOTH`, `LONG_ONLY`, and `SHORT_ONLY`. |
| sizing.option_buy_sell | SUPPORTED | EXECUTION | `test_contract_selector_variants_match_standard_engine_with_fixed_contract_data` | — |
| sizing.kelly | NOT_SUPPORTED | EXECUTION | — | Not exposed as an executable dimension in this phase. |
| sizing.optimal_f | NOT_SUPPORTED | EXECUTION | — | Not exposed as an executable dimension in this phase. |
| execution.slippage | SUPPORTED | EXECUTION | `test_slippage_variants_match_standard_engine` | — |
| execution.charge_profile | NOT_SUPPORTED | EXECUTION | — | The effective-dated fee profile is authoritative and cannot be overridden per variant. |

## Steps 4–8 — execution, equivalence, controls, storage, and API

- **Step 4 — PARTIAL.** Variants are grouped by signal configuration.
  Indicators and condition masks are prepared once per group; execution
  variants are re-simulated through the canonical `AlgoverseEngine`, not
  masked when trade state can change. Archived data and contract-price lookup
  caches are shared and memory use is checked against the configured limit.
  Execution still calls the standard engine once per variant; the path is
  sequential and is not a separate vectorized engine.
- **Step 5 — PARTIAL pending 6–12-month archive.** Focused equivalence tests
  compare standard and grouped execution across supported dimensions,
  including the new point/RR/time/square-off/trailing exits,
  no-trade/one-trade paths, re-entry, entry-candle stops, missing prices, and
  multi-leg/different-expiry contracts. Four-variant small-archive and
  20-session available-archive runs compared complete results exactly. No
  6–12-month equivalence result exists because that archive was not fetched.
- **Step 6 — DONE.** Exact counts, deterministic one-at-a-time/seeded-sample
  modes, and configurable variant/runtime/memory caps are available and
  tested. Runtime estimation remains conservative and workload-dependent.
- **Step 7 — DONE.** Batch and variant records persist exact settings,
  compressed trade results/reference, metrics, fee basis/provenance, and data
  plus metadata fingerprints.
- **Step 8 — DONE.** Backend APIs expose the dimension catalog, space
  validation, estimate, bounded batch run, batch/variant listing, and variant
  result retrieval under `/api/optimization`.

## Validation and remaining work

- Focused archive/exit/optimizer regression set: **27 passed** after the
  partial-chunk archive and capability-catalog changes.
- Full backend: **331 passed, 38 subtests passed**, one existing Pydantic
  deprecation warning.
- Full frontend: **19 passed across 6 files**.
- Production build (`tsc` + Vite): **passed**.

Phase 2c remains **PARTIAL**: the archive builder and grouped replay are
implemented and equivalent on the small and largest locally available
20-session archives, but no 6–12-month archive was fetched. Premium selection
remains dependent on actual archived premiums. The benchmark shows only 1.19×
speedup on the larger local workload; this does not establish thousands of
variants per second or multi-month performance. This does not authorize
starting Phase 3.

## Files changed for Phase 2c

- Profiling and benchmark CLIs: `backend/profile_archived_backtest.py`,
  `backend/benchmark_archived_replay.py`, and
  `backend/app/optimization/profiling.py`.
- Archive construction/replay: `backend/build_candle_archive.py`,
  `backend/app/market_data/archive_builder.py`, and
  `backend/app/market_data/upstox_derivatives.py`.
- Canonical signals, exits, and variants: `algoverse_unified_engine.py`,
  `backend/app/strategies/canonical_schema.py`,
  `backend/app/optimization/runner.py`, and
  `backend/app/optimization/variant_space.py`.
- Focused evidence: `backend/tests/test_archive_builder.py`,
  `backend/tests/test_candle_archives.py`,
  `backend/tests/test_optimization_engine.py`,
  `backend/tests/test_priority_exit_rules.py`, and
  `backend/tests/test_variant_space.py`.
- Documentation: `DEVELOPMENT_TRACKER.md`,
  `docs/PHASE_2_OPTIMIZATION_REPORT.md`,
  `docs/CANONICAL_STRATEGY_CONTRACT.md`, and
  `docs/ALGOVERSE_FINANCIAL_MODEL.md`.

## What remains before Phase 3

1. Run the archive builder locally with authorized credentials to obtain
   provider-confirmed 6–12-month coverage and a per-contract availability
   matrix; keep the checkpoint so rate-limited/interrupted runs resume.
2. Repeat equivalence and benchmark runs on that archive. The current 1.19×
   speedup on the 20-session archive is measured, not a guarantee of
   thousands-variant throughput; profile and address the dominant archive and
   indicator costs before making a broader performance claim.
3. Keep unsupported catalog dimensions rejected until implemented and proven
   against the canonical engine. Preserve the current no-theoretical-fallback,
   backend-validation, and disabled-live-order constraints.
4. Only after Phase 2 evidence and acceptance gates are satisfied should
   Phase 3 search methods, AI planning, overfitting validation, or results UI
   be considered. None was started here.

## Required checkpoint notes

- **After Step 1:** The legacy condition fallback is fixed. A reproducible
  3.528-second standard run and stage profile identify archive/setup,
  indicators, and trade simulation as the top costs. The four-variant grouped
  replay measured 3.35× speedup on the same small archive; this is not a
  large-range result.
- **After Step 3:** The versioned catalog now marks point stops/targets,
  reward-to-risk, time/square-off, and fixed-step trailing as supported with
  proof tests. Other unsupported dimensions remain rejected.
- **After Step 5:** Focused equivalence passes for the supported subset. Both
  the four-variant small archive and the largest available 20-session archive
  produce identical complete result objects. A 6–12-month archive remains
  unavailable.
- **After Step 7:** Batch and variant persistence includes configuration,
  metrics, compressed trades/reference, cost/provenance, and data fingerprints.
  No storage blocker was found in the focused API tests.
- **After Step 2c:** A resumable/backoff-enabled archive job is implemented
  and tested, but was not run against the provider. The local archive inventory
  is partial and covers only October–November 2026.
