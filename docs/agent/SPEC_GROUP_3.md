PROMPT 3: Pricing, margin and risk libraries
GROUP 3 of 9: FILL SIMULATION, MARGIN, RISK. Read GROUP_1.md and GROUP_2.md first.

OWNS:
- backend/app/execution/paper_pricing.py
- backend/app/risk/margin_calculator.py, risk_calculator.py, risk_guard.py, models.py, __init__.py
- NEW backend/app/execution/order_matching.py
- NEW backend/app/risk/data/margin_params.json (+ loader)
- Do NOT edit paper_execution.py or strategy_runtime.py (Group 7 will wire these).

TASKS

3.1 paper_pricing.py
 - MarketQuote.from_dict preserves depth levels. Add MarketQuote.age_seconds(now) and an enforced max_quote_age (evaluate_order_fill uses max_quote_age_seconds against quote.timestamp; the unused parameter must work). Timestamp parsing accepts ISO strings and datetimes; naive => reject as stale with reason.
 - Depth walking: for MARKET orders fill level by level; fill_price is the quantity-weighted VWAP of consumed levels; slippage is VWAP vs best price; partial fill if depth exhausted (status PARTIALLY_FILLED) with remaining quantity. If depth levels are absent but bid/ask+qty exist, treat as one level.
 - Tick rounding: round fill prices to tick adverse (BUY up, SELL down) using the instrument tick (default 0.05), configurable.
 - One-sided/illiquid market policy `one_sided_policy` in {reject (DEFAULT), ltp_with_widened_slippage}: if either bid or ask is missing/<=0, reject by default. The LTP fallback fills only when allow_ltp_estimate=True AND policy allows it, and uses SlippageModel from Group 1 (no hardcoded 0.05%).
 - Latency: optional latency_seconds parameter that evaluates the fill against a quote supplied by the caller for t+latency (the function stays pure; document how the runtime supplies the later quote).
 - Provenance never mislabeled: LTP-estimate fills say ACTUAL_LTP_ESTIMATE.
 - Crossed market, stale, missing quote rules unchanged but covered by tests.

3.2 order_matching.py (pure, deterministic)
 Order types: MARKET, LIMIT, SL (stop market), SL_LIMIT. Function evaluate_pending(order, quote, now) -> MatchResult{status, fill?, triggered, notes}. Semantics:
  - LIMIT BUY fills when ask <= limit at ask (price improvement allowed), SELL when bid >= limit.
  - SL BUY triggers when ltp >= trigger (SELL when ltp <= trigger) then executes as MARKET against depth; SL_LIMIT converts to a LIMIT at limit_price after trigger.
  - Validity: DAY orders expire at session close (using Group 1 calendar), IOC handled.
  - Partial fills carry remaining quantity and keep the order OPEN.
 Include state transition validation reuse (no illegal transitions).

3.3 Margin estimator (margin_calculator.py)
 Replace "required = 0 for shorts" with a scenario-based estimator:
  - MarginEstimate{required, span_component, exposure_component, premium_component, hedge_benefit, basis, warnings}, basis in {APPROX_SCENARIO, PROVIDER_CURRENT, PREMIUM_ONLY}.
  - Long options: premium paid. Short options: worst-case scenario loss over price shocks (span_pct from margin_params.json, default structure only, values needs_verification) plus exposure margin % of notional, MINUS credit for premium received per standard convention you document. Spreads/condors: because it is scenario-based over the whole basket payoff (use RiskCalculator exact payoff from 3.4), defined-risk baskets automatically get hedge benefit.
  - A provider quote (Upstox margin API result) overrides the estimate when passed in; the estimate is always still computed and the difference is reported.
  - Never fabricate: if margin_params for the underlying/date are missing, raise MarginParameterUnavailable unless allow_premium_only=True (then basis=PREMIUM_ONLY with a warning).
  - Capital sufficiency: is_deployable uses the CALLER-supplied available capital (never a hardcoded 10,00,000).

3.4 risk_calculator.py
 - calculate_multi_leg_payoff_extremes becomes exact: payoff is piecewise-linear in terminal spot, so evaluate at breakpoints {0, each strike} and use end slopes for S->infinity: net_call_slope = sum(sign*qty for CE); upside unbounded iff net_call_slope < 0 (loss) — return max_loss=None when unbounded, max_profit=None when unbounded gain (net_call_slope > 0). Include equity/futures legs (slope +/-qty). Return also breakevens (list), payoff at each breakpoint, is_defined_risk. Use leg entry FILL price; net credit/debit included.
 - Replace every -1.0 sentinel with None across PositionRiskMetrics (update models.py Optional types).
 - calculate_portfolio_metrics: peak equity must be an input that callers persist (peak_equity param) and max_drawdown_pct must not equal current drawdown; add `max_drawdown_pct` as an input-tracked running max.
 - Tests: naked short straddle (unbounded), iron condor (defined: max loss = wing width - credit, with numbers), bull call spread, long put payoff at S=0, short futures.

3.5 risk_guard.py
 - Remove shared mutable global limits: RiskGuard instances are per strategy instance via RiskGuardRegistry.get(strategy_instance_id, limits) with limits immutable (frozen dataclass); evaluate_order never mutates limits.
 - Bounded audit trail: collections.deque(maxlen=N) plus an optional `sink` callback for persistence (Group 7 persists).
 - evaluate_order requires per-leg price > 0 (reject with explicit reason if missing/<=0; never default to 100), requires available_capital explicitly, accepts open_positions, quote bid/ask/timestamp, and uses the MarginEstimate from 3.3 (real notional, premium received, hedge benefit).
 - Daily loss uses realized + unrealized (caller supplies both), daily_max_loss as positive magnitude.
 - New evaluate_in_trade(portfolio_metrics, daily_pnl) returning actions [HALT, FORCE_EXIT_ALL, NONE]; emergency drawdown triggers per-strategy halt; resume requires explicit call; halt state is serializable (to_dict/from_dict).
 - Duplicate-order cache must prune expired entries.
 - Spread protection uses relative spread per leg.

TESTS: depth walk with 3 levels (hand VWAP), partial fill remainder, tick rounding both sides, one-sided reject, stale-by-age, SL trigger sequence, limit improvement fill, iron condor/straddle payoff numbers, margin hedge benefit (condor margin < sum of naked legs), risk guard per-strategy isolation (two guards do not share limits), audit log bounded, missing price rejection.

ACCEPTANCE
 [ ] No `or 100.0`/1000000.0 anywhere in these modules. [ ] No -1.0 sentinels. [ ] Naked short straddle reports unbounded loss (None) not a number. [ ] Condor max loss exact. [ ] Fill VWAP across depth matches hand calc. [ ] LTP fallback rejected on one-sided book by default. [ ] Guard instances isolated. [ ] Suite green; ruff/mypy clean.
Write docs/handoff/GROUP_3.md with the exact call signatures Group 7 must use to wire this in.
