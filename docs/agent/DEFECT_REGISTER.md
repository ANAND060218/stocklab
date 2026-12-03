# StockLab defect register

Evidence snippets below are limited to a short source expression (at most five
lines). Statuses describe the current checked-in implementation, not future
acceptance. Seed IDs are preserved. Fresh independent findings start at D100.
`PARTIAL` means some supporting behavior exists, but the specified behavior is
not complete or consistent across callers.

| ID | Status | Evidence (real source location — short snippet) |
|---|---|---|
| D01 | CONFIRMED | `backend/app/api/backtest.py:470` — `sharpe_ratio=1.45 if total_ret_pct > 0 else 0.65` |
| D02 | PARTIAL | `algoverse_unified_engine.py:3324` still divides by the final peak; shared `backend/app/analytics/equity.py:131` uses each point's running peak and `backend/tests/test_analytics.py::test_D02_drawdown_uses_time_local_peak` proves the library fix; Group 5 must migrate the legacy consumer |
| D03 | PARTIAL | `backend/app/strategies/conditions/evaluator.py::_compare_leaf`; `backend/tests/test_group2_conditions.py::test_D03_windowed_cross_below_compares_the_current_right_operand` — new evaluator uses the current RHS; legacy root-engine evaluation remains until Group 5 migration |
| D04 | PARTIAL | `backend/app/strategies/conditions/operands.py::resolve_operand`; `backend/tests/test_group2_conditions.py::test_D04_time_and_day_operands_are_typed_and_use_index_timezone` — new operands use exact typed names; legacy root-engine evaluation remains until Group 5 migration |
| D05 | CONFIRMED | `algoverse_unified_engine.py:1111,1289,1765,2106` — a `-1e9` default is interpreted with different sign comparisons in separate paths |
| D06 | PARTIAL | `algoverse_unified_engine.py:1100-1300,1764-2000` — derivative and synthetic paths have separate lifecycle loops; support is not shared |
| D07 | PARTIAL | `canonical_schema.py:242-260`; `api/backtest.py:516-519` — legacy feature flags migrate partially; `re_entry_trigger` is not migrated |
| D08 | CONFIRMED | `algoverse_unified_engine.py:1253-1268` — underlying point-stop direction is derived from BUY/SELL only |
| D09 | PARTIAL | `canonical_schema.py:169-185`; engine `:949-950` — generic `stop_loss_points`/`take_profit_points` remain ambiguous between underlying and premium |
| D10 | CONFIRMED | `algoverse_unified_engine.py:245,3044-3046`; `strategy_runtime.py:2958-2960` — absolute `0.05` and percentage `/100` models coexist |
| D11 | FIXED | `algoverse_unified_engine.py:1375-1445`; `backend/tests/test_financial_calculations.py::test_engine_persists_configured_charges_separately_from_gross_profit`; `backend/tests/test_group1_foundation.py::test_D11_slippage_applies_to_both_fills` — fills use adverse tick-rounded prices, both sides' slippage are counted, and charges use fill turnover |
| D12 | FIXED | `algoverse_unified_engine.py:69-81,2060-2170`; `backend/app/backtest/financial.py`; `backend/tests/test_financial_calculations.py::test_D12_engine_does_not_turn_unconfigured_charges_into_zero`; `backend/tests/test_group1_foundation.py::test_D12_financial_shim_requires_explicit_unconfigured_opt_in` — null totals raise, and the legacy shim requires explicit opt-in for an UNCONFIGURED result |
| D13 | CONFIRMED | `algoverse_unified_engine.py:1599-1602,2286-2289` — `or ... 25.0` / `or ... 50.0` SL/TP fallbacks |
| D14 | PARTIAL | `backend/app/analytics/performance.py:133` returns null PF without losses; `backend/app/analytics/calendar_stats.py:25` groups by year and month; `backend/tests/test_analytics.py::test_D14_undefined_metrics_and_calendar_keys` — library fixed, legacy root-engine report path remains for Groups 5/8 |
| D15 | PARTIAL | `backend/app/indicators/engine.py::legacy_aliases`; `backend/tests/test_indicator_engine.py::test_D15_rsi_legacy_alias_matches_wilder_output` — canonical RSI is Wilder-smoothed and explicitly aliased; the root engine's `rsi_14` EWM override remains for Group 5 to remove |
| D16 | PARTIAL | Engine exit and entry loops are separate per path; entry fills use the decision candle without a canonical `fill_timing` contract (`algoverse_unified_engine.py:1100-2300`) |
| D17 | CONFIRMED | `algoverse_unified_engine.py:1173-1194` — percentage leg exits compare P&L from a scalar premium; point exits are a separate rule |
| D18 | CONFIRMED | `backend/app/market_data/upstox_derivatives.py:1858-1872,2008` — `underlying_has_candle_start` selects index convention/resample label |
| D19 | CONFIRMED | `backend/app/market_data/upstox_derivatives.py:1568-1580,1685-1690` — missing historical bars can be replaced by synthetic BS values in the same series |
| D20 | PARTIAL | `backend/app/risk/margin_calculator.py:108` — `scenario_losses` and strike breakpoints feed basket margin; `margin_params.json` is unverified and legacy engine/backtest consumers still need migration |
| D21 | CONFIRMED | `backend/app/market_data/upstox_derivatives.py:1988-1993` — request range is capped at expiry and fails when it no longer overlaps |
| D22 | CONFIRMED | `algoverse_unified_engine.py:82-111,231-232,1531` — static lot/strike maps and a hardcoded expiry fallback remain |
| D23 | FIXED | `backend/app/market/calendar.py`; `backend/tests/test_group1_foundation.py::test_D23_calendar_adjusts_holiday_expiry_and_uses_special_session` — market sessions and holiday-adjusted expiries use the calendar loader; owner data remains unverified |
| D24 | PARTIAL | `backend/app/strategies/conditions/tree.py::legacy_conditions_to_tree`; `backend/tests/test_group2_conditions.py::test_D24_legacy_lists_use_standard_precedence_and_warn_with_ids` — new tree conversion uses AND-before-OR; legacy root-engine evaluation remains until Group 5 migration |
| D25 | PARTIAL | `algoverse_unified_engine.py:298,661,703,712` — indicator preparation catches broad errors and unknown operator/reference paths can return `False`; schema catches only validated entrypoints |
| D26 | PARTIAL | `backend/app/indicators/engine.py` Ichimoku outputs and `conditions/validation.py`; `backend/tests/test_indicator_engine.py::test_group2_ichimoku_cloud_is_forward_displaced_and_chikou_is_rejected` — spans are displaced and the new validator rejects Chikou; legacy caller migration remains |
| D27 | PARTIAL | `backend/app/strategies/condition_registry.py` and `conditions/validation.py`; `backend/tests/test_group2_conditions.py::test_D27_equality_tolerance_and_missing_between_bound` — tolerance and bounds are validated in the new library; the schema-validation hook still requires downstream wiring |
| D28 | FIXED | `backend/app/indicators/engine.py` Pine-direction alias; `backend/tests/test_indicator_engine.py::test_group2_supertrend_pine_direction_alias_and_future_independence` — Pine direction is the inverse of native direction and does not use future bars |
| D29 | ALREADY_FIXED | `backend/app/indicators/registry.py:170,191` — CCI and MFI defaults already specify `price_source: HLC3` |
| D30 | PARTIAL | `backend/app/strategies/conditions/operands.py::resolve_operand`; `backend/tests/test_group2_conditions.py::test_D30_ambiguous_bare_indicator_alias_is_rejected_with_candidates` — new resolver raises with candidates; legacy root-engine lookup remains until Group 5 migration |
| D31 | PARTIAL | `backend/app/strategies/conditions/evaluator.py::ConditionEvaluator`; `backend/tests/test_group2_conditions.py::test_D31_condition_cache_is_frame_fingerprint_scoped` — new evaluator vectorizes and scopes cached masks; root-engine diagnostics still require Group 5 integration |
| D32 | PARTIAL | `algoverse_unified_engine.py:164,253-260,2196-2198` — unused duplicate `compute_supertrend` exists; expiry validator is present but is named/limited to iron-condor cases |
| D40 | PARTIAL | `backend/app/risk/risk_guard.py:117` — `Order price must be explicitly supplied and greater than zero`; `paper_execution.py:255-256` still supplies `request.price or 100.0` and a capital default until Group 7 |
| D41 | PARTIAL | `backend/app/risk/risk_guard.py:422` — registry creates per-instance guards with bounded `deque`; `paper_execution.py:224-225` still assigns to frozen limits until Group 7 |
| D42 | PARTIAL | `paper_execution.py:215-224`; `strategy_runtime.py:3135-3163` — paper guard receives realized P&L; a separate runtime path checks realized plus unrealized |
| D43 | CONFIRMED | `paper_execution.py:249-257`; `risk_guard.py:255-267` — pre-trade call omits quote/open-position inputs; emergency check is only defined here |
| D44 | FIXED | `backend/app/risk/risk_calculator.py:212`; `backend/tests/test_group3_risk_pricing.py::test_D44_exact_payoff_reports_unbounded_short_straddle_and_defined_condor` — exact piecewise expiry payoff reports unbounded outcomes as null and includes breakevens/breakpoints |
| D45 | FIXED | `backend/app/execution/paper_pricing.py:191`; `backend/tests/test_group3_risk_pricing.py::test_D45_market_fill_walks_depth_and_keeps_partial_remainder` — quote age, depth VWAP, partial quantity, adverse ticks, and explicit one-sided LTP policy are covered |
| D46 | FIXED | `backend/app/models/enums.py`; `backend/tests/test_group1_foundation.py::test_D46_only_actual_quote_provenance_is_accepted` — only the three explicit actual quote sources are accepted |
| D47 | CONFIRMED | `backend/app/execution/paper_execution.py:518-530` — unwind uses a price fallback and records zero gross P&L/charges |
| D48 | FIXED | `backend/app/costs/charges.py`; charge adapters; `backend/tests/test_group1_foundation.py::test_D48_charge_adapters_agree_for_fifty_deterministic_fills` — all three public charge entry points delegate to the same calculations and agree across 50 deterministic trades |
| D49 | PARTIAL | `financial.py:143-160,222-263`; engine `:3375` — incomplete charge configuration can yield a zero total/UNCONFIGURED basis; profile path otherwise has dated rates |
| D50 | FIXED | `backend/app/analytics/performance.py:57,264`; `backend/tests/test_analytics.py::test_D50_daily_mtm_sharpe_and_drawdown_basis` — daily returns use sample standard deviation (`statistics.stdev`), the compatibility export delegates here, and the ten-point calculation verifies Sharpe, Sortino, CAGR, and MTM drawdown |
| D60 | CONFIRMED | `backend/app/execution/strategy_runtime.py:1426` — `None` targets on tick/reconcile cause `_process_cycle` to scan all eligible strategy groups |
| D61 | PARTIAL | `strategy_runtime.py:1804,1921,1994` — evaluation/provenance persists only the latest bar marker; missed closed bars are not explicitly replayed |
| D62 | PARTIAL | No `_run_live_position` symbol remains; daily checks exist at `strategy_runtime.py:3135-3163`, but runtime and engine still have separate lifecycle code |
| D63 | CONFIRMED | `strategy_runtime.py:174-183` — exit reason is mapped by lowercase substring tests |
| D64 | CONFIRMED | `backend/app/api/strategies.py:152` — missing source returns `"Theoretical Black-Scholes premium"` |
| D65 | PARTIAL | `algoverse_unified_engine.py:2630-2940`; `strategy_runtime.py:2780-3015` — manual controls are checked in both engine/runtime-facing state paths |
| D66 | PARTIAL | Current runtime/router/executor files lack a complete persisted margin ledger, pending-order recovery, EOD statement, alert/audit service, and paired global/per-strategy kill contract |
| D70 | CONFIRMED | `frontend/src/utils/strategyReport.ts:859-861` uses entry time; the entry marker and exit circle share the same `mx,my` |
| D71 | CONFIRMED | `strategyReport.ts:1019-1049,1496-1501` — PF `1.50`, ratio `1.5`, DD days `4`, streak `5W/2L`, and `Buy`/`CE`/`50` fallbacks |
| D72 | CONFIRMED | `strategyReport.ts:537-575,1032-1034,1144-1148` — chart derives equity/drawdown and capital card displays final equity; counts are trade-level |
| D73 | CONFIRMED | `backend/app/api/backtest.py:452,470,499-808,899` — fake metrics, five duplicated templates, and server-local `datetime.now().date()` |
| D80 | PARTIAL | `canonical_schema.py:35,169-202,208-222` — some strict v2 models exist, but key nested settings are untyped dictionaries and exit names/config semantics are incomplete |
| D81 | FIXED | `backend/app/strategies/canonical_schema.py`; `backend/tests/test_canonical_strategy_contract.py::CanonicalStrategyContractTests::test_D81_v1_migration_normalizes_exits_reentry_slippage_and_daily_loss` — negative daily-loss magnitudes are normalized with a warning |
| D100 | FIXED | **Fresh audit:** `backend/app/risk/risk_calculator.py:319`; `backend/tests/test_group3_risk_pricing.py::test_D100_running_max_drawdown_and_trade_risk_unbounded_are_none` — running maximum drawdown is carried separately from current drawdown |
| D101 | FIXED | **Fresh audit:** `backend/app/costs/charges.py`; `backend/tests/test_group1_foundation.py::test_D101_charge_adapters_reject_missing_or_invalid_dates` — invalid or missing fill dates fail; adapters no longer substitute wall-clock dates |
| D102 | CONFIRMED | **Fresh audit:** `backend/app/execution/paper_execution.py:692-701` — each partial close calls round-trip charges for `filled_close_qty`, recharging entry-side costs |
| D103 | CONFIRMED | **Fresh audit:** `backend/app/market_data/upstox_derivatives.py:162,528-565` — class-level expiry cache has no bound/expiry/prune path |

## Counts

- Seed register: **33 CONFIRMED, 7 FIXED, 15 PARTIAL, 1 ALREADY_FIXED** (56 seed items).
- Independent audit: **4 additional CONFIRMED** (D100–D103).
- Current known total: **44 confirmed at discovery; 7 fixed, 37 still confirmed, 15 partial, 1 already fixed**. No seed item was marked NOT_FOUND or NEEDS_DECISION.

Group and proving-test ownership for every confirmed item is in
`PLAN.md`'s defect-to-test map. Partial/already-fixed findings stay visible and
must be rechecked when their owning group runs.
