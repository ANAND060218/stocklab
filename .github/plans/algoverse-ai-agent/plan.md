# Implementation Plan: Algoverse AI Agent

**Date**: 2026-11-11 | **Spec**: User-provided Algoverse AI Agent master prompt (read-only attachment)  
**Assessment**: [research.md](./research.md)

## Summary

Add an application-aware AI agent to StockLab using a configurable OpenAI-compatible provider and registered, typed tools that call existing backend services. Ground strategy generation and capability discovery in the actual strategy evaluator, indicator registry, and templates. Persist conversations, tool audit events, jobs, and research results in additive SQLite tables. Run backtests and a bounded optimizer through the existing quantitative engines, never through LLM-generated calculations. Add a dedicated Algoverse AI workspace, settings view, context handoff to the Strategy Builder, and explicit approval gates for persistent changes.

The user selected a **single-operator** deployment assumption. Backend permissions remain mandatory, but authentication and per-user data isolation are not part of this feature. Live broker order placement and live strategy deployment are never exposed to the agent.

## Technical Context

**Language/Version**: Python 3.13 (observed runtime), React 18, TypeScript 5.3  
**Primary Dependencies**: FastAPI, Pydantic Settings, SQLAlchemy async, SQLite, React Router, Zustand, Vitest; add the OpenAI Python SDK and a maintained encryption package for encrypted provider credentials.  
**Storage**: Existing SQLite database and SQLAlchemy models; add AI-specific tables without changing existing trading/backtest tables where possible. Startup currently uses `Base.metadata.create_all()`; no migration framework was found.  
**Testing**: Python `unittest`; Vitest for frontend. Add isolated provider/tool/job tests and UI tests for streaming, approval, errors, and result renderers.  
**Target Platform**: Existing local StockLab FastAPI + React SPA deployment.  
**Performance Goals**: Stream text/tool events as produced; run long backtests and optimization trials as cancellable jobs; cap context and tool output with pagination/summaries. No numerical latency targets were specified.  
**Constraints**: Reuse `algoverse_unified_engine.py`, `backend/app/indicators/engine.py`, `/api/backtest/run-algoverse`, existing market/option/portfolio/trading services, and templates. Preserve provider/data provenance. Do not execute arbitrary model-generated code, SQL, shell commands, or URLs. Do not expose live broker order operations. Never treat LLM-generated metrics as computed results.

## Constitution Check

No project `constitution.md` or equivalent project rules file was found. The following checks are therefore derived from the user prompt and existing code contracts:

| Principle | Result | Plan evidence |
|---|---|---|
| Reuse existing quantitative calculations | PASS | AI tools call existing backtest/indicator/option services; optimizer invokes the same backtest service. |
| Capabilities reflect actual application support | PASS | Runtime context is assembled from shared registries, validators, templates, and route/service capabilities. Unsupported features are reported, not invented. |
| Prevent unauthorized state changes | PASS | Backend permission checks and approval records gate persistent strategy saves and paper-session activation; live trading tools are absent. |
| Preserve original strategy configs | PASS | Generated improvements are immutable drafts/new versions; saving requires approval. |
| Data and result provenance | PASS | Tool/research results include provider, coverage, fallback, and validation-split metadata; unsupported metrics remain unavailable. |
| Per-user data isolation | DEFERRED BY USER SCOPE | Single operator selected. No authentication exists; adding user isolation requires a separate identity feature. |

## Applied Guidelines

No source-to-target migration is requested and no matching migration guideline is applicable. Plan decisions follow the existing FastAPI router, Pydantic Settings, SQLAlchemy model, React Router, and Zustand patterns found in the repository. See [research.md](./research.md) for source evidence and limitations.

## Implementation Steps

### Phase 1 — Setup and foundational persistence

#### Step 1.1: Add secure AI provider configuration
- **Requirements**: REQ-001, REQ-009, REQ-011
- **Design inputs**: [research.md](./research.md), existing `backend/app/core/config.py`, `.env.example`
- **Description**: Add provider base URL, model, temperature, token limit, timeout, streaming/tool-call flags, and an encryption-key setting. Add the compatible client and credential-encryption dependencies. API keys are encrypted at rest; settings reads return only a configured indicator/masked value. Validate provider URLs at the settings boundary, allow an explicitly configured local Ollama endpoint, reject URL credentials and unsafe redirect behavior, and never permit model tool arguments to modify provider URLs.
- **Tasks**:
  - [ ] T001 [Plan:1.1] Add OpenAI-compatible client and credential-encryption dependencies to `backend/requirements.txt`.
  - [ ] T002 [Plan:1.1] Add validated AI provider/encryption settings to `backend/app/core/config.py` and safe placeholders/documentation to `.env.example`.
  - [ ] T003 [Plan:1.1] Define provider URL validation and secret redaction rules in `backend/app/ai/provider_config.py`.

