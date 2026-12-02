# Group 1 handoff — Foundation

## Status

Group 1 implementation and Group 1 regression coverage are complete. The full
backend suite has **544 passed, 3 failed, 1 warning, and 64 subtests passed**
(434.64 seconds). The three failures are unchanged from the Phase 0 baseline:

- `test_reentry_cooldown_starts_on_a_later_candle`
- `OptimizationApiTests.test_no_edge_search_pipeline_has_zero_recommendations_over_20_seeds`
- `OptimizationApiTests.test_validation_estimate_run_and_result_fetch_are_archive_only`

The suite improved from 521 to 544 passing tests and retains the exact same
three baseline failures. Group 1 has no newly failing tests. Its focused
contract set passed: 62 passed and 54 subtests passed. The full-suite-green
acceptance item is not yet met because of the recorded baseline failures.

Frontend verification passed: 11 Vitest files / 41 tests, and `npm run build`
passed TypeScript compilation and the Vite production build.

Project-wide static-analysis acceptance remains open. This repository has no
Ruff/mypy/ESLint configuration or declared static-analysis dependencies.
After installing Ruff 0.17.6 and mypy 2.4.1 into the local backend virtualenv
(no manifest changes), `ruff check .` reported 1,016 diagnostics and the broad
mypy invocation reported 418 errors across 32 files. The Group 1 core modules
and tests pass scoped Ruff; the nine core modules pass scoped mypy with
`--ignore-missing-imports --follow-imports=skip`. ESLint is not configured and
`npm run lint` has no script. Do not treat the scoped runs as a clean
project-wide gate.

An unscoped `pytest -q` also collected the root-level `test_upstox_data.py`
probe and exited because `UPSTOX_ACCESS_TOKEN` is not set. The repository test
suite is `pytest backend/tests -q`; it does not require credentials.

## Public interfaces

### Canonical strategy contract

From `backend.app.strategies.canonical_schema`:

```python
strategy_json_schema() -> dict[str, Any]
migrate_strategy_config(config: dict[str, Any]) -> tuple[dict[str, Any], list[str]]
validate_canonical_strategy(config: Any) -> dict[str, Any]
build_execution_plan(config: Any) -> dict[str, Any]
capability_registry() -> dict[str, Any]
```

Nested strategy, case, leg, exit, risk, sizing, execution, transaction-cost,
margin, data-requirement, feature, and metadata models reject unknown keys.
Validation returns `execution_ready` and structured issues with path, code,
message, and severity. The v1 migrator is idempotent and returns warnings.

### Market calendar

`ExchangeCalendar(data_dir: Path | str = DATA_DIR, strict: bool = False)` exposes:

```python
validate_reference_data(*, strict: bool = True) -> dict[str, Any]
is_trading_day(day: date, exchange: str) -> bool
session_hours(day: date, exchange: str) -> tuple[time, time] | None
next_trading_day(day: date, exchange: str) -> date
previous_trading_day(day: date, exchange: str) -> date
is_market_open(timestamp: datetime, exchange: str) -> bool
expiries(underlying: str, start: date, end: date) -> list[date]
lot_size(underlying: str, as_of: date) -> int
strike_step(underlying: str, as_of: date) -> float
cross_check(provider_expiries: Iterable[date],
            calendar_expiries: Iterable[date]) -> dict[str, Any]
```

Equivalent module-level helpers are exported for the calendar lookups,
`validate_reference_data(*, strict=True, data_dir=DATA_DIR)`, and
`cross_check(...)`. Missing or ambiguous effective-dated facts raise
`DataUnavailableError`; `strict=True` also rejects unverified records.

### Charges and compatibility adapters

From `backend.app.costs.charges`:

```python
validate_charge_profile(*, strict: bool = True) -> dict[str, Any]
parse_trade_date(value: date | datetime | str | None) -> date
published_charge_profile() -> dict[str, Any]
combine_cost_bases(labels: list[str]) -> str
calculate_published_charges(
    turnover: float, *, side: str, trade_date: date | datetime | str,
    segment: str, strategy_type: str, exchange: str | None,
    order_count: int = 1, include_demat_charge: bool = True,
    is_options_exercise: bool = False, allow_unconfigured: bool = False,
    strict_reference_data: bool = False,
) -> dict[str, Any]
calculate_round_trip(
    legs: Iterable[dict[str, Any]], *, allow_unconfigured: bool = False,
) -> dict[str, Any]
transaction_cost_profile(
    config: dict[str, Any] | None = None, *, as_of: date | None = None,
) -> dict[str, Any]
calculate_charges(
    turnover: float, *, side: str, config: dict[str, Any] | None = None,
    provider_charges: dict[str, Any] | None = None,
) -> dict[str, float]
```

