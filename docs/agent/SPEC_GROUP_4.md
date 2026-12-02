PROMPT 4: Analytics library
GROUP 4 of 9: ANALYTICS (pure functions, no I/O). Read GROUP_1.md.

OWNS: NEW package backend/app/analytics/ (performance.py already exists from Group 1; rewrite it), equity.py, trades.py, calendar_stats.py, robustness.py, report.py, schema.py. Nothing else. The engine (Group 5) and routers (Group 8) will call this package; do not edit them.

DESIGN RULE: every metric function is pure, takes explicit inputs, returns None for undefined values (never 0/1/99/-1 sentinels), and documents its formula in the docstring.

TASKS

4.1 equity.py
 - build_mtm_equity(initial_capital, marks) where marks is a time series of (timestamp, realized_cum, unrealized) supplied by the engine at every bar; returns bar-level equity and a daily series (last mark of each trading day, forward-filled over trading days from the Group 1 calendar).
 - drawdown_series(equity) -> per-point drawdown amount and percent using the peak AT THAT TIME; max_drawdown_pct = max over points of (peak_t - eq_t)/peak_t; max_drawdown_amount; longest drawdown duration (peak to recovery or to end, flagged `unrecovered`), number of distinct drawdown periods, ulcer index.
 - Report both realized-only (trade-close) and MTM drawdown, clearly labeled.

4.2 performance.py
 - returns from daily MTM equity: Sharpe = mean(r - rf/252)/std(r, ddof=1)*sqrt(252) with rf configurable (default 0.0 but reported in output); Sortino with downside deviation vs the same target; CAGR from calendar days; Calmar; recovery factor; return None when <2 daily points or std==0.
 - trade stats: win rate, avg win, avg loss (positive magnitude), payoff ratio, expectancy, expectancy_R if risk per trade known, SQN (None if n<2), profit_factor (None when no losing trades and gross_profit>0 reported as "infinite" flag; None when no trades), max consecutive wins/losses with zero-P&L trades treated as neutral (neither extends nor breaks), exposure time %, average duration.
 - MAE/MFE per trade: function takes the engine's per-trade price path (list of mark P&L per bar) and returns MAE, MFE, MAE/MFE in R if risk known; plus summary and "stop placement" diagnostics (percent of winning trades whose MAE exceeded X).

4.3 calendar_stats.py
 - monthly table grouped by (year, month) with a year x month matrix; day-of-week stats including all 5 weekdays, trades, win %, pnl; trade-type breakdown counted PER TRADE and PER LEG separately (so shares don't double count: each reports its own denominator); instrument breakdown; rolling 20-day Sharpe and drawdown.
 - benchmark(buy_and_hold_series) comparison: strategy vs benchmark return, beta, alpha (None when insufficient data).

4.3b trades.py: trade ledger normalization (gross, slippage, charges, net always reconcile: net = gross - slippage - charges within 0.01; raise ReconciliationError otherwise).

4.4 robustness.py
 - walk_forward(run_fn, df, config, splits, mode in {rolling, anchored}) -> per-window in-sample/out-of-sample metrics; run_fn is injected (engine call), no engine import.
 - monte_carlo(trade_pnls, n=5000, seed) -> drawdown and final-equity percentile bands (5/50/95), probability of ruin at a given threshold; seeded, deterministic; block bootstrap option.
 - parameter_sensitivity(run_fn, config, param_grid) -> grid of metrics + plateau score (fraction of neighbors within 20% of best).
 - stress_run(run_fn, config, cost_multiplier=1.5, slippage_multiplier=1.5).
 - warnings(): fewer than 30 trades, single-month dependence (>50% of profit in one month), top-3 trades >50% of profit, unverified data flags.

4.5 report.py / schema.py
 build_analytics_report(inputs) -> a typed dict (TypedDict/pydantic) with sections and a `definitions` map (metric -> formula text). Every field's absence is None. Include `data_quality` block that carries provenance flags passed in by the engine (price provenance, synthetic fraction, cost basis, data_verification). Provide JSON-schema export for the frontend and PDF.

TESTS: hand-calculated equity series (10 days) -> exact Sharpe/Sortino/CAGR/max DD%, duration; the old-bug regression (drawdown computed against final peak) must fail on the old formula and pass now; streaks with zero P&L; profit_factor None/infinite cases; Jan-2025 vs Jan-2026 separation; monte_carlo determinism by seed; reconciliation error test.

ACCEPTANCE
 [ ] No metric returns a fabricated number when undefined. [ ] Drawdown percent uses time-local peak. [ ] Sharpe from daily MTM with ddof=1. [ ] Month grouping by (year, month). [ ] Trade-type shares have explicit denominators. [ ] Suite green; ruff/mypy clean.
Write docs/handoff/GROUP_4.md: report schema, which inputs the engine must emit (per-bar marks, per-trade price path, provenance flags).
