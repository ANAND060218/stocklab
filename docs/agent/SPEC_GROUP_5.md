PROMPT 5: Unified engine core
GROUP 5 of 9: UNIFIED ENGINE. This is the central rewrite. Read GROUP_1..4 handoffs and the full current algoverse_unified_engine.py, upstox_derivatives.py, and the engine-facing parts of strategy_runtime.py (read only).

OWNS:
- NEW package backend/app/engine/: core.py, state.py, position.py, rules/__init__.py (rule pipeline) + rules/base.py + built-in rules, brokers/base.py, brokers/backtest.py, sizing.py, settlement.py, diagnostics.py, version.py
- algoverse_unified_engine.py -> reduced to a compatibility facade exporting AlgoverseEngine, PreparedSignalReplay, condition_uses_volume_data with identical public signatures (run(), prepare_signal_replay())
- backend/app/market_data/upstox_derivatives.py (synthetic-fallback policy, expiry settlement support, lot sizes from contracts only, timestamp convention)
- Delete LOT_SIZES/STRIKE_STEPS tables and bs_option_price strike helpers from the facade; if still needed for the explicitly-labeled synthetic path, move them into engine/synthetic.py and use calendar lot sizes.

GOAL: ONE code path for position lifecycle used by backtest (historical candles), paper (live quotes) and any future live broker. Differences live only in the Broker implementation and the Market data provider.