`ChargeConfigurationError` is raised for incomplete dated schedules by default.
Callers must explicitly pass `allow_unconfigured=True` for a diagnostic result;
it has `total=None`, `cost_basis="UNCONFIGURED"`, and warnings, never a
success-shaped zero total. The legacy `financial.calculate_published_charges`
wrapper preserves its signature and now also defaults
`allow_unconfigured=False`. This intentional stricter default is recorded in
`docs/BREAKING_CHANGES.md`.

The existing Upstox and risk adapter signatures remain available:

```python
calculate_execution_charges(
    *, side, quantity, price, product="OPTIONS", instrument_type="options",
    exchange="NSE", timestamp=None, is_options_exercise=False,
    is_delivery_sell=False, order_count=1,
) -> StatutoryChargesBreakdown
calculate_roundtrip_charges(
    *, entry_side, quantity, entry_price, exit_price, product="OPTIONS",
    instrument_type="options", exchange="NSE", entry_time=None, exit_time=None,
    timestamp=None, is_delivery_sell=False,
) -> StatutoryChargesBreakdown
ChargeCalculator.calculate_entry_charges(*, side, quantity, price,
    product="OPTIONS", instrument_type="options", exchange="NSE",
    timestamp=None) -> ChargeBreakdown
ChargeCalculator.calculate_exit_charges(*, side, quantity, price,
    product="OPTIONS", instrument_type="options", exchange="NSE",
    timestamp=None, is_delivery_sell=False) -> ChargeBreakdown
ChargeCalculator.calculate_roundtrip(*, entry_side, quantity, entry_price,
    exit_price, product="OPTIONS", instrument_type="options", exchange="NSE",
    entry_time=None, exit_time=None, is_delivery_sell=False) -> ChargeBreakdown
```

`backend.app.backtest.financial` remains a compatibility module exporting
`calculate_charges`, `calculate_published_charges`, `combine_cost_bases`,
`published_charge_profile`, `transaction_cost_profile`,
`performance_metrics`, and `calculate_margin_requirement`. It also retains
`CHARGE_FIELDS`, `CHARGE_PROFILE_METADATA`, and
`UPSTOX_CHARGE_PROFILE_PATH`.

### Slippage, analytics, margin, and enums

```python
SlippageModel(
    mode="fixed_points", value=0.0, min_tick=0.05, spread_k=0.5,
    floor_points=0.0, per_side=True,
)
apply_slippage(side: str, reference_price: float, *,
               quote: dict[str, Any] | None = None,
               model: SlippageModel) -> float
slippage_cost(*, entry_fill: float, exit_fill: float, market_entry: float,
              market_exit: float, quantity: float) -> float
performance_metrics(
    profits: list[float], equity: list[float], initial: float, *,
    daily_equity: list[float] | None = None,
    trade_durations_seconds: list[float] | None = None,
) -> dict[str, Any]
calculate_margin_requirement(
    legs: list[dict[str, Any]], *, spot: float | None = None,
    config: dict[str, Any] | None = None,
    provider_margin: dict[str, Any] | None = None,
) -> dict[str, Any]
ExitReason.display_label(self) -> str
to_db_exit_reason(reason: ExitReason) -> ExitReasonEnum
is_actual_quote_provenance(value: str | enum.Enum | None) -> bool
```

The `SlippageModel` module supports `fixed_points`, `percent`, and
`spread_based`; the current root Algoverse compatibility path integrates
legacy numeric values as `fixed_points`. Wiring all modes into the unified
engine is deferred to Group 5. `financial.performance_metrics` re-exports the
shared implementation. The compatibility margin function reports
unconfigured legs rather than fabricating historical margin.

`backtest.ALGOVERSE_TEMPLATES` remains importable as an alias to the centralized
template registry. Existing engine and API response keys remain compatible;
no frontend response contract changed in this group.

## Configuration keys and defaults