#### Step 1.2: Add additive AI persistence models
- **Requirements**: REQ-002, REQ-005, REQ-009, REQ-010, REQ-012
- **Design inputs**: [research.md](./research.md), `backend/app/models/models_strategy.py`, `backend/app/models/models_backtest.py`
- **Description**: Persist the single operator’s settings, conversations/messages, tool invocations, approval records, jobs, research runs, and optimization trials. Keep payloads bounded and avoid storing provider secrets in plaintext. Prefer new tables over schema changes to existing strategy/trading data.
- **Tasks**:
  - [ ] T004 [Plan:1.2] Add SQLAlchemy AI settings, conversation, message, tool-audit, approval, job, research-run, and optimization-trial models in `backend/app/models/models_ai.py`.
  - [ ] T005 [Plan:1.2] Export AI models from `backend/app/models/__init__.py` so startup `Base.metadata.create_all()` creates the additive tables.
  - [ ] T006 [Plan:1.2] Add model-level persistence and JSON round-trip tests in `backend/tests/test_ai_models.py`.

#### Step 1.3: Establish AI service/lifecycle boundaries
- **Requirements**: REQ-002, REQ-005, REQ-012, REQ-014
- **Design inputs**: `backend/app/main.py`, `backend/app/core/db.py`
- **Description**: Add an `backend/app/ai/` package for provider, context, tools, permissions, orchestration, jobs, and optimization services. Wire service startup/shutdown through FastAPI lifespan and use database sessions through existing async session helpers.
- **Tasks**:
  - [ ] T007 [Plan:1.3] Create typed AI service interfaces and package exports under `backend/app/ai/`.
  - [ ] T008 [Plan:1.3] Initialize and shut down AI job/provider resources in `backend/app/main.py` without changing existing strategy-runtime lifecycle.

### Phase 2 — Dynamic capability and strategy contracts

#### Step 2.1: Make strategy and condition capabilities discoverable from the evaluator
- **Requirements**: REQ-003, REQ-004, REQ-006
- **Design inputs**: `algoverse_unified_engine.py`, `backend/app/indicators/engine.py`, `backend/app/indicators/registry.py`, `frontend/src/components/AlgoverseStudio.tsx`
- **Description**: Extract the actual supported condition fields/operators, RHS forms, offsets/lookbacks, AND/OR behavior, and nested-group support into a backend-owned registry used by evaluator validation and AI context. Define a backend strategy configuration validation/schema contract that reflects supported top-level fields, cases, legs, risk settings, and indicator configs. Keep old configs compatible; reject unsupported fields/operators with actionable errors rather than silently normalizing them.
- **Tasks**:
  - [ ] T009 [Plan:2.1] Define condition/operator metadata from current evaluator semantics in `backend/app/strategies/condition_registry.py`.
  - [ ] T010 [Plan:2.1] Refactor `algoverse_unified_engine.py` condition validation/evaluation metadata access to use the shared registry while preserving current behavior.
  - [ ] T011 [Plan:2.1] Add backend strategy/case/condition/leg schema and validation helpers in `backend/app/strategies/config_schema.py`.
  - [ ] T012 [Plan:2.1] Add compatibility tests for existing template conditions and rejection tests for unsupported conditions in `backend/tests/test_strategy_config_schema.py`.

#### Step 2.2: Add versioned dynamic capability/context APIs
- **Requirements**: REQ-003, REQ-005, REQ-010
- **Design inputs**: `backend/app/indicators/engine.py::indicator_registry`, `backend/app/strategies/algoverse_templates.py`, `/api/market`, `/api/backtest/templates`
- **Description**: Expose capability metadata assembled from canonical registries/services: strategy schema/types/templates, indicators and limitations, condition operators, tools, market instruments/timeframes/data availability, option expiries/contracts/Greeks, and supported backtest/analytics operations. Include a stable schema version/hash and validators so clients can refresh stale context. Carry data-source and approximation warnings into context.
- **Tasks**:
  - [ ] T013 [Plan:2.2] Implement runtime capability aggregation/versioning in `backend/app/ai/context.py`.
  - [ ] T014 [Plan:2.2] Add `/api/ai/context`, `/api/ai/capabilities`, `/api/ai/strategy-schema`, `/api/ai/indicators`, and `/api/ai/conditions` routes in `backend/app/api/ai.py`.
  - [ ] T015 [Plan:2.2] Include current registered templates, instruments, timeframes, options/data limitations, and explicit unavailable-operation metadata in the context response.
  - [ ] T016 [Plan:2.2] Add API tests proving capability responses change with registry/template changes and contain no manually duplicated indicator list in `backend/tests/test_ai_context.py`.

