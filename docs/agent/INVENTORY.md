# StockLab Phase 0 inventory

## Scope and method

Repository root: `C:\Users\anand\Desktop\stock\stocklab` (Git repository). Discovery
excluded `.git`, `backend/.venv`, `frontend/node_modules`, build output, bytecode,
pytest caches, and the contents of local databases and market-data archives. No
`.env` file contents or credentials were inspected.

The complete Group 0 and Groups 1–9 specifications and the defect seed were read
before production changes. Searches covered strategy lifecycle, exits, risk,
charges, pricing/provenance, conditions, indicators, analytics, expiry/calendar,
API consumers, and the frontend report. The findings below are a code-based
inventory, not an assertion that the unimplemented Groups 1–9 have passed.

## Repository census

```text
stocklab/
├── .github/plans/                 Existing plan/checkpoint YAML; no workflows
├── backend/
│   ├── app/
│   │   ├── ai/                    Context, strategy generation, tools, jobs
│   │   ├── api/                   FastAPI routers (11 modules)
│   │   ├── backtest/              Pine backtest engine and financial helpers
│   │   ├── core/                  Settings, databases, workers, websocket
│   │   ├── execution/             Paper/runtime/broker execution (8 modules)
│   │   ├── indicators/            Indicator engine and indicator families
│   │   ├── market_data/           Providers, Upstox, archives, snapshots
│   │   ├── models/                SQLAlchemy models and enums
│   │   ├── optimization/          Jobs, runner, caches, robustness
│   │   ├── risk/                  Margin, risk, charge and guard modules
│   │   ├── schemas/
│   │   ├── strategies/            Strategy engine, registry, templates, schema
│   │   └── main.py
│   ├── tests/                     44 Python test modules
│   ├── data/                      Candle archives and metadata snapshots
│   ├── scripts/                   Provider probe
│   ├── requirements.txt
│   └── run.py and archive/profile scripts
├── data/                          Archive jobs and candle archives (454 files)
├── deploy/                        Service and nginx deployment files
├── docs/
│   ├── agent/                     Group 0–9 specs and inventory/report artifacts
│   └── existing architecture, contract, and optimization reports
├── frontend/
│   ├── src/
│   │   ├── components/ hooks/ pages/ services/ stores/ types/ utils/
│   │   └── 45 TypeScript/TSX/CSS files; 11 Vitest files
│   ├── package.json / package-lock.json
│   ├── tsconfig.json / tsconfig.node.json
│   └── vite.config.ts
└── root-level engine, DB, diagnostics, and run scripts; local DB/report artifacts
```

`backend/app` contains 109 Python modules. `backend/data` contains 3,441 files,
primarily market-data artifacts; those files were counted but not individually
read. The root `data` directory contains 454 files. The repository has no
`backend/alembic`, migration directory, or repository-local `alembic.ini`.
`C:\Users\anand\Desktop\stock\alembic.ini` is a parent-workspace file outside this
Git repository and is not a migration configuration for this project. The
repository has no `pyproject.toml`, pytest config, Ruff/mypy/Pyright config,
ESLint config, or GitHub Actions workflow.

## Dependencies and baseline commands

| Area | Manifest/config | Command | Baseline |
|---|---|---|---|
| Backend dependencies | `backend/requirements.txt` (runtime packages only) | `.\backend\.venv\Scripts\python.exe -m pytest backend\tests -q` from repo root | 521 passed, 3 failed, 1 warning, 38 subtests passed; 523.11s |
| Backend quality | No declared Ruff/mypy/Pyright dependencies or config | No project command available | Ruff, mypy, and Alembic modules are absent from `backend/.venv` |
| Frontend tests | `frontend/package.json`; Vitest via Vite config | `npm test` from `frontend/` | 11 files, 41 tests passed; 12.41s |
| Frontend typecheck/build | Strict `frontend/tsconfig.json`; Vite 5 | `npm run build` from `frontend/` | `tsc` and Vite build passed; 2,080 modules transformed; 41.74s |
| Frontend lint | No ESLint dependency/config/script | None | Not configured |
| Migrations | No repo-local Alembic configuration/history | None | Not configured |

`backend/requirements.txt` does not include pytest or static-analysis tools. The
existing `backend/.venv` is Python 3.11.5 with pytest 9.2.0. An initial run with
the global Python 3.13 environment was not used as the baseline: its installed
Starlette 1.10.0 is incompatible with the installed FastAPI router API, producing
collection errors. The test run above uses the repository virtualenv.

### Backend baseline (project virtualenv)

Command: `.\backend\.venv\Scripts\python.exe -m pytest backend\tests -q`

**Completed:** 521 passed, 3 failed, 1 warning, and 38 subtests passed in
523.11 seconds (8m 43s). The command exited with code 1. Failures are retained as
baseline failures, not silently fixed:

