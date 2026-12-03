# StockLab adapted execution plan

This plan maps the nine specs to the checked-in repository. Execute strictly in
order. Paths below are repository-relative. Phase 0 artifacts must be committed
before production edits. A file shared by sequential groups is modified only for
the listed concern in that group's turn.

## Groups, real ownership, and spec adaptations

| Group | Real files owned / created | Adaptations and sequencing |
|---|---|---|
| 1 — Foundation | `backend/app/strategies/canonical_schema.py`; STRATEGY/CASE/LEG field registration in `condition_registry.py`; `backend/app/strategies/algoverse_templates.py`; `backend/app/models/enums.py`; new `backend/app/market/calendar.py`, `market/data/*.json`, `backend/app/costs/`, `backend/app/execution/slippage.py`, `backend/app/analytics/performance.py`, `backend/app/risk/legacy_margin_adapter.py`; `backend/app/backtest/financial.py`; charge adapters `backend/app/execution/upstox_charge_calculator.py`, `backend/app/risk/charge_calculator.py`; **minimal compatibility update in `backend/app/optimization/variant_space.py` so stop/target variants accept `None` for the newly canonical disabled state**; focused legacy-enum compatibility test under `backend/tests/`; **minimal compatibility shim in root `algoverse_unified_engine.py` for fixed-points slippage models, fill-based costs, disabled stop defaults, and explicit propagation of unconfigured charge results**; **minimal fill-date fix in `backend/app/execution/strategy_runtime.py`**; **minimal template migration in `backend/app/api/backtest.py`**; **strict reference-data startup gate in `backend/app/core/config.py` and `backend/app/main.py`** | No DB migration is required: the configured database is SQLite and the persisted enum column is string-backed without a CHECK constraint; a legacy-width SQLite test verifies newly added enum values remain readable. The repository has no Alembic setup, and no DB schema was changed, so creating migration scaffolding would be unrelated. The Group 1 spec's OWNS clause says not to edit the router, while task 1.1 requires moving its five template definitions into `algoverse_templates.py`; these cannot both be satisfied. This plan adds the router for only the import/alias/removal needed to make the single template source real. Group 8 retains ownership of all other router changes. The root-engine shims are bounded to the new v2 slippage contract, fill-value costs, disabling missing stop/target thresholds, and refusing to silently convert unavailable charges to zero; Group 5 replaces execution semantics. The optimizer change preserves None as the only disabled stop/target value under schema v2. The runtime fix supplies already-known entry/exit timestamps to the strict charge adapter; no runtime behavior beyond eliminating wall-clock fallback changes here. The startup gate is opt-in via configuration and exists only to refuse unverified reference data when strict mode is enabled. The additional margin adapter preserves current financial-module imports while keeping that module a re-export shim. Group 1 owns only field registrations in `condition_registry.py`; Group 2 later owns operator logic there. |
| 2 — Indicators and conditions | `backend/app/indicators/engine.py`, `registry.py`, `__init__.py`; operator logic in `backend/app/strategies/condition_registry.py`; new `backend/app/strategies/conditions/{tree,operands,evaluator,validation}.py`; tests in `backend/tests/` and `backend/tests/golden/`; **minimal `ConditionNode` fields in `backend/app/strategies/canonical_schema.py` for operator tolerance and strict/non-strict semantics** | Build a drop-in condition package without editing the root engine; Group 5 replaces its old methods. Group 1 owns the canonical model, but Group 2 needs typed `strict`, `rel_tol`, and `abs_tol` fields so the new registered operators can be represented under `extra="forbid"`; no other schema edits. Expose `register_condition_validator` for the schema loader; canonical schema does not currently import the condition package, so do not edit it for hook wiring. No `tests/golden/` exists; create under backend test root. TradingView CSV remains owner-supplied and explicitly skipped only when absent. D03, D04, D15, D24, D26, D27, D30, and D31 remain partial until Group 5 migrates the legacy engine consumers and Group 8 wires save-time validation; the new package tests prove the replacement APIs, not their not-yet-migrated consumers. |
| 3 — Pricing, margin, and risk | `backend/app/execution/paper_pricing.py`; `backend/app/risk/{margin_calculator,risk_calculator,risk_guard,models,__init__}.py`; new `backend/app/execution/order_matching.py`, `backend/app/risk/data/margin_params.json`; `backend/tests/` | Replace static/fallback parameters with unverified data records and strict errors. Runtime wiring is reserved for Group 7. User chose to defer the `paper_execution.py` caller migration: `RiskLimitsConfig` is now frozen and `RiskGuard.evaluate_order` requires `daily_unrealized_pnl`, while the existing caller mutates limits and omits that argument. Preserve the Group 3 prohibition on editing that file; Group 7 must pass instance-scoped immutable limits and realized/unrealized P&L without mutating guard state. Full-suite Group 3 acceptance remains pending until that integration lands. |
| 4 — Analytics | New `backend/app/analytics/{performance,equity,trades,calendar_stats,robustness,report,schema}.py`; new `backend/tests/test_analytics.py`; minimal expected-value update in `backend/tests/test_financial_calculations.py` for the required sample-standard-deviation Sharpe formula; `backend/app/backtest/financial.py` compatibility export was created in Group 1 and is not owned here except for the planned analytics rewrite/re-export | Pure API only; engine/API callers migrate in Groups 5 and 8. The existing financial compatibility test must change its old population-standard-deviation expectation to match the explicit Group 4 `ddof=1` contract. |
| 5 — Unified engine | New `backend/app/engine/` core/state/position/rules/broker/sizing/settlement/diagnostics/version modules; root `algoverse_unified_engine.py`; `backend/app/market_data/upstox_derivatives.py`; focused backend tests | Existing root engine is the Algoverse implementation and public facade target. `backend/app/backtest/engine.py` remains the Pine backtester, not the new unified engine. Preserve root imports until API/runtime consumers are migrated. |
| 6 — Advanced rules | New `backend/app/engine/rules/advanced/`, `backend/app/engine/selectors/`, `backend/app/market/greeks.py`; additive keys only in `canonical_schema.py` and Group 5 rule registry; backend tests | No Group 5 core edits. If hooks are insufficient, record a blocked feature rather than crossing ownership. |
| 7 — Paper runtime/API | `backend/app/execution/{strategy_runtime,paper_execution}.py`; `backend/app/api/strategies.py`; new `backend/app/execution/{alerts,audit,eod}.py`; new SQLAlchemy table modules/revisions; backend tests; `docs/COMPLIANCE_CHECKLIST.md` | Keep strategy router distinct from `api/backtest.py`. Use Group 3 call signatures and Group 5 `step()` once those handoffs exist. Specifically remove direct assignments to frozen `RiskLimitsConfig` fields, provide `daily_unrealized_pnl` and real capital/price/open-position/quote inputs to `RiskGuard.evaluate_order`, and verify paper execution's integration tests before closing Group 3/7 gates. |
| 8 — Router/data/PDF/frontend | `backend/app/api/backtest.py`; `backend/app/market_data/{candle_archives,metadata_snapshots,upstox_history,upstox_paginated,live_candles}.py`; `frontend/src/utils/strategyReport.ts`; frontend result types in `frontend/src/types/index.ts`; related frontend tests and backend tests | The PDF implementation is `strategyReport.ts`; no separate PDF module exists. Template literal removal belongs here to avoid Group 1/router ownership conflict. Use analytics and engine packages without editing their files. |
| 9 — Verification/hardening | `backend/tests/golden/`, `parity/`, `property/`, `perf/`; `backend/scripts/audit_forbidden_patterns.py`; CI configuration; `docs/ARCHITECTURE.md`, `docs/RUNBOOK.md`, `docs/OPEN_ITEMS.md`, `docs/agent/FINAL_REPORT.md` | No CI workflow exists; add it only after the actual test/static commands are reproducible. Tests live under `backend/tests`, not root `tests`. Production edits are allowed only with a failing regression test. |