### Phase 3 — Provider, conversation, and controlled orchestration

#### Step 3.1: Implement the configurable OpenAI-compatible provider
- **Requirements**: REQ-001
- **Design inputs**: [research.md](./research.md), `backend/app/core/config.py`
- **Description**: Create a provider adapter for model listing, connection checks, structured output, streaming, and tool-call responses. Decrypt credentials only for outbound requests; redact errors/logs; apply configured timeout/token/temperature values. Handle connection, unsupported API, invalid response, and rate-limit errors explicitly.
- **Tasks**:
  - [ ] T017 [US1] [Plan:3.1] Implement OpenAI-compatible client adapter and structured error types in `backend/app/ai/provider.py`.
  - [ ] T018 [US1] [Plan:3.1] Add provider/model availability and safe connection tests in `backend/app/ai/provider.py` and `backend/tests/test_ai_provider.py`.

#### Step 3.2: Implement model tool-capability probing
- **Requirements**: REQ-001, REQ-003
- **Design inputs**: Provider adapter and dynamic tool schemas from Phase 2
- **Description**: Add an explicit probe using a harmless read-only tool schema and validate whether the selected model returns a well-formed tool call. Report support separately from basic chat availability; disable tool execution until the probe succeeds or the operator explicitly retests after settings change.
- **Tasks**:
  - [ ] T019 [US1] [Plan:3.2] Implement tool-calling capability probe and persisted probe status in `backend/app/ai/provider.py` and `backend/app/models/models_ai.py`.
  - [ ] T020 [US1] [Plan:3.2] Add tests for models that support plain chat but reject/malformed tool calls in `backend/tests/test_ai_provider.py`.

#### Step 3.3: Persist conversations and stream the agent loop
- **Requirements**: REQ-002, REQ-005, REQ-010, REQ-012
- **Design inputs**: AI persistence models; existing FastAPI streaming/WebSocket conventions
- **Description**: Implement conversation create/list/load/delete, bounded message history, user system instructions, message streaming, sequential tool-call/result cycles, and cancellation. Persist assistant/user messages and tool-call lifecycle events. Return structured result payloads alongside text. Enforce maximum turns, response size, tool count, timeout, and conversation context budgets.
- **Tasks**:
  - [ ] T021 [US1] [Plan:3.3] Implement conversation/message service, retention bounds, and context-window construction in `backend/app/ai/conversations.py`.
  - [ ] T022 [US1] [Plan:3.3] Implement streaming agent/tool-call orchestration and cancellation in `backend/app/ai/orchestrator.py`.
  - [ ] T023 [US1] [Plan:3.3] Add conversation CRUD, message stream, and cancellation endpoints in `backend/app/api/ai.py`.
  - [ ] T024 [US1] [Plan:3.3] Add tests for multi-turn history, streamed tool cycles, context truncation, cancellation, and provider failures in `backend/tests/test_ai_conversations.py`.

#### Step 3.4: Enforce permissions, approval, and audit on the server
- **Requirements**: REQ-005, REQ-009, REQ-011, REQ-014
- **Design inputs**: User’s single-operator decision; existing strategy deploy guard patterns in `backend/app/api/strategies.py`
- **Description**: Define read-only, draft, backtest, optimization, persistent-save, and paper-activation permissions. Enforce them in the tool dispatcher rather than relying on prompts/UI. Persist approval requests/results and tool audit inputs/outputs with secret redaction. Default read-only/draft/backtest/optimization enabled, require explicit approval for persistent modifications and paper activation, and never register live order or live deployment tools.
- **Tasks**:
  - [ ] T025 [US1] [Plan:3.4] Implement backend permission policy and approval state transitions in `backend/app/ai/permissions.py`.
  - [ ] T026 [US1] [Plan:3.4] Add audit persistence/redaction around every tool execution in `backend/app/ai/tools.py`.
  - [ ] T027 [US1] [Plan:3.4] Add tests proving denied actions cannot run without server approval and live order tools are not registered in `backend/tests/test_ai_permissions.py`.

### Phase 4 — Application tools and strategy authoring