1. `backend/tests/test_algoverse_position_lifecycle.py::test_reentry_cooldown_starts_on_a_later_candle` — two trades and expected entry
   times were produced, but no rejection reason contains `"cooldown blocked"`.
2. `backend/tests/test_optimization_api.py::OptimizationApiTests::test_no_edge_search_pipeline_has_zero_recommendations_over_20_seeds` —
   validation segment `price_provenance` was `None`, expected
   `"ACTUAL_HISTORICAL"`.
3. `backend/tests/test_optimization_api.py::OptimizationApiTests::test_validation_estimate_run_and_result_fetch_are_archive_only` —
   archived result `price_provenance` was `None`, expected `"ACTUAL_HISTORICAL"`.

The only reported warning was Pydantic's deprecation warning for class-based
`Config` in `backend/.venv/Lib/site-packages/pydantic/_internal/_config.py`.

### Frontend baseline

- `npm test`: 11/11 test files and 41/41 tests passed, duration 12.41 seconds.
- `npm run build`: TypeScript check and Vite production build passed, duration
  41.74 seconds.
- No ESLint command exists in the frontend package.

## Implementation and duplicate map

| Concern | Real implementation(s) | Duplication / finding |
|---|---|---|
| Strategy execution engines | Root `algoverse_unified_engine.py`; `backend/app/backtest/engine.py`; `backend/app/strategies/engine.py`; `backend/app/execution/paper_engine.py` | Separate Algoverse, Pine, generic-strategy, and paper paths. Lifecycle is not one shared engine. |
| Algoverse conditions | `algoverse_unified_engine.py:530-926`; `backend/app/strategies/condition_registry.py`; `backend/app/strategies/canonical_schema.py` | Per-row condition evaluation, schema validation, and operator logic are split. Legacy AND/OR evaluation is left-to-right. |
| Position/SL/TP/trailing/re-entry | `algoverse_unified_engine.py:1100-2300, 2630-3235`; `backend/app/execution/strategy_runtime.py:1600-2030, 2510-3200`; `backend/app/execution/paper_execution.py` | Similar behavior is present in multiple separate pathways; configuration/default differences remain. |
| Fees/charges | `backend/app/backtest/financial.py:43-263`; `backend/app/execution/upstox_charge_calculator.py`; `backend/app/risk/charge_calculator.py`; paper and broker execution callers | Three independent fee calculators. `financial.py` loads a dated JSON profile; the other calculators maintain separate formulas/effective-date logic. |
| Slippage/fills | `algoverse_unified_engine.py:245, 1330-1415, 3030-3190`; `backend/app/execution/paper_pricing.py:137-418`; `backend/app/execution/paper_execution.py` | Backtest absolute and percentage interpretations differ; paper pricing uses top-of-book or an LTP percentage fallback. |
| Margin/risk | `backend/app/risk/margin_calculator.py`; `risk_calculator.py`; `risk_guard.py`; `execution/paper_execution.py`; `execution/strategy_runtime.py` | Margin estimation, risk guard, and entry/fill paths are distinct. Risk guard state is mutable. |
| Indicators | `backend/app/indicators/engine.py`; `registry.py`; `trend.py`, `momentum.py`, `volatility.py`, `volume.py`, `price_action.py`; root Algoverse helper code | Engine is the main configured-series implementation. The Algoverse file contains a separate RSI recomputation and an unused `compute_supertrend` helper. |
| Calendar/expiry/lot sizes | `backend/app/market_data/live_candles.py:103-110`; `backend/app/market_data/upstox_derivatives.py`; root Algoverse static tables | Provider-listed expiries exist; no shared exchange calendar or effective-dated lot/strike data API exists. Session-open helper uses weekday and clock only. |
| Analytics | `backend/app/backtest/financial.py:519-580`; root Algoverse `_compile_analytics` at `3270+`; `backend/app/backtest/engine.py`; `backend/app/api/backtest.py`; `backend/app/api/portfolio.py`; risk calculator | Metrics and fallback semantics are independently computed in multiple modules. |
| PDF/reporting | `frontend/src/utils/strategyReport.ts`; consumed by `components/AlgoverseStudio.tsx` and `pages/Strategies.tsx` | The report helper owns jsPDF generation; no separate PDF module exists. Several fallback labels/numbers are rendered as facts. |
| Config and response consumers | `canonical_schema.py`; Algoverse engine; `execution/strategy_runtime.py`; `api/backtest.py`; AI and optimization modules; frontend report, `AlgoverseStudio.tsx`, `Strategies.tsx`, `Portfolio.tsx`, `Optimization.tsx` | Schema, runtime, API, optimization, and frontend each interpret subsets of strategy/output data. |

## Contract graph and compatibility callers

