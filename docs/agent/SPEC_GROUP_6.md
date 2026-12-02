PROMPT 6: Advanced strategy rules (additive only)
GROUP 6 of 9: ADVANCED RULES. Additive only: create new files and register them; do NOT modify engine/core.py, state.py or any Group 5 file except the rule registry list and the schema registrations noted below. Read GROUP_5.md (plugin API).

OWNS: NEW backend/app/engine/rules/advanced/*.py, NEW backend/app/engine/selectors/*.py, NEW backend/app/market/greeks.py; plus registrations in canonical_schema for the new config keys (schema owner file; add only these keys); plus registry entries.

If the plugin API in GROUP_5.md cannot support something below WITHOUT editing core files, stop and document exactly which hook is missing in docs/handoff/GROUP_6.md, implement everything else, and mark that rule "blocked".

FEATURES (each = one rule/selector file + schema keys + tests with hand-calculated numbers)
 6.1 Move SL to cost on remaining legs when a leg exits (leg_actions.move_sl_to_cost_on_leg_exit).
 6.2 Re-execute: after a leg hits SL or TP, re-enter the same leg up to N times with configurable trigger (on_sl/on_tp), same strike or re-resolved ATM; distinct from re-entry (which is case-level).
 6.3 Lock-and-trail: when profit reaches X, lock Y; then trail every step.
 6.4 Wait-and-trade: entry leg price must move +/- N% or points from signal price before filling (per leg), with a timeout in candles.
 6.5 Simple momentum entry: enter only if leg premium moved by threshold within the entry candle (uses option OHLC).
 6.6 Opening-range filter and time filters as entry gates (no look-ahead: range available only after it completes).
 6.7 Portfolio-level combined SL/TP across cases running simultaneously (allow max_open_cases config; core must already support it, else mark blocked).
 6.8 Strike selectors: PREMIUM_NEAREST/RANGE already exist in provider; add structured selector kinds DELTA_TARGET (requires market/greeks.py: Black-Scholes delta with an IV solved from the actual option price via bracketed root-finding with bounds and failure -> raise), DISTANCE_POINTS/PERCENT_UNDERLYING stay in provider. Delta selection is allowed only when actual option prices exist; with synthetic pricing it must raise with a clear message (no circular fabricated delta).
 6.9 Greeks module: price, IV solver (Brent), delta/gamma/theta/vega with dividend yield 0 and configurable r from config (default sourced from config, not hardcoded in code); unit tests against known textbook values (state values and source in comments).
 6.10 Ratio/spread lot-lock: legs may declare lot_ratio; sizing multiplies consistently, validated at schema time.

ACCEPTANCE
 [ ] Each feature has >=3 tests (normal, boundary, interaction with trailing/daily limits). [ ] No edits to Group 5 core files (git diff proof included in report). [ ] Schema rejects invalid combinations (e.g. delta selector with synthetic pricing). [ ] Suite green; ruff/mypy clean.
Write docs/handoff/GROUP_6.md.