#### Step 4.1: Register safe tools that reuse application services
- **Requirements**: REQ-003, REQ-005, REQ-006, REQ-010
- **Design inputs**: `backend/app/api/market_data.py`, `backend/app/api/fundamentals.py`, `backend/app/api/portfolio.py`, `backend/app/api/trading.py`, `backend/app/api/strategies.py`
- **Description**: Add typed definitions and schemas for supported tools. Provide read tools for platform/portfolio state, instruments/quotes/candles/data coverage, indicators, option chain/expiry/contracts, saved/deployed strategies, paper positions/trades, and registered templates. Call existing domain services or extract reusable service functions; do not make internal HTTP calls to the app or expose demo/static data as verified account data. Page/pagination limits and source provenance are mandatory.
- **Tasks**:
  - [ ] T028 [US2] [Plan:4.1] Implement the single-source typed tool registry and schema generation in `backend/app/ai/tools.py`.
  - [ ] T029 [US2] [Plan:4.1] Add safe market, indicator, option, strategy, portfolio, and paper-read tools using existing services in `backend/app/ai/application_tools.py`.
  - [ ] T030 [US2] [Plan:4.1] Add tool contract tests for valid inputs, pagination, missing data, provenance, and explicit unsupported responses in `backend/tests/test_ai_tools.py`.

#### Step 4.2: Validate, explain, and create strategy drafts
- **Requirements**: REQ-004, REQ-005, REQ-006, REQ-011, REQ-014
- **Design inputs**: `backend/app/strategies/config_schema.py`, `algoverse_unified_engine.py`, `backend/app/strategies/algoverse_templates.py`
- **Description**: Add strategy validate/explain/compare/draft tools that first retrieve current capability metadata and validate generated JSON with the shared backend schema and existing engine diagnostics. Preserve the source configuration; drafts are separate immutable versions with diff/preview. Ask a follow-up instead of guessing when required values are missing. Persist a final version only after approval.
- **Tasks**:
  - [ ] T031 [US2] [Plan:4.2] Implement strategy validation, explanation, comparison, and draft/version services in `backend/app/ai/strategy_tools.py`.
  - [ ] T032 [US2] [Plan:4.2] Add draft, validate, and approved-save tool definitions with permissions in `backend/app/ai/application_tools.py`.
  - [ ] T033 [US2] [Plan:4.2] Add tests for current schema discovery, invalid field rejection, clarification cases, immutable original configs, and approval-required saves in `backend/tests/test_ai_strategy_tools.py`.

#### Step 4.3: Connect approved drafts to the existing Strategy Builder
- **Requirements**: REQ-004, REQ-013, REQ-014
- **Design inputs**: `frontend/src/components/AlgoverseStudio.tsx`, `frontend/src/pages/Backtest.tsx`
- **Description**: Provide a typed frontend action to preview and load a validated draft into the existing Strategy Builder. Loading is not saving; maintain the draft until the user explicitly saves or runs it, and do not replace the builder’s current config without confirmation.
- **Tasks**:
  - [ ] T034 [US2] [Plan:4.3] Add a validated strategy-draft handoff action to `frontend/src/components/AlgoverseStudio.tsx` and `frontend/src/pages/Backtest.tsx`.
  - [ ] T035 [US2] [Plan:4.3] Add frontend tests for preview, explicit load, cancellation, and preserving the current builder config.

### Phase 5 — Backtests, diagnostics, and evidence-based analytics

#### Step 5.1: Add persisted cancellable research jobs
- **Requirements**: REQ-005, REQ-006, REQ-010, REQ-012
- **Design inputs**: Existing request/response path in `backend/app/api/backtest.py`; AI job models
- **Description**: Add a bounded in-process job manager for long backtests/analysis, with persisted job ID/status/progress/result/error/cancel state, reproducible input snapshots, and shutdown/restart handling. Keep HTTP/UI responsive. Persist full research outputs separately or link to a reusable backtest artifact; do not claim that existing `BacktestRun` rows currently represent `/run-algoverse` executions.
- **Tasks**:
  - [ ] T036 [US3] [Plan:5.1] Implement AI research job lifecycle, progress updates, cancellation, and restart reconciliation in `backend/app/ai/jobs.py`.
  - [ ] T037 [US3] [Plan:5.1] Add job status/result/cancel routes and persist bounded result snapshots in `backend/app/api/ai.py` and `backend/app/models/models_ai.py`.
  - [ ] T038 [US3] [Plan:5.1] Add tests for successful, failed, cancelled, and interrupted jobs in `backend/tests/test_ai_jobs.py`.

#### Step 5.2: Call existing backtests and retain truthful results
- **Requirements**: REQ-005, REQ-006, REQ-008, REQ-012
- **Design inputs**: `backend/app/api/backtest.py::run_backtest`, `run_algoverse_strategy`, `algoverse_unified_engine.py`
- **Description**: Expose baseline backtest, result retrieval, trades, signals, diagnostics, equity curve, and monthly summaries as tools/jobs by calling the existing engines. Persist the exact configuration, code/engine version, requested/actual date range, data provider, pricing mode, fallback warnings, and returned results. Stop or flag runs when real historical option data are unavailable; never silently promote theoretical fallback to actual P&L.
- **Tasks**:
  - [ ] T039 [US3] [Plan:5.2] Extract reusable service entry points from `/api/backtest/run` and `/api/backtest/run-algoverse` without changing public response behavior.
  - [ ] T040 [US3] [Plan:5.2] Implement backtest/result/trade/signal/curve/monthly-summary tools in `backend/app/ai/application_tools.py`.
  - [ ] T041 [US3] [Plan:5.2] Add persistence and tests for data-source provenance, pricing warnings, result pagination, and reproducible request snapshots.