ARCHITECTURE
 - Strategy config (v2, Group 1) -> compiled StrategyPlan.
 - core.run_bars(plan, frame, market, broker, state) event loop. Each bar, in this exact order:
    1. Roll day/session counters (calendar-aware).
    2. Mark every open leg using that bar's OPTION OHLC (backtest) or quote (paper); update per-leg and per-position path stats (MAE/MFE).
    3. Intrabar rule pass (rules/): per-leg SL/TP, position SL/TP, trailing SL, move-SL-to-cost, premium_/underlying_ point exits, fixed trailing stop, max holding, square-off time, daily loss/profit (using realized + unrealized, positive magnitudes), expiry settlement. If SL and TP are both touched within one bar, SL wins (pessimistic) unless a finer-timeframe resolver is supplied. Fill price = trigger level adjusted by slippage; if the bar OPENS beyond the trigger (gap), fill at the open.
    4. Condition exits evaluated on the bar CLOSE (using Group 2 masks), executed per fill_timing: next_open (default; fill at next bar's open) or same_close.
    5. Entries: per case priority, direction filter, daily transaction cap, reentry_policy (enabled, max_reentries, trigger, cooldown_candles), cooldown, no same-bar exit-then-entry unless config allows, margin check via Group 3 MarginEstimator (reject with logged reason if not deployable), position sizing (fixed_lots | pct_capital | risk_based) in sizing.py.
    6. Emit marks (timestamp, realized_cum, unrealized) for Group 4 equity.
 - Position/leg dataclasses in state.py are versioned and JSON-serializable (state_version field); the paper runtime persists and resumes them. They include: legs (qty, entry market/fill, provenance, instrument_key, expiry, lot_size), peak_pnl, cost_protected, trailing state, partial exits, realized_partial_pnl (gross, slippage, charges), reentry counters, per-leg manual controls hooks (Group 7 populates), mae/mfe.
 - Rules are plugins: class Rule(Protocol) { name; priority; evaluate(ctx) -> list[Action] }. Core registers built-in rules; Group 6 only ADDS rule files and registry entries.
 - Direction semantics: underlying-point exits for a long PE are inverted (a long PE is short the underlying). Implement via position "underlying_direction" derived from option type and action; test every combination (BUY/SELL x CE/PE).
 - Costs: for every leg, entry and exit charges via Group 1 calculate_round_trip using each leg's OWN exit date and FILL prices; slippage via SlippageModel on both sides; net = gross - slippage - charges; no silent excepts; a charge failure raises unless config allows unconfigured (then cost_basis="UNCONFIGURED" flows to results).
 - Synthetic pricing policy (backtest only, pricing_mode=historical_with_synthetic_fallback): (a) first forward-fill the last real traded price within the same session for missing bars (flag `stale_filled`); (b) only if no real price exists in the session, use Black-Scholes where implied volatility is solved from the last real price of that contract (carry that IV forward) or, if none, from realized-vol per the existing documented model; (c) every trade carries has_synthetic_legs and synthetic_bar_fraction; (d) config option exclude_synthetic_trades (default False) and analytics receive the fraction.
 - Expiry/settlement: positions held to expiry settle at intrinsic value from the underlying close on expiry day (settlement.py), with the exercise/settlement charges from the cost profile if the profile defines them (else flagged). The run must NOT abort when a contract has no candle after expiry. Square-off before expiry is a normal rule. Add `skip_expiry_day_entries` config (default False).
 - Lot sizes from resolved contracts (derivative path) or calendar lot_size(underlying, date) (synthetic path); strike selection on synthetic path must pick strikes from a step table that matches listed strikes by distance (calendar strike step provider); never produce a strike that does not exist: if unknown, raise.
 - Timestamp convention: frame index = candle OPEN time. Entries/exits are time-stamped with the decision candle close time AND fill time explicitly (fields signal_time, fill_time). Option candles resampled with label=left; remove the "underlying_has_candle_start" guessing from upstox_derivatives and instead call Group 2 normalize_candle_index at the provider boundary.
 - Live stepping API: engine.step(state, new_bar, quotes, now) -> StepResult{actions, state, fills_requested}, used by the paper runtime so live and backtest share rules. Remove _run_live_position's duplicated logic; its manual controls/partial exits move into rules (Group 7 will drive them through state).
 - Diagnostics: per-case condition match counts computed ONCE per run from the cached masks (no re-running the condition loop); the "isolation tests" logic becomes generic: progressive AND of leaf subsets, no hardcoded EMA/Supertrend/RSI/VWAP names.
 - Output contract: trades (with signal_time, fill_time, exit_reason as ExitReason.value + label, per-leg fills with provenance, gross/slippage/charges/net, mae/mfe, has_synthetic_legs), per-bar marks, entry_rejections (with reasons), provenance/data-quality block, engine_version, config_hash, then pass into Group 4 build_analytics_report for the analytics block (replace _compile_analytics; keep old key names as aliases for the frontend, with None for undefined values).
 - Remove: hardcoded risk_per_trade, consumed_credits, fabricated dd_days, the RSI ewm override (use Group 2 aliases), Thursday-expiry hardcode, default 25%/50% SL/TP, compute_supertrend dead code, "iron condor in name or >=4 legs" heuristic (replace with an explicit common-expiry validation for baskets flagged `same_expiry_required`, default True for multi-leg option cases).
 - Determinism: given identical inputs the output (including ordering) must be byte-identical; add a test that runs twice and compares JSON.

TESTS (write first; use tiny synthetic frames and a fake option data provider with scripted OHLC)
 1. Single long CE hits TP intrabar -> fill at TP level, gap-open case fills at open.
 2. SL and TP both in one bar -> SL wins.
 3. Short straddle, one leg SL, other leg continues (and later, move-SL-to-cost is Group 6; here assert independent leg exits).
 4. Trailing SL / move-to-cost activation math with exact numbers.
 5. Daily max loss using realized+unrealized, positive magnitude; both old sign conventions normalize identically.
 6. Re-entry: max_reentries, cooldown, trigger on_sl only.
 7. BUY PE with underlying_sl_pts: inverted direction correct.
 8. next_open vs same_close fills differ as specified.
 9. Position held through expiry settles intrinsic; run does not abort.
 10. Missing option candle: forward-fill then IV-carry; trade flagged.
 11. Costs: both-side slippage + charges reconcile exactly to hand calc.
 12. Margin rejection for under-capitalized short straddle logged in entry_rejections.
 13. Backtest vs step() parity: replaying the same bars through step() produces the same trades as run_bars().
 14. Determinism (double run).

ACCEPTANCE
 [ ] Exactly one implementation of SL/TP/trail/cost/re-entry/daily-limit logic. [ ] No code path reads features.re_entry. [ ] No default SL/TP. [ ] No silent except in engine/ or derivatives file. [ ] All 14 tests pass; facade imports unchanged for external callers. [ ] Full suite green; ruff/mypy clean.
Write docs/handoff/GROUP_5.md: state schema, rule plugin API (how Group 6 adds rules), step() contract for the runtime, output contract, list of removed behaviors.
