PROMPT 2: Indicators and condition evaluation
GROUP 2 of 9: INDICATORS AND CONDITIONS. Read docs/handoff/GROUP_1.md first.

OWNS:
- backend/app/indicators/engine.py, indicators/registry.py (CCI/MFI defaults only), indicators/__init__.py
- backend/app/strategies/condition_registry.py (operator logic)
- NEW backend/app/strategies/conditions/ package: tree.py, operands.py, evaluator.py, validation.py
- The condition-evaluation methods currently inside algoverse_unified_engine.py (_resolve_indicator_val, _eval_condition, _eval_condition_node, _eval_condition_group, _condition_mask, condition_uses_volume_data) MOVE to the new package. Do NOT edit algoverse_unified_engine.py in this group; Group 5 will delete those methods and import the new package. Therefore build the new package to be a drop-in replacement with the same semantics where those semantics were correct.

TASKS

2.1 Typed operands (operands.py)
 Operand kinds: CANDLE_FIELD (open/high/low/close/volume, previous variants, hl2/hlc3/ohlc4), INDICATOR (resolved against calculated columns), NUMBER, TIME_OF_DAY, DAY_OF_WEEK, PRICE_LEVEL (prev-day high/low/close, opening range etc. by explicit registry id). No substring matching ("TIME" in "...", "DAY" in "..."). Resolution happens once at validation time to a column name or constant; unresolved operand = validation error with the closest-match suggestion.
 Ambiguous bare aliases ("RSI", "ATR", "VWAP") that match more than one configured indicator raise AmbiguousAliasError at validation, listing candidates.
 Document and enforce: VWAP computed from futures bases. Comparing futures-based VWAP to a spot-based indicator (EMA, Open, etc.) produces a validation WARNING; Close vs VWAP uses futures close (as today).

2.2 Condition tree with correct precedence (tree.py)
 Canonical form: {"op":"AND"|"OR"|"NOT","children":[...]} and leaf {"lhs","op","rhs_type","rhs_value"|"rhs_indicator","lhs_offset","rhs_offset","lookback"}. Legacy flat list with per-item "join" converts to a tree using standard precedence (AND binds tighter than OR). If the conversion result differs from the old left-to-right evaluation for that list, return a warning naming the condition ids. Support nesting depth up to 8.

2.3 Vectorized evaluator (evaluator.py)
 - Compute each leaf as a numpy boolean mask over the whole frame: crossover = (prev_l <= prev_r) & (l > r); NaN anywhere => False; windowed crossover over `lookback` N bars uses a rolling-any over the SAME comparator, with the CORRECT right-hand operand (the old CROSSES_BELOW window compared against k_prev_r; fix: crosses below uses k_curr_r).
 - Combine masks via the tree. TIME_OF_DAY and DAY_OF_WEEK use the tz-aware index.
 - Provide evaluate_at(i) for live use that only touches the last (max_lookback+2) bars, plus a cache keyed by (condition hash, frame fingerprint). No per-row Python loops over history.
 - Volume-missing semantics preserved: leaves that depend on volume return None-equivalent "unknown" mask; unknown in AND/OR follows the existing documented behavior (ignored). Make it a three-valued mask (True/False/Unknown) internally and document the table.
 - Unknown operator or operand => error at validation, never False at runtime.

2.4 Operator fixes (condition_registry.py)
 - == and != use math.isclose(rel_tol, abs_tol) with abs_tol configurable (default 1e-9 relative and abs_tol 1e-6) so "MACD Histogram == 0" can work; document.
 - BETWEEN/OUTSIDE require rhs_upper_value; validate at save time; at runtime never raise.
 - RISING/FALLING: strict by default, optional non-strict; lookback required >=1.
 - Add operators: CROSSES_ABOVE/BELOW with value rhs (e.g. RSI crosses above 30), IS_TRUE/IS_FALSE for boolean-like indicator columns (Rising/Falling/Bullish/Bearish).

2.5 Indicator engine fixes (engine.py)
 - Ichimoku: apply Senkou A/B forward displacement (shift +displacement) for Direction/cloud comparisons (past-only, safe). Chikou must never be usable in conditions with a negative shift: if referenced by a condition, validation error "look-ahead".
 - Supertrend: keep direction 1=up, -1=down; add a Pine-compatible alias column "<label> Direction (Pine)" = -direction, documented.
 - CCI and MFI default price_source = HLC3 (registry defaults; migrate stored configs that rely on the old default only if they didn't set price_source explicitly).
 - Replace Python loops with numpy-array loops (no .iloc in loops) in supertrend, psar, chandelier, fisher, obv; results must be bit-identical on a regression fixture.
 - Remove silent fallbacks: normalize_indicator_settings errors propagate; no "except Exception -> defaults" anywhere in this package.
 - IndicatorCalculator.update must support incremental append without recomputing full history where mathematically exact (EMA/RMA/SMA/ATR/RSI/MACD); otherwise recompute a safe tail window of `warmup` bars. Provide a test proving incremental == full recompute for last 50 bars.
 - Delete the RSI re-computation override pattern from the world: ensure the legacy convenience columns (rsi, rsi_14, atr, ema9...) are produced by ALIASING the engine's own outputs (provide `legacy_aliases()` in indicators), so Group 5 can drop its ewm override. Early (warm-up) bars must be NaN.
 - Candle index validator: assert_open_time_index(df) raising if index is not tz-aware or not strictly increasing; provide normalize_candle_index(df, convention) for providers (Group 8 will call it).

2.6 Validation entrypoint
 validate_conditions(cases, available_columns) -> list of issues with JSON paths; used by canonical_schema (call it from there only via a hook function the schema owner imports: expose `register_condition_validator` and document that Group 8/the schema loader wires it; if canonical_schema already imports from this package, wire it now in the registrations you own).

TESTS (write first)
 - Hand-computed series (10-20 bars) for SMA/EMA/RMA/RSI/ATR/MACD/Bollinger; Supertrend and ADX on a 30-bar fixture with step-by-step arithmetic.
 - tests/golden/indicators_reference.csv harness: loads TradingView-exported values if the file exists and asserts max abs error < 1e-6 after warm-up; if the file is missing the test is SKIPPED with message "provide tradingview export" (do not fabricate values).
 - Crossover edge cases: equality on prior bar, NaN gaps, lookback window, offsets, CROSSES_BELOW window regression test.
 - Precedence test: A AND B OR C AND D.
 - No look-ahead property test: for random series, indicator value at bar i is unchanged when bars after i are altered.
 - HTF indicators available only after the HTF candle closes.
 - 100k-bar evaluation under 2 seconds on CI hardware for a 10-leaf tree.

ACCEPTANCE CRITERIA
 [ ] No substring operand matching remains. [ ] Ambiguous alias raises. [ ] Precedence correct with warnings for legacy lists. [ ] CROSSES_BELOW window bug has a regression test. [ ] "MACD Histogram == 0" can evaluate True. [ ] BETWEEN without upper => validation error, never runtime exception. [ ] Ichimoku cloud displaced; Chikou in conditions rejected. [ ] Incremental indicator update equals full recompute. [ ] Warm-up bars NaN for RSI. [ ] Suite green; ruff/mypy clean.
Write docs/handoff/GROUP_2.md (new package API, how Group 5 must replace the old methods, alias table, warning/error codes).