#### Step 5.3: Add actual trade and zero-signal diagnostics
- **Requirements**: REQ-006, REQ-008
- **Design inputs**: `algoverse_unified_engine.py::_build_condition_diagnostics`, existing backtest trade output
- **Description**: Expose evaluator diagnostics and condition-by-condition/crossover counts, candle and indicator availability, time-filter outcomes, contract availability, and recorded order/fill/exit reasons. Explain a trade only from available underlying/contract candles and actual recorded trade fields; return a clear limitation when a source is absent.
- **Tasks**:
  - [ ] T042 [US3] [Plan:5.3] Wrap evaluator diagnostics and missing-data/contract checks in focused application tools in `backend/app/ai/diagnostics.py`.
  - [ ] T043 [US3] [Plan:5.3] Add tests for zero-trade explanations, invalid indicator/warm-up data, time filters, and absent historical contracts in `backend/tests/test_ai_diagnostics.py`.

#### Step 5.4: Calculate requested metrics from actual trades
- **Requirements**: REQ-006, REQ-008
- **Design inputs**: Existing backtest result metrics and trade logs; supplied analytics snapshot is not the active router
- **Description**: Add deterministic analytics for gross/net profit, win rate, profit factor, drawdown, Sharpe/Sortino where series permit, expectancy, average win/loss, recovery factor, streaks, holding duration, monthly/time-of-day/regime breakdown, and costs/slippage. Validate edge cases and return metric availability/reasons instead of infinities or invented values.
- **Tasks**:
  - [ ] T044 [US3] [Plan:5.4] Implement deterministic result-analysis functions over actual equity/trade data in `backend/app/ai/analytics.py`.
  - [ ] T045 [US3] [Plan:5.4] Add formula/edge-case tests including no trades, zero losses, insufficient periods, and split-aware metrics in `backend/tests/test_ai_analytics.py`.

### Phase 6 — Bounded optimization and validation

#### Step 6.1: Discover optimizable strategy parameters
- **Requirements**: REQ-003, REQ-007, REQ-008
- **Design inputs**: Shared indicator/strategy schema and current backtest engine parameter handling
- **Description**: Define optimizability/ranges/steps/constraints on the canonical schemas for only fields the current engines actually consume. Include indicator periods/multipliers, supported thresholds, risk controls, and times where applicable. Reject unsupported fields and excessive search spaces; have the agent propose and explain a bounded search rather than search every parameter by default.
- **Tasks**:
  - [ ] T046 [US4] [Plan:6.1] Add optimizable metadata and cross-field constraints to shared indicator/strategy schemas in `backend/app/strategies/config_schema.py` and `backend/app/indicators/registry.py`.
  - [ ] T047 [US4] [Plan:6.1] Add search-space validation and budget estimation in `backend/app/ai/optimization.py`.

#### Step 6.2: Run reproducible optimization trials through the backtest engine
- **Requirements**: REQ-005, REQ-007, REQ-008, REQ-012
- **Design inputs**: Existing backtest service and research job manager
- **Description**: Implement seeded, bounded grid/random search with a configurable trial/time/data budget, cancellation, per-trial actual backtests, and persisted trial metrics/errors. Keep the LLM responsible for proposing/explaining a search space only; numerical execution and ranking remain deterministic code.
- **Tasks**:
  - [ ] T048 [US4] [Plan:6.2] Implement deterministic bounded trial generation, execution, progress, and cancellation in `backend/app/ai/optimization.py`.
  - [ ] T049 [US4] [Plan:6.2] Add optimization start/progress/trial/result tools and persist trials in the AI job/research tables.
  - [ ] T050 [US4] [Plan:6.2] Add tests for seeded reproducibility, budget limits, invalid parameters, trial failures, and cancellation in `backend/tests/test_ai_optimization.py`.

#### Step 6.3: Validate candidates out of sample and rank by explicit objective
- **Requirements**: REQ-007, REQ-008
- **Design inputs**: Optimization trial service, data coverage APIs, analytics functions
- **Description**: Split data chronologically into in-sample, validation, and out-of-sample windows; run candidate backtests separately per window; rank only under the selected explicit objective/risk constraints. Return fewer than five candidates if too few pass, explain degradation/robustness, and never treat in-sample rank as a recommendation by itself.
- **Tasks**:
  - [ ] T051 [US4] [Plan:6.3] Implement chronological walk-forward/out-of-sample evaluation and objective-based ranking in `backend/app/ai/optimization.py`.
  - [ ] T052 [US4] [Plan:6.3] Add tests for leakage-free splits, insufficient data, risk constraints, and correctly labeled result windows in `backend/tests/test_ai_optimization.py`.

