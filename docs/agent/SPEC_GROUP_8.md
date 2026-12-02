PROMPT 8: Backtest router, data layer, PDF and frontend
GROUP 8 of 9: ROUTER, DATA LAYER, REPORTING. Read all prior handoffs.

OWNS:
- backend/app/api/.../backtest router (the file with /run, /templates, /run-algoverse)
- backend/app/market_data/candle_archives.py, metadata_snapshots.py, upstox_history.py, upstox_paginated.py, live_candles.py (read first; edit only for the convention/provenance changes below)
- frontend PDF module (the jsPDF report file) + its tests; frontend result types for the new analytics schema
- Do NOT touch engine/, analytics/, runtime files.

TASKS

8.1 /run (Pine) endpoint
 Remove fake sharpe (1.45/0.65). Compute metrics with the analytics package using daily mark-to-market equity (the PineBacktester output: if it can't supply per-bar marks, compute daily equity from closed-trade P&L and label basis "TRADE_CLOSE_APPROXIMATION"; never present it as MTM). Return None for undefined metrics; update response models to Optional. profit_factor None/"infinite" semantics from Group 4.

8.2 /run-algoverse endpoint
 - Use validate_canonical_strategy v2 (Group 1) and run through the unified engine; remove duplicated has_derivative_legs branching that exists only because of the three-engine split (the engine handles both with a market-data provider).
 - Templates come from algoverse_templates.py (delete the ALGOVERSE_TEMPLATES literal).
 - Compute strategy_version = hash(config v2 normalized) and engine_version; return both plus data fingerprints already produced.
 - Candle index normalization to OPEN time at the boundary (Group 2 normalize_candle_index), for Upstox and Yahoo sources, with a stored `index_convention` in archive manifests (reject archives lacking it, or migrate with an explicit one-time conversion function and tests).
 - Date range: when from/to are absent use calendar trading days; use IST "today", not server-local datetime.now().
 - Yahoo fallback: results flagged data_quality.source="YAHOO_FALLBACK" and derivative legs are rejected as today; surface prominently in the response.
 - Chart payload: indicator series, markers using signal_time/fill_time; downsampling must not drop trade timestamps (always keep candles containing entries/exits).
 - Add endpoints: POST /analytics/walk-forward, /monte-carlo, /sensitivity, /stress thin wrappers over Group 4 robustness with engine run_fn injected; enforce job limits (max grid size, timeout) and run via the existing CPU worker queue.
 - Remove the sharpe/profit-factor/consumed_credits fabrications from any response builder.

8.3 PDF report (all of these)
 - drawPriceExecutionChart: plot entry markers at entry candle and exit markers at EXIT candle; parse times with formatDateIST-equivalent parser (IST), not new Date(string); use numeric epoch fields when provided.
 - Remove every hardcoded fallback shown as data: profit factor '1.50', streaks '5W/2L', drawdown days '4', win/loss ratio 1.5, leg defaults 'CE'/'50'/'Buy', max trades '3', etc. Show "—" or "Not recorded".
 - Wrap diagnostics and long notes with splitTextToSize; compute box heights from wrapped line counts; paginate when needed.
 - Drawdown chart takes an explicit equity series from the analytics report (no guessing); show max DD % and duration from the report values.
 - "CAPITAL & PEAK MARGIN" card shows real peak/min margin and basis (MarginEstimate.basis), not final equity.
 - Trade-type section uses per-trade and per-leg counts with correct denominators.
 - Monthly chart uses year-month; heatmap table year x month.
 - New pages/sections: data quality & provenance (price provenance, synthetic fraction, cost basis, data_verification, fill timing, slippage model, margin basis), robustness summary (when present), MAE/MFE summary, charges breakdown by component.
 - Footer shows strategy_version and engine_version.
 - Add vitest snapshot/unit tests for each pure helper (formatINR, resolveLegPremiumPrice, drawdown inputs, text wrapping heights) and a test that renders a PDF with all-None analytics without throwing.

TESTS (backend): router tests with the engine stubbed: no fabricated metrics; template list loads from module; archive without index_convention rejected; trade timestamps survive downsampling; limits on robustness jobs.

ACCEPTANCE
 [ ] grep finds none of: "1.45 if", "'1.50'", "'5W", "|| 1.5", "new Date(String(tr.entry_time". [ ] PDF with empty analytics renders. [ ] All router responses return null for undefined metrics. [ ] Suite (pytest + vitest) green; ruff/mypy/tsc/eslint clean.
Write docs/handoff/GROUP_8.md.
