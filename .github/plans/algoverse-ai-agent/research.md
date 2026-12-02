# Algoverse AI Agent — Codebase Assessment and Decisions

**Assessment date**: 2026-11-11  
**Source**: User-provided “MASTER DEVELOPMENT PROMPT — ALGO­VERSE AI AGENT” attachment (read-only snapshot)  
**Scope decision**: User selected single-operator scope; do not add login/authentication in this feature.

## Existing application shape

- Backend: FastAPI under `backend/app`, async SQLAlchemy, SQLite by default, Pydantic settings, and `Base.metadata.create_all()` at startup. No migration framework or authentication middleware/user model was found.
- Frontend: React 18 + TypeScript + Vite SPA, React Router, Tailwind, and Zustand. The main navigation is registered in `frontend/src/components/Layout.tsx`; page routes are in `frontend/src/App.tsx`.
- Existing strategy editor: `frontend/src/components/AlgoverseStudio.tsx`, embedded in `frontend/src/pages/Backtest.tsx`. It owns the JSON config shape, editor state, and `/api/backtest/run-algoverse` call.
- Strategy execution: `algoverse_unified_engine.py` evaluates strategy conditions and emits diagnostics. Its `_eval_condition`, `_condition_invalid_reason`, and `_build_condition_diagnostics` currently contain key condition semantics. Strategy templates are available from `/api/backtest/templates`.
- Indicator discovery: `backend/app/indicators/registry.py` holds parameter schemas/defaults; `backend/app/indicators/engine.py::indicator_registry()` exposes runtime metadata through `/api/market/indicators/registry`.
- Market and portfolio APIs already expose instruments, quotes/candles, option chain/expiry, positions/trades, and portfolio state. Some portfolio endpoints return static demo data; the agent must not represent those values as live account facts.
- Backtesting: `/api/backtest/run` and `/api/backtest/run-algoverse` execute existing backtest engines and return metrics/trades/charts. Algoverse execution is an in-process request/response path and does not persist complete results. Existing `BacktestRun`/`BacktestTrade` tables are not used by these endpoints.
- Optimization: no optimization service or job API was found. Implement a bounded search service that invokes the existing backtest engine; do not replace or reimplement quantitative calculations in the LLM layer.
- Paper trading: `/api/trading/positions` and `/api/trading/trades` are read endpoints. Strategy deployment can arm live execution only through separate guarded APIs; the AI tool registry must not expose live order placement or live deployment.
- Existing live updates use WebSockets, and the app has a shared Zustand market store, but no general application-context store, AI chat/configuration, tool registry, or agent job runner was found.
- Backend tests use `unittest`; frontend tests use Vitest. The Python requirements do not include an OpenAI-compatible client or an encryption library.
- The supplied `file_analytics.py` attachment is a snapshot of a simple paper-trade analytics router; it is not the current registered API. Its placeholder metrics are not a suitable source for AI backtest analysis.

## Decisions and assumptions for the plan

1. **Single operator**: Keep one shared local StockLab operator profile. Enforce tool/action permissions on the backend, but defer identity-based isolation of chats, preferences, and data until a real authentication/user system is introduced.
2. **Provider abstraction**: Use the OpenAI Python SDK with configurable `base_url` and model settings; Ollama is a configured provider, not a special-case architecture. Probe model availability and tool-calling support before enabling tool use.
3. **Credential protection**: Store provider API keys encrypted at rest using an environment-provided encryption key; settings APIs are write-only for the key and never return it. Do not persist it in browser storage or logs.
4. **Capability source of truth**: Extend existing indicator metadata and extract condition/operator metadata from the actual evaluator into one backend registry consumed by both AI context APIs and validation. Do not maintain a second AI-only catalogue.
5. **Strategy schema**: The editor currently owns a TypeScript shape and the Algoverse endpoint accepts a generic dictionary. Introduce a backend validation/schema contract that reflects supported engine fields, then have the editor and AI use that contract without breaking existing configs.
6. **Tool execution**: Register named, typed backend functions that call existing services or safe service wrappers. Never turn model output into shell execution, SQL, arbitrary outbound requests, or broker order calls.
7. **Jobs and persistence**: Use additive AI tables and a bounded in-process job manager appropriate to the existing single-process local app. Persist status/results/audit information; mark interrupted jobs failed on restart. A distributed task broker is outside this feature unless deployment changes.
8. **Optimization**: Start with deterministic seeded, bounded parameter search over explicitly declared optimizable fields. Each trial calls the existing backtest engine, records actual outputs, and is ranked using the user's selected objective. Do not add Optuna until measured workload justifies it.
9. **Validation splits**: Require a chronological train/validation/out-of-sample split for recommendations, with explicit insufficient-data outcomes. Never report in-sample performance as out-of-sample.
10. **No existing constitution/design package**: No project constitution, formal strategy schema, API-contract artifact, or topology artifact exists in the repository. This plan derives technical decisions from source inspection and lists its assumptions here; it does not claim that those missing artifacts already exist.

## Known gaps to preserve in implementation

- The condition language is implemented in the Algoverse evaluator, not yet as an independently versioned registry.
- Strategy creation/save endpoints and formal draft validation are not present in the current registered routers.
- Backtest and optimization histories are not currently queryable as complete persisted AI research runs.
- The application has no login or per-user data partitioning. The selected single-operator scope makes this an explicit limitation, not an implied security guarantee.
- Existing data providers can return incomplete data or fallback sources. Every market-data/backtest tool result must preserve source, date range, coverage, and fallback/warning metadata.
- Some requested analytics (e.g. Sortino, expectancy, consecutive losses, regime/time-of-day breakdown) are not all returned by the existing backtest response and must be computed from actual returned trades/equity points, or reported unavailable when inputs are missing.