### Phase 7 — Context-aware Algoverse AI experience

#### Step 7.1: Share the current application context
- **Requirements**: REQ-010, REQ-013
- **Design inputs**: Existing page-local state in `frontend/src/pages/MarketTerminal.tsx`, `Backtest.tsx`, `Strategies.tsx`, and `AlgoverseStudio.tsx`
- **Description**: Add a Zustand agent-context store for current route, strategy/draft, backtest/research job, instrument, timeframe/date filters, selected trade, and optimization job. Existing pages publish/clear their active IDs and filters; the backend still reloads authoritative data instead of trusting stale conversation text.
- **Tasks**:
  - [ ] T053 [US5] [Plan:7.1] Add typed agent application-context store in `frontend/src/stores/agentContextStore.ts`.
  - [ ] T054 [US5] [Plan:7.1] Publish active market, strategy, backtest, trade, and optimization context from their existing pages/components.

#### Step 7.2: Add the Algoverse AI chat workspace
- **Requirements**: REQ-002, REQ-010, REQ-013
- **Design inputs**: `frontend/src/App.tsx`, `frontend/src/components/Layout.tsx`, existing Tailwind page conventions
- **Description**: Add Algoverse AI navigation/routes, conversation history/new conversation, streamed messages, user instruction display/edit, cancellation, context-aware follow-ups, tool status/result cards, approval prompts, and readable provider/job failures. Render tool activity separately from assistant conclusions so actual evidence is clear.
- **Tasks**:
  - [ ] T055 [US5] [Plan:7.2] Add Algoverse AI routes and navigation in `frontend/src/App.tsx` and `frontend/src/components/Layout.tsx`.
  - [ ] T056 [US5] [Plan:7.2] Implement conversation list/chat/stream/cancel UI in `frontend/src/pages/AlgoverseAI.tsx`.
  - [ ] T057 [US5] [Plan:7.2] Implement typed streaming API client and conversation/job actions in `frontend/src/services/aiApi.ts`.

#### Step 7.3: Add settings, permissions, and system instructions
- **Requirements**: REQ-001, REQ-009, REQ-011, REQ-013
- **Design inputs**: Backend AI settings APIs and permission policy
- **Description**: Add provider URL/key/model/temperature/token/timeout/streaming/tool-call controls, model listing and connection/capability probe, custom instructions, optimization defaults, preferred instrument/timeframe/risk profile/data source, and permission toggles. Show the key only on entry; never load it into client storage. Clearly label single-operator shared settings and show that live trading is disabled/not available to AI.
- **Tasks**:
  - [ ] T058 [US5] [Plan:7.3] Add AI settings read/write/test/model/probe APIs in `backend/app/api/ai.py` using encrypted secret handling.
  - [ ] T059 [US5] [Plan:7.3] Implement settings and permission UI in `frontend/src/pages/AlgoverseAISettings.tsx`.
  - [ ] T060 [US5] [Plan:7.3] Add frontend settings navigation, masked-secret handling, and permission/error states without browser secret persistence.

#### Step 7.4: Render structured strategy, backtest, optimization, and trade results
- **Requirements**: REQ-002, REQ-004, REQ-008, REQ-013
- **Design inputs**: Existing Lightweight Charts dependency and structured tool outputs
- **Description**: Render validated strategy previews/diffs, backtest metric cards/charts, sortable optimization trial tables, per-trade entry/exit explanations, data provenance, and approval/load/compare actions inline in chat. Keep plain text available for ordinary questions.
- **Tasks**:
  - [ ] T061 [US5] [Plan:7.4] Implement typed structured-result renderers in `frontend/src/components/ai/AIResultCard.tsx`.
  - [ ] T062 [US5] [Plan:7.4] Add charts, comparison tables, trade explanations, source warnings, and draft-load actions to the chat workspace.
  - [ ] T063 [US5] [Plan:7.4] Add frontend component tests for structured outputs, unavailable metrics, warnings, and approval/load actions.

### Phase 8 — Acceptance, documentation, and completion gates

