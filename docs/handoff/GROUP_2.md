# Group 2 handoff — Indicators and conditions

## Status

The Group 2 indicator and condition libraries are implemented. Their focused
suite passes. Group 2 deliberately did not edit `algoverse_unified_engine.py`;
the old engine's condition methods and RSI override therefore remain in place
until Group 5 replaces those callers. Save-time wiring for the validation hook
remains with Group 8. The defect register marks those global behaviors
`PARTIAL` rather than claiming that an unwired replacement API fixed every
existing caller.

The TradingView reference CSV was not supplied. Its test is skipped with
`provide tradingview export`; no reference values were fabricated.

## Interfaces

### Condition tree and operands

`backend.app.strategies.conditions` exports:

```python
legacy_conditions_to_tree(conditions) -> tuple[dict, list[str]]
resolve_operand(name, *, available_columns,
                indicator_config=None, operand_type=None) -> ResolvedOperand
validate_conditions(cases, available_columns, *,
                    indicator_config=None) -> list[dict[str, Any]]
register_condition_validator(validator) -> None
registered_condition_validator() -> validator | None
condition_uses_volume_data(condition, indicator_config=None) -> bool
```

`legacy_conditions_to_tree` converts legacy flat joins using AND-before-OR
precedence and warns with condition IDs when that differs from old
left-to-right grouping. Canonical groups use `AND`, `OR`, or `NOT` with
`children`; nesting is limited to eight levels.

Operands resolve by exact typed names. Supported kinds are candle fields and
previous-candle variants, derived OHLC fields, configured indicator outputs,
finite numeric values, timezone-aware time/day fields, and registered price
levels. Unresolved names produce a closest-match issue. Ambiguous bare aliases
raise `AmbiguousAliasError` with candidate columns. Chikou columns, including
derived columns such as Chikou Slope, are rejected as lookahead.

### Vectorized evaluation

```python
evaluator = ConditionEvaluator(
    conditions, indicator_config=None, available_columns=None
)
result = evaluator.evaluate(frame, volume_available=None)
last_value = evaluator.evaluate_at(index)
```

`ConditionEvaluation.values` is an `int8` array: `1=True`, `0=False`,
`-1=Unknown`. `unknown_mask` exposes Unknown entries. For legacy combination
semantics, Unknown is ignored as an identity: an all-Unknown logical group
evaluates as true; a known false still makes AND false and a known true makes
OR true. `mask` applies this behavior by treating Unknown as not-false.
Standalone volume-dependent leaves preserve Unknown rather than fabricating a
numeric value.

Leaves are vectorized over the frame. Crossovers use current and previous
values, including the current RHS for windowed CROSSES_BELOW; current NaNs
remain false even when a prior crossover is inside the lookback window.
`evaluate_at` slices only the maximum required lookback/offset context. Results
are cached by condition/config digest, frame fingerprint, and volume
availability in a bounded, lock-protected cache.

Validation issues have `path`, `code`, `message`, and `severity`. The registry
supports equality tolerance (`rel_tol=1e-9`, `abs_tol=1e-6` by default),
BETWEEN/OUTSIDE upper bounds, strict-by-default RISING/FALLING, cross operators,
and boolean `IS_TRUE`/`IS_FALSE`. Futures-based VWAP comparisons against
non-futures operands produce a warning. The schema hook is intentionally
exposed but not registered by canonical schema yet; downstream schema/API
wiring is pending.

### Indicators and candle indexes

`calculate_indicator_series(frame, settings, include_defaults=True)` remains
the calculation entrypoint. `IndicatorCalculator(settings).update(frame)`
supports append updates and historical correction recovery. Recursive
EMA/RMA, RSI, ATR, and MACD state advances from prior values; rolling indicators
use a bounded warmup tail. Corrections to prior bars trigger a full
recalculation. Tests compare incremental results with full recomputation.

The engine applies forward displacement to Ichimoku Senkou spans, emits Pine
Supertrend direction as the inverse of its native 1=up/-1=down direction, and
uses HLC3 defaults for CCI/MFI. RSI warm-up bars remain NaN. `legacy_aliases()`
returns normalized legacy names mapped to canonical engine output columns.

```python
assert_open_time_index(frame) -> None
normalize_candle_index(frame, *, convention, timeframe=None) -> DataFrame
```

Both helpers require a timezone-aware, strictly increasing, duplicate-free
index. `normalize_candle_index` accepts only `open_time` and `close_time`; a
supported timeframe is required to convert close-time labels. Provider
integration is reserved for Group 8.

## Group 5 / Group 8 integration requirements

- Group 5 must replace the old root-engine condition methods with
  `ConditionEvaluator`, use `legacy_aliases()` for convenience columns, and
  remove the root engine's separate RSI EWM override.
- Group 5 must preserve the new tree precedence, typed operands, crossover
  semantics, cache, and tri-state behavior through its facade.
- Group 8 must register/call `register_condition_validator` at the strategy
  save/load boundary and call `normalize_candle_index` from real providers.
- Do not remove public root-engine imports until all external callers have
  moved; no such root-engine change was made in Group 2.

## Defect status

- D28 is fixed with Pine-direction output and a regression test.
- D29 remains already fixed; CCI/MFI HLC3 defaults are covered by registry
  tests.
- D03, D04, D15, D24, D26, D27, D30, and D31 are partial at this handoff:
  replacement APIs and regression tests exist, but legacy-engine or
  save-time consumers remain to be migrated in Groups 5 and 8.
- The updated `docs/agent/PLAN.md` maps each Group 2 defect to its actual test.

## Validation

| Check | Result |
|---|---|
| Focused Group 2 suite | 94 passed, 1 skipped, 1 warning, 2 subtests passed |
| Full backend suite | 569 passed, 3 failed, 1 skipped, 1 warning, 64 subtests passed (328.04 seconds) |
| Baseline backend failures | Same three recorded in Phase 0; no new full-suite failures |
| Frontend tests | 11 files / 41 tests passed |
| Frontend build / TypeScript | Passed |
| Scoped Ruff | Passed for Group 2 source and tests |
| Scoped mypy | Passed for Group 2 source (`--ignore-missing-imports --follow-imports=skip`) |
| TradingView golden test | Skipped because the owner-provided CSV is absent |

The full backend failures remain:

- `test_reentry_cooldown_starts_on_a_later_candle`
- `OptimizationApiTests.test_no_edge_search_pipeline_has_zero_recommendations_over_20_seeds`
- `OptimizationApiTests.test_validation_estimate_run_and_result_fetch_are_archive_only`

Repository-wide Ruff/mypy limitations and the absence of an ESLint
configuration remain as recorded in `docs/handoff/GROUP_1.md`.