| Scope / key | Default or rule |
|---|---|
| Strategy `schema_version` | `2` |
| Strategy `instrument`, `timeframe` | Required |
| Strategy `strategy_type`, `mode`, `pricing_mode` | `intraday`, `backtest`, `historical` |
| Strategy `engine_version`, id/name/description/run/folder/segment | `None` |
| Strategy `from_date`, `to_date`, `days`, `capital` | `None` |
| Strategy `slippage` | `fixed_points`, value `0.05`, tick `0.05`, spread_k `0.5`, floor `0`, per-side `true` |
| Strategy `fill_timing` | `next_open`, latency `0` seconds |
| Strategy `trading_window` | `09:15`–`15:15`, `days_of_week=None` |
| `exit_rules` | All point thresholds, reward/risk, holding limit, square-off, and fixed trail are `None` |
| Case / leg stop and target percentages/points | `None` (disabled); `sl_type` and `tp_type` default to `pct`; leg `lots=1` |
| `features` | Cooldown/breathing `0`; move-to-cost and trailing disabled; trigger `15%`, trail activation `10%`, trail step `5%` |
| `risk_management` | Transaction limit, daily profit/loss, transaction SL/TP are `None`; daily limits are positive magnitudes |
| `position_sizing` | `fixed_lots`, lots/pct/risk percent `None`, direction `BOTH` |
| `reentry_policy` | Disabled; max reentries/cooldown `0`; trigger `none` |
| `transaction_costs` | Exchange/profile/source/dates and individual rates `None`; execution templates must provide exchange |
| `margin_model` | Profile/source/dates and per-lot/percent values `None` |
| `execution_assumptions` | Market fill, partial fills disabled, next-bar fill enabled, include exit bar enabled |
| `data_requirements` | Historical true; live/volume/options false; timeframe list empty |
| `strategy_metadata` | Optional descriptive/acknowledgement fields default `None` |
| Case fields | Priority `0`; `entry_when` and `exit_when` empty; at least one case and legs required |

Pricing modes are `historical`, `historical_with_synthetic_fallback`, and
`live_quotes`; incompatible mode combinations are rejected. V1 migration maps
legacy numeric slippage to fixed points, maps legacy stop/target points to
underlying or premium exits by strategy legs, converts negative daily-limit
magnitudes with warnings, and normalizes legacy re-entry fields. Missing stop
and target values remain disabled rather than acquiring numeric defaults.

## Reference data, DB, and owner verification

These shipped files contain explicit verification metadata. Effective-dated
lot-size, strike-step, and expiry record lists are empty; unknown facts therefore
fail lookup instead of using fabricated values. Calendar session defaults are
also marked unverified. `STRICT_REFERENCE_DATA=true` blocks startup/use while
these inputs remain unverified.

- `backend/app/market/data/nse_holidays_2026.json`
- `backend/app/market/data/bse_holidays_2026.json`
- `backend/app/market/data/expiry_rules.json`
- `backend/app/market/data/lot_sizes.json`
- `backend/app/market/data/strike_steps.json`
- `backend/app/backtest/charge_profiles/upstox_2026_11_14.json`

The owner must verify official exchange holidays and special sessions, expiry
weekdays/effective periods, Upstox lot-size and strike-step histories, and the
dated transaction-charge profile, including its GST base and STT/fee rates.
These same items are listed in `docs/OPEN_ITEMS.md`; current rates are not
approved for real-money estimates.

No DB schema changed. The configured database is SQLite and the persisted
`exit_reason` field is string-backed without a database CHECK constraint.
New enum mapping is covered by
`test_new_exit_reasons_read_from_existing_sqlite_enum_columns` and
`test_exit_reason_enum_has_total_db_mapping_and_display_labels`. No repository
Alembic config exists; an upgrade/downgrade migration would be unjustified
without a DDL change.

## Defects, verification, and deferrals

- Fixed in Group 1: D11, D12, D23, D46, D48, D81, and D101. Regression evidence
  is in `test_group1_foundation.py`,
  `test_financial_calculations.py`, and
  `test_canonical_strategy_contract.py`.
- D12 now also proves the legacy financial shim requires an explicit
  `allow_unconfigured=True` opt-in.
- D10 (backtest/paper slippage units) remains confirmed and is assigned to
  Group 3. Paper fill-depth, margin, risk-guard, analytics, indicator and full
  lifecycle convergence remain in their assigned later groups.
- Group 1 made only bounded compatibility changes in the root engine,
  strategy runtime, optimizer, and backtest router. Group 5 owns replacement of
  the legacy execution path; Group 8 owns remaining router/frontend migrations.
- No request credentials were used. The root Upstox probe requires an
  owner-supplied token and is not part of the backend test suite.

## Validation record

| Check | Result |
|---|---|
| Group 1 focused tests | 62 passed, 54 subtests passed |
| Full backend suite | 544 passed, 3 unchanged baseline failures, 1 warning, 64 subtests passed |
| Frontend tests | 11 files / 41 tests passed |
| Frontend build / TypeScript | Passed |
| Ruff, Group 1 core modules and tests | Passed |
| mypy, 9 Group 1 core modules with import following skipped | Passed |
| Repository-wide Ruff | Not clean: 1,016 diagnostics; no project config or baseline |
| Broad mypy invocation | Not clean: 418 errors in 32 files; no project config or baseline |
| ESLint | Not configured; no `lint` script |
| `git diff --check` | Run before Group 1 commit |