#### Step 8.1: Prove end-to-end capability with the acceptance scenarios
- **Requirements**: REQ-001 through REQ-014
- **Design inputs**: All user-provided final acceptance requests
- **Description**: Test the full tool loop with a deterministic fake OpenAI-compatible server/client and real StockLab services against isolated test data. Exercise all 13 supplied natural-language acceptance requests, including capability refresh, strategy validation, actual backtests, trade/zero-trade diagnostics, optimization, comparison, builder handoff, and newly registered indicators/conditions. Keep live orders inaccessible.
- **Tasks**:
  - [ ] T064 [US6] [Plan:8.1] Add end-to-end backend agent acceptance tests for the 13 prompt scenarios using a deterministic provider fixture.
  - [ ] T065 [US6] [Plan:8.1] Add an integration test that registers a new indicator/condition and verifies capability discovery and valid tool use.
  - [ ] T066 [US6] [Plan:8.1] Add regression coverage proving existing market, strategy, and backtest API contracts remain compatible.

#### Step 8.2: Document operation, limitations, and verification
- **Requirements**: REQ-001, REQ-003, REQ-007, REQ-009, REQ-011, REQ-014
- **Design inputs**: Provider settings, single-operator scope, runtime capabilities, acceptance results
- **Description**: Document Ollama and other OpenAI-compatible endpoint setup, encryption-key provisioning, model tool-call probing, supported tools, permission defaults, job behavior/restart limitations, data provenance and optimizer split labels, no-login single-operator constraint, and explicit lack of live-order tools.
- **Tasks**:
  - [ ] T067 [US6] [Plan:8.2] Update `README.md` and `COMPLETE_SYSTEM.md` with AI configuration, security/permission behavior, supported tools, limitations, and test commands.

## Project Structure

```text
backend/app/
  ai/
    provider.py
    provider_config.py
    context.py
    conversations.py
    orchestrator.py
    permissions.py
    tools.py
    application_tools.py
    strategy_tools.py
    diagnostics.py
    analytics.py
    jobs.py
    optimization.py
  api/ai.py
  models/models_ai.py
  strategies/
    condition_registry.py
    config_schema.py
frontend/src/
  pages/AlgoverseAI.tsx
  pages/AlgoverseAISettings.tsx
  components/ai/AIResultCard.tsx
  services/aiApi.ts
  stores/agentContextStore.ts
```

Existing routes, strategy/indicator engines, strategy templates, market services, and backtest engines remain authoritative and are extended or wrapped rather than duplicated.

## Testing Strategy

- **appType**: Mixed FastAPI API + React SPA.
- **Critical user journeys**:
  1. Configure an OpenAI-compatible endpoint, test connectivity, list models, and verify tool-call capability before enabling tools.
  2. Ask for the current indicator/strategy schema; verify the response comes from the live capability registry.
  3. Generate, validate, preview, and explicitly load a strategy draft without overwriting the existing Strategy Builder state.
  4. Run a real backtest, inspect provenance and trade/diagnostic data, and distinguish actual prices from fallbacks.
  5. Optimize bounded parameters, track/cancel the job, inspect each actual trial, and compare in-sample/validation/out-of-sample metrics.
- **primaryValidationStack**: Backend `python -m unittest discover -s backend\tests`; frontend `npm run build` and `npm test`; isolated FastAPI API tests and a deterministic compatible-provider fixture.
- **fallbackMatrix**:
  - `infra-tier`: isolated temporary SQLite database → in-memory/mock service dependencies where SQLite async integration is unavailable. No Docker prerequisite.
  - `provider-tier`: deterministic fake OpenAI-compatible endpoint → unit-level mocked transport. Real paid/external provider calls are not required for CI.
  - `browser-tier`: Vitest component tests plus local SPA/API integration → API-level tests if browser DOM tooling is not configured.
- **Environment requirements**: Python environment with backend requirements; Node/npm; isolated test database; fake provider fixture. Real Upstox history is optional and must be represented by deterministic fixtures in tests.
- **knownGaps**: Single-operator deployment has no identity-based isolation. In-process jobs are not multi-worker/distributed. Provider model behavior varies and must be probed. Historical Greeks/contracts and data coverage can be unavailable; the agent must report that rather than infer it.
- **Test data strategy**: Temporary SQLite DB per test; deterministic candles/contracts/trades and fixed strategy templates; deterministic random seed for optimization; no real credentials in fixtures/logs.
- **Acceptance criteria**: Every final prompt scenario is covered by a test that asserts actual tool invocation and evidence-backed response structure. Generated JSON must pass the backend validator; any backtest/optimization metrics must be derived from engine output; denied/unapproved actions must not mutate persisted application state.
- **Validation review expectations**: Confirm no model-controlled arbitrary code/SQL/HTTP path exists; all tools have typed schemas and permission checks; registry changes propagate without editing an AI prompt; logs/stream errors redact secrets; existing API tests remain green; no live order tool is available.

## Requirement Mapping

