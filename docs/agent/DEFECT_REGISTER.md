# StockLab defect register

Evidence snippets below are limited to a short source expression (at most five
lines). Statuses describe the current checked-in implementation, not future
acceptance. Seed IDs are preserved. Fresh independent findings start at D100.
`PARTIAL` means some supporting behavior exists, but the specified behavior is
not complete or consistent across callers.

| ID | Status | Evidence (real source location — short snippet) |
|---|---|---|
| D01 | CONFIRMED | `backend/app/api/backtest.py:470` — `sharpe_ratio=1.45 if total_ret_pct > 0 else 0.65` |
| D02 | CONFIRMED | `algoverse_unified_engine.py:3324` — `max_dd / peak_eq` after the loop has left `peak_eq` at the final peak |
| D03 | CONFIRMED | `algoverse_unified_engine.py:800` — windowed below-cross uses `k_curr_l < k_prev_r` |
| D04 | CONFIRMED | `algoverse_unified_engine.py:664,684`; `canonical_schema.py:295` — `"TIME" in lhs_raw.upper()` / `"DAY" in lhs_raw.upper()` |
| D05 | CONFIRMED | `algoverse_unified_engine.py:1111,1289,1765,2106` — a `-1e9` default is interpreted with different sign comparisons in separate paths |
| D06 | PARTIAL | `algoverse_unified_engine.py:1100-1300,1764-2000` — derivative and synthetic paths have separate lifecycle loops; support is not shared |
| D07 | PARTIAL | `canonical_schema.py:242-260`; `api/backtest.py:516-519` — legacy feature flags migrate partially; `re_entry_trigger` is not migrated |
| D08 | CONFIRMED | `algoverse_unified_engine.py:1253-1268` — underlying point-stop direction is derived from BUY/SELL only |
| D09 | PARTIAL | `canonical_schema.py:169-185`; engine `:949-950` — generic `stop_loss_points`/`take_profit_points` remain ambiguous between underlying and premium |
| D10 | CONFIRMED | `algoverse_unified_engine.py:245,3044-3046`; `strategy_runtime.py:2958-2960` — absolute `0.05` and percentage `/100` models coexist |
| D11 | CONFIRMED | `algoverse_unified_engine.py:1342,1372-1373` — raw `entry_premium` and a single `self.slippage * quantity` cost in this close path |
| D12 | CONFIRMED | `algoverse_unified_engine.py:1399-1400` — `except Exception` sets `leg_trans_costs = 0.0` |
| D13 | CONFIRMED | `algoverse_unified_engine.py:1599-1602,2286-2289` — `or ... 25.0` / `or ... 50.0` SL/TP fallbacks |
| D14 | CONFIRMED | `algoverse_unified_engine.py:3280,3308,3324-3325,3352-3359,3371,3392` — fabricated PF/streak fallback, drawdown days, month-only grouping, credits/risk |
| D15 | CONFIRMED | `algoverse_unified_engine.py:512-520` — RSI is recomputed with `ewm(alpha=1/14, adjust=False)` and replaces `rsi_14` |
| D16 | PARTIAL | Engine exit and entry loops are separate per path; entry fills use the decision candle without a canonical `fill_timing` contract (`algoverse_unified_engine.py:1100-2300`) |
| D17 | CONFIRMED | `algoverse_unified_engine.py:1173-1194` — percentage leg exits compare P&L from a scalar premium; point exits are a separate rule |
| D18 | CONFIRMED | `backend/app/market_data/upstox_derivatives.py:1858-1872,2008` — `underlying_has_candle_start` selects index convention/resample label |
| D19 | CONFIRMED | `backend/app/market_data/upstox_derivatives.py:1568-1580,1685-1690` — missing historical bars can be replaced by synthetic BS values in the same series |
| D20 | PARTIAL | `backend/app/risk/margin_calculator.py:129-145` — short margin is an approximate fixed-rate calculation; no unified scenario-payoff estimator is wired to backtest |
| D21 | CONFIRMED | `backend/app/market_data/upstox_derivatives.py:1988-1993` — request range is capped at expiry and fails when it no longer overlaps |
| D22 | CONFIRMED | `algoverse_unified_engine.py:82-111,231-232,1531` — static lot/strike maps and a hardcoded expiry fallback remain |
| D23 | CONFIRMED | `backend/app/market_data/live_candles.py:103-110` — market open is `weekday() < 5` plus session clock |
| D24 | CONFIRMED | `algoverse_unified_engine.py:832-868` — flat condition lists are combined sequentially using each condition's `join` |
| D25 | PARTIAL | `algoverse_unified_engine.py:298,661,703,712` — indicator preparation catches broad errors and unknown operator/reference paths can return `False`; schema catches only validated entrypoints |
| D26 | CONFIRMED | `backend/app/indicators/engine.py:1090-1103` — Senkou values are not displaced and Chikou is emitted as the source series |
| D27 | CONFIRMED | `backend/app/strategies/condition_registry.py:130-136`; `canonical_schema.py:304` — equality has only `rel_tol=1e-3`; runtime reads an upper bound |
| D28 | PARTIAL | `backend/app/indicators/engine.py:386` — `Supertrend Direction` aliases the engine direction; no Pine-direction alias is registered |
| D29 | ALREADY_FIXED | `backend/app/indicators/registry.py:170,191` — CCI and MFI defaults already specify `price_source: HLC3` |
| D30 | CONFIRMED | `canonical_schema.py:279`; `indicators/engine.py:350-386` — aliases are collapsed into a `set`/mapping without an ambiguity error |
| D31 | CONFIRMED | `algoverse_unified_engine.py:877-915,2401-2427` — mask builds by iterating historical rows; diagnostics reevaluate conditions and hardcode indicator categories |
| D32 | PARTIAL | `algoverse_unified_engine.py:164,253-260,2196-2198` — unused duplicate `compute_supertrend` exists; expiry validator is present but is named/limited to iron-condor cases |
| D40 | CONFIRMED | `backend/app/execution/paper_execution.py:227,243,255-256` — default capital `1000000.0` and price `100.0` |
| D41 | CONFIRMED | `backend/app/risk/risk_guard.py:46-48`; `paper_execution.py:209,224-225` — mutable shared limits and unbounded `audit_log` |
| D42 | PARTIAL | `paper_execution.py:215-224`; `strategy_runtime.py:3135-3163` — paper guard receives realized P&L; a separate runtime path checks realized plus unrealized |
| D43 | CONFIRMED | `paper_execution.py:249-257`; `risk_guard.py:255-267` — pre-trade call omits quote/open-position inputs; emergency check is only defined here |
| D44 | CONFIRMED | `backend/app/risk/risk_calculator.py:43-64,139-203` — unbounded outcomes use `-1.0`; payoff is sampled over a finite spot range |
| D45 | CONFIRMED | `backend/app/execution/paper_pricing.py:137-146,295-326,386-403` — age parameter is unused; fills use top level; one-sided LTP fallback and percent slip remain |
| D46 | CONFIRMED | `backend/app/execution/strategy_runtime.py:763-776` — `CONFIGURED_MODEL`, any `ACTUAL_` prefix, and any Upstox text pass as actual quote provenance |
| D47 | CONFIRMED | `backend/app/execution/paper_execution.py:518-530` — unwind uses a price fallback and records zero gross P&L/charges |
| D48 | CONFIRMED | `financial.py:115-263`; `execution/upstox_charge_calculator.py`; `risk/charge_calculator.py` — three independent charge implementations; GST bases/formulas are separately coded |
| D49 | PARTIAL | `financial.py:143-160,222-263`; engine `:3375` — incomplete charge configuration can yield a zero total/UNCONFIGURED basis; profile path otherwise has dated rates |
| D50 | CONFIRMED | `backend/app/backtest/financial.py:527-580` — population variance, fabricated undefined outputs, and `drawdown_basis="mark_to_market_equity"` even for input-interval equity |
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
| D81 | CONFIRMED | `backend/app/api/backtest.py:527-532`; `strategies/algoverse_templates.py:158-162` — a router template stores `daily_max_loss: -15000` |
| D100 | CONFIRMED | **Fresh audit:** `backend/app/risk/risk_calculator.py:223-263` — `max_drawdown_pct` is assigned the current drawdown, not a tracked historical maximum |
| D101 | CONFIRMED | **Fresh audit:** `execution/upstox_charge_calculator.py:49-59`; `risk/charge_calculator.py:34-43` — invalid/omitted dates fall back to wall-clock IST date |
| D102 | CONFIRMED | **Fresh audit:** `backend/app/execution/paper_execution.py:692-701` — each partial close calls round-trip charges for `filled_close_qty`, recharging entry-side costs |
| D103 | CONFIRMED | **Fresh audit:** `backend/app/market_data/upstox_derivatives.py:162,528-565` — class-level expiry cache has no bound/expiry/prune path |

## Counts

- Seed register: **40 CONFIRMED, 15 PARTIAL, 1 ALREADY_FIXED** (56 seed items).
- Independent audit: **4 additional CONFIRMED** (D100–D103).
- Current confirmed total: **44**. No seed item was marked NOT_FOUND or NEEDS_DECISION.

Group and proving-test ownership for every confirmed item is in
`PLAN.md`'s defect-to-test map. Partial/already-fixed findings stay visible and
must be rechecked when their owning group runs.