```text
API backtest / optimization / archive builder / runtime
  -> root AlgoverseEngine
     -> indicators + condition_registry + canonical_schema
     -> UpstoxDerivativesData / historical candle & metadata providers
     -> backtest.financial charge and metric helpers
     -> result keys / open_position / trade lifecycle

API /run -> backend/app/backtest/engine.py (Pine path)
Paper runtime -> AlgoverseEngine + PaperExecutionService -> RiskGuard,
                 paper_pricing, database models, websocket/API
Broker service -> UpstoxOrderService + risk.ChargeCalculator
Frontend API consumers -> AlgoverseStudio / pages / strategyReport.ts (jsPDF)
```

| Public symbol/contract | Definition | External callers found |
|---|---|---|
| `AlgoverseEngine`, `AlgoverseEngine.run()` | Root `algoverse_unified_engine.py` | `api/backtest.py`, `api/optimization.py`, `optimization/runner.py`, `optimization/profiling.py`, `market_data/archive_builder.py`, `backend/benchmark_archived_replay.py`, `backend/profile_archived_backtest.py`, and backend tests |
| `PreparedSignalReplay`, `prepare_signal_replay()` | Root engine | `run()` accepts it; no external `PreparedSignalReplay` import found. Keep the public type and method compatible. |
| `condition_uses_volume_data()` | Root engine | `api/backtest.py`, `execution/strategy_runtime.py`, and root engine |
| `calculate_published_charges()` | `backend/app/backtest/financial.py` | Root engine and `backend/tests/test_financial_calculations.py` |
| `performance_metrics()` | `backend/app/backtest/financial.py` | Root engine, optimization profiling wrapper, and financial tests |
| `RiskGuard` / `evaluate_order()` | `backend/app/risk/risk_guard.py` | `PaperExecutionService` and risk tests |
| `PaperExecutionService` | `backend/app/execution/paper_execution.py` | `StrategyRuntimeService`; entry/exit tests |
| `evaluate_order_fill()` | `backend/app/execution/paper_pricing.py` | Paper executor entry/exit and paper-pricing tests |
| `ExitReasonEnum` / `_exit_reason()` | `backend/app/models/enums.py`; runtime helper | Runtime DB trade persistence and API/model consumers |
| `downloadStrategyReport()` | `frontend/src/utils/strategyReport.ts` | `components/AlgoverseStudio.tsx`, `pages/Strategies.tsx` |
| Result keys (`profit_factor`, `sharpe_ratio`, `analytics`, `equity_curve`, `drawdown_days`, streaks, provenance) | Engine, backtest API, analytics builders | `AlgoverseStudio.tsx`, `strategyReport.ts`, `Strategies.tsx`, `Portfolio.tsx`, `Optimization.tsx`; backend AI/optimization consumers |

## Specification-name to real-file map

| Specification reference | Repository mapping / difference |
|---|---|
| `algoverse_unified_engine.py` | Repository-root `algoverse_unified_engine.py` (not under `backend/app`). |
| Backtest router | `backend/app/api/backtest.py`; it still owns a separate five-template literal in addition to `backend/app/strategies/algoverse_templates.py`. |
| Strategies router | `backend/app/api/strategies.py`. |
| Indicators engine/registry | `backend/app/indicators/engine.py` and `backend/app/indicators/registry.py`; indicator algorithms are also split into sibling modules. |
| Canonical schema and condition registry | `backend/app/strategies/canonical_schema.py` and `condition_registry.py`. |
| Derivative provider | `backend/app/market_data/upstox_derivatives.py`; already resolves provider-listed contract metadata, but also contains synthetic pricing and timestamp inference. |
| Runtime/executor/pricing | `backend/app/execution/strategy_runtime.py`, `paper_execution.py`, and `paper_pricing.py`. |
| Existing financial module | `backend/app/backtest/financial.py`; no `backend/app/analytics/` exists yet. |
| Existing jsPDF report | `frontend/src/utils/strategyReport.ts`; no separate PDF directory/module. |
| Test roots | Backend tests are `backend/tests/` (44 modules), not root `tests/`. Existing frontend Vitest files are under `frontend/src/`. |
| Handoffs and golden/parity/property/perf tests | `docs/handoff/`, `tests/golden/`, `tests/parity/`, `tests/property/`, and `tests/perf/` do not exist. Create repository-aligned paths during their planned groups. |
| Alembic configuration and migrations | No in-repository Alembic configuration or migration history exists. Do not rely on the parent-workspace `alembic.ini`. |
| Market facts | No shared calendar, expiry-rule, lot-size, strike-step, or margin-parameter data package exists. |

## Phase 0 audit limits

The seed was traced against real source locations and a separate pattern audit
identified the additional D100+ findings in `DEFECT_REGISTER.md`. This discovery
did not include external exchange circulars, owner-specific reference values,
credentials, or financial/legal approval. Those remain explicit owner items.
`docs/OPEN_ITEMS.md` records all known facts that must be verified before trusting
paper/backtest output with real money.
