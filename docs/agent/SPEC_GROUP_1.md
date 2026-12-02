PROMPT 1: Foundation (contracts, config, calendar, costs, slippage)
GROUP 1 of 9: FOUNDATION. Other groups build on this, so get the interfaces exactly right and document them.

OWNS (create/modify only these):
- canonical_schema (backend/app/strategies/canonical_schema.py) and condition_registry's STRATEGY/CASE/LEG FIELD registrations only (not operator logic; Group 2 owns that)
- backend/app/strategies/algoverse_templates.py (+ migrate ALGOVERSE_TEMPLATES list out of the backtest router into it as data; do not edit the router file itself)
- backend/app/models/enums.py (+ Alembic migration if enums are DB-backed)
- NEW backend/app/market/calendar.py, backend/app/market/data/*.json
- NEW backend/app/costs/ package (charges.py, adapters, profile JSONs location stays as today)
- NEW backend/app/execution/slippage.py
- backend/app/backtest/financial.py -> becomes a thin compatibility shim ONLY (re-exports); its performance_metrics moves verbatim to NEW backend/app/analytics/performance.py (Group 4 will rewrite it; just relocate and keep a re-export)
- backend/app/execution/upstox_charge_calculator.py and backend/app/risk/charge_calculator.py -> thin adapters delegating to costs/charges.py (keep public signatures)

TASKS

1.1 Canonical strategy schema v2 + migrator (v1 -> v2, idempotent, returns warnings list)
 Register every field the engine and runtime read, with types/ranges:
  - strategy: exit_rules, position_sizing, reentry_policy, risk_management, features, slippage (SlippageModel config, see 1.6), pricing_mode, fill_timing, transaction_costs, margin_model, strategy_metadata, schema_version, engine_version
  - exit_rules: underlying_sl_pts, underlying_tp_pts, premium_sl_pts, premium_tp_pts, reward_to_risk, max_holding_candles, square_off_time, fixed_trailing_stop{activation_points, step_points, break_even_offset_points}. Migrator maps legacy stop_loss_points/take_profit_points to underlying_* for non-derivative strategies and premium_* for strategies with option legs, and emits a warning naming the mapping.
  - position_sizing: mode in {fixed_lots, pct_capital, risk_based}, lots, pct, risk_per_trade_pct, direction in {BOTH, LONG_ONLY, SHORT_ONLY}
  - reentry_policy canonical {enabled, max_reentries, cooldown_candles, trigger in {on_sl, on_target, on_any, none}}. Migrator maps legacy features.re_entry / max_re_entries / re_entry_trigger / breathing_space_candles into it. Remove any engine-side reading of features.* for re-entry (Group 5 will read only reentry_policy).
  - case: case_id, name, priority, entry_when, exit_when, legs, sl_type/stop_loss_pct/stop_loss_pts, tp_type/take_profit_pct/take_profit_pts
  - leg: leg_id, segment, action, expiry, strike_selection, strike_selector (structured), option_type, lots, sl_type/stop_loss_pct/stop_loss_pts, tp_type/take_profit_pct/take_profit_pts
 Rules:
  - Unknown keys at any level => validation error listing JSON paths (strict). Provide `allow_extra=False` default.
  - daily_max_profit and daily_max_loss are POSITIVE magnitudes. Negative input is converted with a warning. None = disabled.
  - Remove implicit defaults for stop loss / target: transaction_sl_pct and transaction_tp_pct default to None (disabled). 0 is invalid for a pct/pts stop (must be >0 or None).
  - pricing_mode enum: historical, historical_with_synthetic_fallback (backtest only), live_quotes (paper/live only). Remove "theoretical" and the const "historical". Reject combinations (e.g. synthetic fallback in paper/live) with a clear error.
  - fill_timing enum: next_open (DEFAULT), same_close, with latency_seconds (default 0).
  - Return `execution_ready` plus structured issues [{path, code, message, severity}].
 Update every template in algoverse_templates.py (move the 5 router templates there) to v2 and add a test that validates every template as execution_ready with zero errors.

1.2 Exit reason enum
 Engine-level ExitReason enum: SIGNAL, STOP_LOSS, TAKE_PROFIT, TRAILING_SL, MOVE_TO_COST, LEG_STOP_LOSS, LEG_TAKE_PROFIT, DAILY_LOSS, DAILY_PROFIT, TIME_EXIT, MAX_HOLDING, EXPIRY_SETTLEMENT, MANUAL, RISK_LIMIT, EMERGENCY_UNWIND, BACKTEST_END. Provide display_label() and a total mapping to the DB ExitReasonEnum (add missing DB members + migration). Delete reliance on substring matching: provide `to_db_exit_reason(ExitReason)`.

1.3 Provenance helper
 One module-level function `is_actual_quote_provenance(value)` accepting ONLY actual-market provenance (ACTUAL_UPSTOX_QUOTE, ACTUAL_BID_ASK, ACTUAL_LTP_ESTIMATE). CONFIGURED_MODEL, THEORETICAL, HISTORICAL_OHLC_ESTIMATE, UNAVAILABLE must return False. Export it for later groups.

1.4 Market calendar (backend/app/market/calendar.py + data files)
 - Holidays: data/nse_holidays_<year>.json (+ BSE), including special/Muhurat sessions with their own open/close. Loader validates schema and needs_verification.
 - API: is_trading_day(date, exchange), session_hours(date, exchange) -> (open, close) or None, next_trading_day, previous_trading_day, is_market_open(ts, exchange).
 - Expiry rules: data/expiry_rules.json effective-dated per underlying {weekly_weekday, monthly_rule, effective_from, effective_to, source, needs_verification}; function expiries(underlying, start, end) applying holiday adjustment (previous trading day). The calendar is a VALIDATOR/FALLBACK; provider-listed contracts remain authoritative. Provide `cross_check(provider_expiries, calendar_expiries)` returning discrepancies.
 - Lot sizes: data/lot_sizes.json effective-dated per underlying with lookup lot_size(underlying, as_of). Strike steps likewise. The engine must be able to ask for point-in-time values; static LOT_SIZES/STRIKE_STEPS tables are to be deleted by Group 5, so provide complete replacement APIs.
 - Ship the data files with REAL structure but every record needs_verification=true and a source field naming where the owner must verify (exchange circular / Upstox instrument master). Do not invent numbers: where you do not know a value, leave the record out and make the loader raise DataUnavailableError for that date.

1.5 Single charge engine (backend/app/costs/charges.py)
 - Move the implementation of calculate_published_charges here (same behavior), keep financial.py re-export.
 - GST base must come from the profile JSON (list of components included in the GST base), not code. Add a test with a hand-computed intraday option trade for each segment (equity intraday, equity delivery, options, futures), arithmetic shown.
 - Charges are computed on FILL value (slippage-adjusted), not market price. Provide `calculate_round_trip(legs)` where each leg carries its own entry_date/exit_date and exit fill.
 - Never return total=0.0 with cost_basis=UNCONFIGURED silently: raise ChargeConfigurationError unless caller passes allow_unconfigured=True, in which case the result includes warnings and cost_basis="UNCONFIGURED".
 - Adapters (upstox_charge_calculator, risk charge_calculator) delegate to this and must produce identical totals; add a cross-adapter equality test over 50 random trades.

1.6 Slippage / spread model (backend/app/execution/slippage.py)
 SlippageModel config: mode in {fixed_points, percent, spread_based}, value, min_tick (0.05), spread_k (fraction of premium), floor_points, per_side=True. Function apply_slippage(side, reference_price, quote=None, model) -> fill_price rounded to tick toward the adverse direction. Units documented: fixed_points = rupees per unit per side. Legacy numeric `slippage` migrates to fixed_points. Provide `slippage_cost(entry_fill, exit_fill, market_entry, market_exit, qty)` that accounts for BOTH sides.

ACCEPTANCE CRITERIA
 [ ] Every v1 template and the 5 router templates migrate to v2 and validate.
 [ ] Unknown config key anywhere => error with JSON path.
 [ ] Negative daily_max_loss accepted-with-warning and stored positive; None disables.
 [ ] No numeric default for SL/TP exists anywhere in schema.
 [ ] is_actual_quote_provenance("CONFIGURED_MODEL") is False.
 [ ] Charge totals equal across all three entry points (financial shim, upstox adapter, risk adapter) for 50 random trades.
 [ ] Calendar returns previous trading day for an expiry on a holiday (test with a fixture holiday file).
 [ ] Alembic upgrade+downgrade tested.
 [ ] Full suite green; ruff/mypy clean.
Write docs/handoff/GROUP_1.md with all public function signatures, config keys (with defaults), and the list of data files the owner must verify.
