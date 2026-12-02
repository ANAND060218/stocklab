# Seed defect register

From external review; every item must be VERIFIED against the real code.

Status values: `CONFIRMED` | `NOT_FOUND` | `ALREADY_FIXED` | `PARTIAL` | `NEEDS_DECISION`

| ID | Area | Defect | Status |
|---|---|---|---|
| D01 | Engine / backtest | fake Sharpe in /run (1.45 if ret>0 else 0.65) | |
| D02 | Engine / backtest | max_dd_pct divides by FINAL peak, not time-local peak | |
| D03 | Engine / backtest | windowed CROSSES_BELOW compares k_curr_l < k_prev_r (should be k_curr_r) | |
| D04 | Engine / backtest | substring matching: "TIME" in lhs / "DAY" in lhs (matches Previous Day High etc.) | |
| D05 | Engine / backtest | daily_max_loss sign differs between synthetic and derivative paths (limit disabled on real data) | |
| D06 | Engine / backtest | derivative path ignores trailing SL, move-to-cost, re-entry, cooldown, direction filter | |
| D07 | Engine / backtest | re-entry: engine reads reentry_policy but templates set features.re_entry/max_re_entries; default 1 trade/day | |
| D08 | Engine / backtest | underlying-point stops invert for BUY PE (direction from BUY/SELL only) | |
| D09 | Engine / backtest | stop_loss_points means underlying pts (synthetic) vs premium pts (derivative) | |
| D10 | Engine / backtest | slippage unit mismatch (absolute Rs in backtest vs /100 percent in paper); two different entry fills (engine vs executor) | |
| D11 | Engine / backtest | slippage charged once per leg, not both sides | |
| D12 | Engine / backtest | silent except sets transaction costs to 0 in derivative path | |
| D13 | Engine / backtest | default SL 25% / TP 50% applied when none configured; `or` makes 0 impossible | |
| D14 | Engine / backtest | monthly_matrix groups by month name only; zero-P&L counted as loss in streaks; profit_factor returns gross win when no losses; fabricated dd_days; hardcoded consumed_credits, risk_per_trade | |
| D15 | Engine / backtest | RSI recomputed with ewm(adjust=False) overriding the indicator engine's Wilder RSI (rsi_14 and rsi alias only); warm-up bars not NaN | |
| D16 | Engine / backtest | same-bar exit then re-entry allowed; fills at signal candle close (optimistic) | |
| D17 | Engine / backtest | intrabar high/low not used for % SL/TP (close-based); gap handling absent | |
| D18 | Engine / backtest | timestamp convention guessing (underlying_has_candle_start, label=right resample) | |
| D19 | Engine / backtest | per-bar Black-Scholes fallback mixes with real prices causing fake jumps | |
| D20 | Engine / backtest | short legs require 0 capital; no real margin check; 0.12*spot crude rule | |
| D21 | Engine / backtest | positions held past expiry abort the run (price_at raises); no settlement | |
| D22 | Engine / backtest | hardcoded Thursday expiry; static LOT_SIZES/STRIKE_STEPS (not point-in-time); strike may not exist | |
| D23 | Engine / backtest | holidays not modeled (is_market_session_open = weekday + clock) | |
| D24 | Engine / backtest | flat left-to-right AND/OR precedence | |
| D25 | Engine / backtest | unknown indicator/operator => silently False; silent fallbacks in _prepare_indicators (default indicators / empty list) | |
| D26 | Engine / backtest | Ichimoku cloud not displaced forward; Chikou must be rejected in conditions | |
| D27 | Engine / backtest | `==` uses rel_tol only (MACD hist == 0 impossible); BETWEEN/OUTSIDE crash on missing upper | |
| D28 | Engine / backtest | Supertrend direction convention differs from Pine (document + alias) | |
| D29 | Engine / backtest | CCI/MFI default price source should be HLC3 (verify registry) | |
| D30 | Engine / backtest | bare aliases ("RSI","ATR","VWAP") ambiguous when several configured | |
| D31 | Engine / backtest | per-row Python loops with .iloc; diagnostics re-run conditions on every live cycle; hardcoded EMA/ST/RSI/VWAP isolation tests | |
| D32 | Engine / backtest | compute_supertrend dead code; "iron condor in name or >=4 legs" heuristic | |
| D40 | Risk / pricing / costs | RiskGuard capital fallback 1,000,000 and leg price fallback 100.0 (risk is inert on paper path) | |
| D41 | Risk / pricing / costs | RiskGuard single shared instance; limits mutated per call; audit_log unbounded | |
| D42 | Risk / pricing / costs | max_daily_loss read from wrong place (config vs runtime) => never applied | |
| D43 | Risk / pricing / costs | open_positions, bid/ask/quote_timestamp, stop_loss never passed to guard; evaluate_emergency_exit never called | |
| D44 | Risk / pricing / costs | payoff extremes: undefined-risk detected by fixed Rs threshold within +/-20% spot; -1.0 sentinels | |
| D45 | Risk / pricing / costs | paper_pricing: depth not walked (VWAP), one-sided LTP fill, max_quote_age unused, no tick rounding, no pending order matching, no SL triggers | |
| D46 | Risk / pricing / costs | _is_live_quote_provenance accepts CONFIGURED_MODEL | |
| D47 | Risk / pricing / costs | emergency unwind books zero-P&L zero-charge trade | |
| D48 | Risk / pricing / costs | three charge calculators (financial, upstox_charge_calculator, risk.ChargeCalculator) may disagree; GST base needs verification vs Upstox formula; charges on market price not fill price; leg charged with final exit date | |
| D49 | Risk / pricing / costs | derivative backtest cost_basis always UNCONFIGURED (dropped) | |
| D50 | Risk / pricing / costs | performance_metrics: Sharpe over trade returns (not daily MTM), ddof=0, no rf; drawdown labeled MTM but sampled at trade closes; amount vs percent inconsistent | |
| D60 | Runtime / API | tick event triggers full history reload for every strategy (rate limits, CPU) | |
| D61 | Runtime / API | only candle n-1 evaluated; skipped cycle loses signals | |
| D62 | Runtime / API | _run_live_position ignores daily loss; duplicates lifecycle logic | |
| D63 | Runtime / API | _exit_reason substring mapping (Max Daily Loss -> SIGNAL) | |
| D64 | Runtime / API | default label "Theoretical Black-Scholes premium" shown for quote-backed paper | |
| D65 | Runtime / API | manual controls/partial exits logic duplicated between runtime and engine | |
| D66 | Runtime / API | no margin blocking ledger; no EOD square-off/daily statement; no pending order book; no alerts/kill switch/decision audit log | |
| D70 | Reporting | PDF price chart: exit marker drawn at entry; new Date(string) parsing (local tz) | |
| D71 | Reporting | PDF hardcoded fallbacks shown as data (PF 1.50, 5W/2L, dd days 4, ratio 1.5, leg CE/50/Buy, max trades 3) | |
| D72 | Reporting | PDF diagnostics text not wrapped; drawdown chart guesses equity vs cum profit; "CAPITAL & PEAK MARGIN" shows final equity; trade-type shares double count | |
| D73 | Reporting | router duplicates ALGOVERSE_TEMPLATES literal; datetime.now() server-local for date defaults; sharpe fabricated | |
| D80 | Schema | fields read by engine but maybe unregistered in canonical_schema: exit_rules, position_sizing, priority, sl_type, stop_loss_pts, tp_type, strike_selector, features.re_entry; pricing_mode const vs "historical_with_synthetic_fallback"/"theoretical" in use | |
| D81 | Schema | templates use positive/negative mixed conventions (daily_max_loss -15000) | |
