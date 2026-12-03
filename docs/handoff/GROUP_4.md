# Group 4 handoff — Analytics

## Status

The pure analytics package is implemented. Its focused regressions and scoped
Ruff/mypy checks pass. The full backend acceptance gate remains blocked by the
same three Phase 0 failures and the 11 Group 3 paper-runtime integration
failures assigned to Group 7; this group introduces no additional backend
failures. The frontend suite and production build pass.

## Public interfaces

`backend.app.analytics` exports:

```python
build_mtm_equity(initial_capital, marks, *, trading_days=None) -> EquityCurve
drawdown_series(equity) -> DrawdownReport
daily_performance_metrics(daily_equity, *, risk_free_rate=0.0,
                          trading_days_per_year=252) -> dict[str, Any]
calculate_trade_stats(trades, *, total_period_seconds=None) -> dict[str, Any]
trade_mae_mfe(price_path, *, risk_per_trade=None) -> dict[str, float | None]
mae_mfe_summary(trades, *, stop_threshold) -> dict[str, Any]
monthly_stats(trades) -> dict[str, Any]
day_of_week_stats(trades) -> dict[int, dict[str, Any]]
trade_type_breakdown(trades) -> dict[str, Any]
instrument_breakdown(trades) -> dict[str, dict[str, Any]]
rolling_twenty_day_metrics(daily_equity, *, window=20,
                           risk_free_rate=0.0) -> list[dict[str, Any]]
compare_benchmark(strategy_equity, benchmark_equity, *,
                  risk_free_rate=0.0, trading_days_per_year=252)
normalize_trade_ledger(trade, *, tolerance=0.01) -> dict[str, Any]
walk_forward(run_fn, df, config, splits, *, mode) -> list[dict[str, Any]]
monte_carlo(trade_pnls, *, initial_equity, ruin_threshold=None,
            n=5000, seed, block_size=None) -> dict[str, Any]
parameter_sensitivity(run_fn, config, param_grid, *, metric="sharpe_ratio")
stress_run(run_fn, config, *, cost_multiplier=1.5, slippage_multiplier=1.5)
analytics_warnings(trades, *, data_quality=None) -> list[dict[str, str]]
build_analytics_report(inputs) -> AnalyticsReport
analytics_report_json_schema() -> dict[str, Any]
```

`performance_metrics(profits, equity, initial, *, daily_equity=None,
trade_durations_seconds=None)` remains importable from
`backend.app.analytics.performance` and the Group 1
`backend.app.backtest.financial` compatibility module. Pylance resolved all
three existing call sites as compatible after the rewrite.

## Engine inputs and calculation contracts

- For each bar, the engine must supply an aware timestamp, cumulative realized
  P&L, and current unrealized P&L. Equity is initial capital plus the latter two
  values. `build_mtm_equity` optionally accepts the sorted trading dates already
  resolved through the Group 1 calendar. It performs no file access and
  forward-fills only those supplied trading dates.
- For calendar CAGR and time-based drawdown duration, daily equity points must
  carry aware timestamps. Plain numeric sequences still produce daily-return
  and drawdown metrics, but calendar-dependent values are `None`.
- For realized-only drawdown, call `drawdown_series(curve.realized_only)`; for
  MTM drawdown, call it with `curve.daily` or `curve.bars`. Each drawdown uses
  the running peak at that point. Percent drawdown is reported as a percentage
  (`0`–`100+`), not a fraction.
- Sharpe uses daily MTM returns, annual risk-free rate divided by 252, sample
  standard deviation (`ddof=1`), and `sqrt(252)`. Sortino uses the same daily
  target and downside RMS. CAGR annualizes over elapsed calendar days; Calmar
  and recovery factor remain `None` when their drawdown denominator is zero.
- Trade records accept `net_pnl` (or legacy `pnl`/`profit`), optional
  `risk_per_trade`, `duration_seconds`, and aware `entry_time`/`exit_time`.
  Zero-P&L trades are neutral to both win and loss streaks. Exposure requires
  explicit durations and a total observation period.
- Per-trade MAE/MFE uses the engine's mark-to-market P&L path. A positive
  risk-per-trade enables R multiples. Stop diagnostics report the fraction of
  winning trades whose MAE strictly exceeds the caller-supplied threshold.
- Calendar summaries require an exit timestamp/date and net P&L. Monthly
  keys are `(year, month)`; weekday summaries include Monday through Friday.
  Trade and leg shares use separate total-trade and total-leg denominators.
- `normalize_trade_ledger` requires gross P&L, slippage, and charges; it derives
  net P&L only when absent, rejects negative costs, and raises
  `ReconciliationError` when `abs(net - (gross - slippage - charges)) > 0.01`.
- Robustness functions receive an injected runner and never import or invoke an
  engine. Monte Carlo requires a seed and initial equity; ruin probability is
  `None` unless a threshold is supplied.
- The typed report schema has a stable version-1 envelope. Missing report
  sections and each missing provenance field are `None`; formulas live in the
  `definitions` mapping. `data_quality` carries `price_provenance`,
  `synthetic_fraction`, `cost_basis`, and `data_verification`.

## Defects

- D50 is fixed in the shared analytics implementation and compatibility
  export. `test_D50_daily_mtm_sharpe_and_drawdown_basis` verifies the
  hand-calculated ten-point daily curve and the sample-standard-deviation
  Sharpe result.
- D02 remains partial: the new shared helper is covered by
  `test_D02_drawdown_uses_time_local_peak`, but the legacy root engine still
  calculates against its final peak until Group 5 migrates that consumer.
- D14 remains partial: the analytics functions now return nullable metrics and
  year-month keys, covered by `test_D14_undefined_metrics_and_calendar_keys`;
  the legacy root-engine report path remains for Groups 5/8 to migrate.

## Verification

| Check | Result |
|---|---|
| Focused Group 4 and financial compatibility tests | 36 passed |
| Scoped Ruff (`backend/app/analytics`, changed tests) | Passed |
| Scoped mypy (`--ignore-missing-imports --follow-imports=silent`) | Passed, 9 source files |
| Full backend suite | 586 passed, 14 failed, 1 skipped, 1 warning, 64 subtests passed (412.27s) |
| Existing Phase 0 failures | 3 unchanged: re-entry cooldown and 2 optimization API tests |
| Group 3 integration failures | 11 unchanged paper-execution tests; caller mutation/required unrealized P&L remains Group 7 work |
| Frontend tests | 11 files / 41 tests passed |
| Frontend TypeScript and production build | Passed |
| Pylance production-module diagnostics | No diagnostics in the eight analytics modules |

Pylance currently reports `pytest` unresolved in test modules because its
workspace-selected interpreter is the parent `stock\backend\.venv`; the
repository's `stocklab\backend\.venv` has pytest installed and runs the tests.
The same unresolved import appears in the pre-existing financial test file;
no interpreter setting was changed.

## Acceptance status

- [x] Undefined statistical ratios and averages remain `None`; infinite
  profit-factor cases use a separate flag.
- [x] Drawdown percentage uses the time-local peak.
- [x] Sharpe uses daily MTM returns and sample standard deviation.
- [x] Monthly grouping separates years; trade/leg denominators are explicit.
- [x] Ledger reconciliation, deterministic bootstrap, report nullability, and
  JSON Schema are covered.
- [x] Scoped Ruff and mypy are clean.
- [ ] Full backend suite green: blocked by three unchanged Phase 0 failures and
  11 Group 7 paper-runtime integration failures; rerun after Group 7 wiring.