## Defect-to-group and single proving-test ownership

Every confirmed defect is assigned once below. The named test is the planned
regression proving that defect; use the ID in the test name or docstring. Existing
tests may be extended, but do not assign one defect to multiple groups.

| Defect | Group | Single proving test |
|---|---:|---|
| D01 | 8 | `backend/tests/test_backtest_analytics.py::test_D01_undefined_sharpe_is_null` |
| D02 | 4 | `backend/tests/test_analytics.py::test_D02_drawdown_uses_time_local_peak` |
| D03 | 2 | `backend/tests/test_group2_conditions.py::test_D03_windowed_cross_below_compares_the_current_right_operand` |
| D04 | 2 | `backend/tests/test_group2_conditions.py::test_D04_time_and_day_operands_are_typed_and_use_index_timezone` |
| D05 | 5 | `backend/tests/test_engine_lifecycle.py::test_D05_daily_loss_sign_is_normalized` |
| D08 | 5 | `backend/tests/test_engine_lifecycle.py::test_D08_buy_put_underlying_stop_is_inverted` |
| D10 | 3 | `backend/tests/test_paper_execution_task2.py::test_D10_backtest_and_paper_slippage_units_match` |
| D11 | 1 | `backend/tests/test_group1_foundation.py::test_D11_slippage_applies_to_both_fills` |
| D12 | 1 | `backend/tests/test_financial_calculations.py::test_D12_engine_does_not_turn_unconfigured_charges_into_zero` |
| D13 | 7 | `backend/tests/test_strategy_runtime.py::test_D13_absent_stops_are_disabled` |
| D14 | 4 | `backend/tests/test_analytics.py::test_D14_undefined_metrics_and_calendar_keys` |
| D15 | 2 | `backend/tests/test_indicator_engine.py::test_D15_rsi_legacy_alias_matches_wilder_output` |
| D17 | 5 | `backend/tests/test_engine_lifecycle.py::test_D17_intrabar_stop_gap_and_priority` |
| D18 | 5 | `backend/tests/test_upstox_derivative_expiries.py::test_D18_candle_index_is_open_time_not_inferred` |
| D19 | 5 | `backend/tests/test_upstox_derivative_expiries.py::test_D19_synthetic_fallback_is_flagged_and_session_safe` |
| D21 | 5 | `backend/tests/test_engine_lifecycle.py::test_D21_expiry_settlement_does_not_abort` |
| D22 | 5 | `backend/tests/test_engine_lifecycle.py::test_D22_point_in_time_contract_metadata` |
| D23 | 1 | `backend/tests/test_group1_foundation.py::test_D23_calendar_adjusts_holiday_expiry_and_uses_special_session` |
| D24 | 2 | `backend/tests/test_group2_conditions.py::test_D24_legacy_lists_use_standard_precedence_and_warn_with_ids` |
| D26 | 2 | `backend/tests/test_indicator_engine.py::test_group2_ichimoku_cloud_is_forward_displaced_and_chikou_is_rejected` |
| D27 | 2 | `backend/tests/test_group2_conditions.py::test_D27_equality_tolerance_and_missing_between_bound` |
| D30 | 2 | `backend/tests/test_group2_conditions.py::test_D30_ambiguous_bare_indicator_alias_is_rejected_with_candidates` |
| D31 | 2 | `backend/tests/test_group2_conditions.py::test_D31_condition_cache_is_frame_fingerprint_scoped` |
| D40 | 3 | `backend/tests/test_group3_risk_pricing.py::test_D40_risk_guard_rejects_missing_price_and_combines_unrealized_loss` |
| D41 | 3 | `backend/tests/test_group3_risk_pricing.py::test_D41_guard_registry_isolated_limits_and_bounded_audit` |
| D43 | 7 | `backend/tests/test_strategy_runtime.py::test_D43_guard_receives_open_positions_and_quote_context` |
| D44 | 3 | `backend/tests/test_group3_risk_pricing.py::test_D44_exact_payoff_reports_unbounded_short_straddle_and_defined_condor` |
| D45 | 3 | `backend/tests/test_group3_risk_pricing.py::test_D45_market_fill_walks_depth_and_keeps_partial_remainder` |
| D46 | 1 | `backend/tests/test_group1_foundation.py::test_D46_only_actual_quote_provenance_is_accepted` |
| D47 | 7 | `backend/tests/test_paper_execution_task2.py::test_D47_unwind_requires_executable_quote` |
| D48 | 1 | `backend/tests/test_group1_foundation.py::test_D48_charge_adapters_agree_for_fifty_deterministic_fills` |
| D50 | 4 | `backend/tests/test_analytics.py::test_D50_daily_mtm_sharpe_and_drawdown_basis` |
| D60 | 7 | `backend/tests/test_strategy_runtime.py::test_D60_tick_storm_does_not_reload_history` |
| D63 | 7 | `backend/tests/test_strategy_runtime.py::test_D63_exit_reason_maps_by_enum` |
| D64 | 7 | `backend/tests/test_strategy_runtime.py::test_D64_missing_price_source_is_not_theoretical` |
| D70 | 8 | `frontend/src/utils/strategyReport.test.ts::test_D70_entry_and_exit_markers_use_distinct_times` |
| D71 | 8 | `frontend/src/utils/strategyReport.test.ts::test_D71_empty_metrics_show_no_fabricated_values` |
| D72 | 8 | `frontend/src/utils/strategyReport.test.ts::test_D72_report_uses_explicit_equity_and_margin_inputs` |
| D73 | 8 | `backend/tests/test_backtest_analytics.py::test_D73_router_uses_shared_templates_and_ist_dates` |
| D81 | 1 | `backend/tests/test_canonical_strategy_contract.py::test_D81_v1_migration_normalizes_exits_reentry_slippage_and_daily_loss` |
| D100 | 3 | `backend/tests/test_group3_risk_pricing.py::test_D100_running_max_drawdown_and_trade_risk_unbounded_are_none` |
| D101 | 1 | `backend/tests/test_group1_foundation.py::test_D101_charge_adapters_reject_missing_or_invalid_dates` |
| D102 | 7 | `backend/tests/test_paper_execution_task2.py::test_D102_partial_exit_does_not_recharge_entry_costs` |
| D103 | 5 | `backend/tests/test_upstox_derivative_expiries.py::test_D103_shared_expiry_cache_is_bounded` |

Partial findings D06, D07, D09, D16, D20, D25, D28, D32, D42, D49, D61, D62,
D65, D66, and D80 must be resolved/reclassified by their owning group's
acceptance tests. D29 is already fixed at baseline and must remain covered by
the indicator-registry tests.

## Group execution checklist

For each group: reread the spec and prior handoff; write the assigned failing
tests first; modify only owned files; run focused tests followed by the required
backend/frontend/static checks; write `docs/handoff/GROUP_N.md`; update defect
statuses/progress; commit with `group N: <title>` and the required co-author
trailer. Do not mark a group complete until its acceptance criteria are evidenced.