| REQ ID | Description | Plan Items | Implementation Evidence |
|--------|-------------|------------|------------------------|
| REQ-001 | Configurable OpenAI-compatible provider, secure settings, connection/model checks, streaming/tool-call support detection | 1.1, 3.1, 3.2, 7.3, 8.2 | `backend/app/ai/provider_config.py`, `backend/app/ai/provider.py`, `backend/app/api/ai.py`, `frontend/src/pages/AlgoverseAISettings.tsx` |
| REQ-002 | Persistent multi-turn agent chat, streaming, cancellation, rich tool status, instructions and follow-ups | 3.3, 7.2, 7.4 | `backend/app/ai/conversations.py`, `backend/app/ai/orchestrator.py`, `frontend/src/pages/AlgoverseAI.tsx`, `frontend/src/components/ai/AIResultCard.tsx` |
| REQ-003 | Dynamic, versioned discovery of strategy, indicator, condition, market, and tool capabilities | 2.1, 2.2, 4.1, 6.1, 8.1 | `backend/app/strategies/condition_registry.py`, `backend/app/ai/context.py`, `backend/app/api/ai.py`, `backend/app/ai/tools.py` |
| REQ-004 | Understand, validate, explain, compare, draft, version, and load actual strategy JSON | 2.1, 4.2, 4.3, 7.4, 8.1 | `backend/app/strategies/config_schema.py`, `backend/app/ai/strategy_tools.py`, `frontend/src/components/AlgoverseStudio.tsx` |
| REQ-005 | Typed tools call actual application services with bounded results and audit records | 1.2, 2.2, 3.3, 3.4, 4.1, 5.1, 5.2, 6.2 | `backend/app/ai/tools.py`, `backend/app/ai/application_tools.py`, `backend/app/ai/jobs.py`, `backend/app/models/models_ai.py` |
| REQ-006 | Explain strategy behavior, no-trade causes, and individual trades using diagnostics and actual evidence | 2.1, 4.2, 5.2, 5.3, 5.4 | `backend/app/ai/diagnostics.py`, `backend/app/ai/analytics.py`, `algoverse_unified_engine.py` |
| REQ-007 | Propose bounded search spaces and run actual reproducible optimization through the existing backtest engine | 6.1, 6.2, 6.3, 8.1 | `backend/app/ai/optimization.py`, `backend/app/ai/jobs.py` |
| REQ-008 | Compute actual metrics, compare candidates, label validation/OOS results and show rich outputs | 5.2, 5.4, 6.2, 6.3, 7.4, 8.1 | `backend/app/ai/analytics.py`, `backend/app/ai/optimization.py`, `frontend/src/components/ai/AIResultCard.tsx` |
| REQ-009 | Persist custom instructions, provider preferences, optimization defaults, and tool permissions | 1.1, 1.2, 3.4, 7.3 | `backend/app/models/models_ai.py`, `backend/app/api/ai.py`, `frontend/src/pages/AlgoverseAISettings.tsx` |
| REQ-010 | Supply live application context and maintain bounded conversation/research memory | 1.2, 2.2, 3.3, 4.1, 5.1, 7.1, 7.2 | `backend/app/ai/context.py`, `backend/app/ai/conversations.py`, `frontend/src/stores/agentContextStore.ts` |
| REQ-011 | Enforce permissions and approval for state changes; never expose live order placement | 1.1, 3.4, 4.2, 7.3, 8.2 | `backend/app/ai/permissions.py`, `backend/app/ai/tools.py`, `backend/tests/test_ai_permissions.py` |
| REQ-012 | Run long operations as tracked, cancellable, reproducible jobs | 1.2, 1.3, 3.3, 5.1, 5.2, 6.2 | `backend/app/ai/jobs.py`, `backend/app/models/models_ai.py`, `backend/app/api/ai.py` |
| REQ-013 | Add integrated AI navigation, settings, approval UI, structured result cards, and Strategy Builder handoff | 4.3, 7.1, 7.2, 7.3, 7.4 | `frontend/src/App.tsx`, `frontend/src/components/Layout.tsx`, `frontend/src/pages/AlgoverseAI.tsx`, `frontend/src/pages/AlgoverseAISettings.tsx` |
| REQ-014 | Preserve current application behavior and meet all supplied acceptance scenarios with real tool evidence | 1.3, 2.1, 3.4, 4.2, 4.3, 8.1, 8.2 | `backend/tests/test_ai_*.py`, `frontend/src/**/*.test.tsx`, existing API regression suites, `README.md` |

## Complexity Tracking

No constitution violations are proposed. The additions are justified by the requested streaming agent, durable conversation/audit state, and long-running optimization workflows. The explicit single-operator decision defers identity-based isolation rather than claiming that the current app already provides it.
