# Group 3 handoff — Pricing, margin, and risk

## Status

The Group 3 libraries and focused regressions are implemented. The group-wide
backend acceptance gate is **pending Group 7 runtime integration**, as requested:
the Group 3 spec prohibits editing `paper_execution.py`, but that existing
caller mutates frozen risk limits and omits the now-required
`daily_unrealized_pnl`. Do not mark the overall Group 3 acceptance complete
until Group 7 updates that caller and reruns the paper execution tests.

The margin parameter file intentionally has no rates and is marked
`needs_verification: true`. No margin percentages or exchange facts were
fabricated. Short derivative estimates fail without verified parameters unless
the caller explicitly requests a premium-only estimate; that estimate is
warned and non-deployable.

## Interfaces for Group 7

```python
MarketQuote.from_dict(data: dict[str, Any]) -> MarketQuote
quote.age_seconds(now: datetime) -> float | None

evaluate_order_fill(
    *,
    side: OrderSideEnum | str,
    order_type: OrderTypeEnum | str = OrderTypeEnum.MARKET,
    quantity: float,
    limit_price: float | None = None,
    quote: MarketQuote | None = None,
    default_slippage_pct: float | None = None,
    allow_ltp_estimate: bool = True,
    max_quote_age_seconds: float = 60.0,
    now: datetime | None = None,
    instrument_tick: float = 0.05,
    one_sided_policy: Literal[
        "reject", "ltp_with_widened_slippage"
    ] = "reject",
    slippage_model: SlippageModel | None = None,
    latency_seconds: float = 0.0,
) -> SimulatedFillResult

evaluate_pending(
    order: Any,
    quote: MarketQuote | None,
    now: datetime,
    *,
    calendar: ExchangeCalendar | Any | None = None,
) -> MatchResult

MarginCalculator.estimate_margin(
    legs: Sequence[dict[str, Any]],
    *,
    underlying: str,
    effective_date: date | str,
    available_capital: float,
    underlying_spot: float,
    margin_parameters: dict[str, Any] | None = None,
    provider_margin: dict[str, Any] | float | None = None,
    allow_premium_only: bool = False,
) -> MarginEstimate

RiskGuard.evaluate_order(
    *,
    strategy_id: str | int,
    instrument_id: str | int,
    symbol: str,
    side: str,
    quantity: float,
    price: float | None,
    available_capital: float,
    daily_realized_pnl: float,
    daily_unrealized_pnl: float,
    open_positions: Sequence[PositionRiskMetrics] = (),
    legs: Sequence[dict[str, Any]] = (),
    margin_estimate: MarginEstimate | None = None,
    underlying_spot: float | None = None,
    instrument_type: str = "equity",
    option_type: str | None = None,
    strike: float | None = None,
    quote_timestamp: datetime | str | None = None,
    bid_price: float | None = None,
    ask_price: float | None = None,
    stop_loss: float | None = None,
    order_fingerprint: str | None = None,
    current_time: datetime | None = None,
) -> RiskGuardCheckResult

RiskGuardRegistry.get(
    strategy_instance_id: str | int,
    limits: RiskLimitsConfig | None = None,
) -> RiskGuard
```

`evaluate_order_fill` stays pure. Runtime must supply the quote observed after
the configured latency interval; the function does not sleep or fetch data.
Depth fills consume levels in best-price order, return VWAP and remaining
quantity, and round adversely to the configured tick. One-sided LTP estimation
requires both explicit policy opt-in and an explicit slippage model (or an
explicit legacy `default_slippage_pct`).

`evaluate_pending` accepts mappings or objects with the named order fields:
`status`, `type`/`order_type`, `side`, `quantity`/`remaining_quantity`,
`limit_price`, `trigger_price`, `validity`, and optional `exchange`. A stop-limit
whose status is already `TRIGGERED` stays triggered while its limit rests.
Partial fills preserve the remaining amount; IOC cancels the unfilled remainder.
DAY expiration uses the injected Group 1 calendar.

`calculate_multi_leg_payoff_extremes` returns `PayoffExtremes` with exact
`max_profit`, `max_loss`, `is_defined_risk`, `breakevens`, and
`payoff_at_breakpoints`. It remains three-value iterable/indexable for legacy
unpacking. Terminal payoff uses `entry_fill_price` first, then legacy entry
price fields. Unbounded profit or loss is `None`.

## Required Group 7 work

- Replace direct assignments to `risk_guard.limits.max_daily_loss` and
  `max_capital_utilization_pct`; construct immutable, per-instance limits
  instead.
- Supply `daily_unrealized_pnl` explicitly and provide real capital, order
  price, open positions, quote time/book, and derivative underlying spot to
  `evaluate_order`. Remove fallback prices/capital rather than adapting them
  into the required API.
- Pass the actual market tick and configured `SlippageModel` into fill
  simulation. Supply later quotes for latency rather than simulating a delay
  inside the pure pricing function.
- Wire pending-order matching and persistence without bypassing lifecycle
  transition validation.
- Rerun `backend/tests/test_paper_execution_task2.py`; it currently has 11
  failures caused by the immutable-limit caller mismatch.

## Defects

- D44 and D45 are fixed in the library and covered by
  `test_D44_exact_payoff_reports_unbounded_short_straddle_and_defined_condor`
  and `test_D45_market_fill_walks_depth_and_keeps_partial_remainder`.
- D100 is fixed by tracked running maximum drawdown and its Group 3 regression.
- D40 and D41 are partial until Group 7 removes caller defaults/mutations.
- D42 and D43 remain assigned to Group 7.
- D20 now has a scenario estimator, but verified parameters and downstream
  legacy consumers remain outstanding.

## Validation evidence (interim)

| Check | Result |
|---|---|
| Group 3 focused regressions + legacy risk tests | 32 passed |
| Scoped Ruff | Passed |
| Scoped mypy (`--follow-imports=silent`) | Passed for six changed modules |
| Full backend suite | 574 passed, 14 failed, 1 skipped, 1 warning, 64 subtests passed (387.79s) |
| Unchanged Phase 0 backend failures | The same 3 baseline failures |
| New full-suite failures | 11 paper-execution integration tests fail because `paper_execution.py` mutates frozen `RiskLimitsConfig`; Group 7 owns the caller fix |
| Frontend tests | 11 files / 41 tests passed |
| Frontend build / TypeScript | Passed |

No Group 3 frontend files were required: these libraries are not yet exposed
through a changed API/result contract. Existing frontend consumers remain under
Group 8's ownership.
