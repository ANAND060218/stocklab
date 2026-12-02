PROMPT 7: Paper trading runtime and API
GROUP 7 of 9: PAPER RUNTIME. Read GROUP_1..6 handoffs.

OWNS:
- backend/app/execution/strategy_runtime.py
- backend/app/execution/paper_execution.py
- backend/app/api/.../strategies router (the file containing /deploy, /{id}, /manual, etc.)
- backend/app/models (new tables only) + Alembic migrations
- NEW backend/app/execution/alerts.py, audit.py, eod.py

TASKS

7.1 Single fill source of truth
 The paper executor's fill (Group 3 depth-walk + SlippageModel) is authoritative. Remove the runtime's own entry_fill_price computation (slippage/100) and the executor's hardcoded 0.05%. Flow: engine step() -> actions -> executor fills -> fills written back into engine state (entry_fill, provenance, quote timestamp) -> engine P&L uses them. After this, DB trade P&L must equal engine P&L (add a reconciliation assertion per trade, tolerance 0.01).
 Quote freshness check (<=30s, configurable) before EVERY fill; no theoretical fallback.

7.2 Event handling split (rate-limit safe)
 - on_candle_close(symbol, timeframe): fetch history ONCE per (symbol, timeframe, volume-requirement) group; evaluate conditions via engine.step.
 - on_tick(instrument_key): updates in-memory quotes, runs ONLY mark-to-market + intrabar-style rules (SL/TP/trail/daily limits/manual controls) for strategies holding that key, no history reload. Throttle per strategy (default 1s) with a coalescing queue. Remove the path where a tick triggers _process_cycle(None).
 - Per-strategy persisted last_evaluated_candle; on wake-up process ALL closed candles since that marker in order. Entries on candles older than max_entry_delay_candles (config, default 1) are skipped but logged as MISSED_SIGNAL; exits and state transitions are always processed.
 - Restart safety: strategies resume with persisted engine state (Group 5 state_version) and open positions reconciled against DB; mismatch => PAUSE + alert, never invent fills.

7.3 Risk wiring
 One RiskGuard per strategy instance (Group 3 registry). Pass: real strategy capital (virtual_capital), per-leg quoted premium, MarginEstimate, open positions, quote bid/ask/timestamp, daily realized + unrealized P&L, daily_max_loss read from runtime/risk_management as a positive magnitude. Call evaluate_in_trade each tick/candle; FORCE_EXIT_ALL and HALT actions are executed through the executor with ExitReason.DAILY_LOSS / RISK_LIMIT. Persist guard audit via the sink into a new table; persist halt state.

7.4 Margin blocking
 New ledger: on accepted entry reserve MarginEstimate.required; release on full exit; partial exits release proportionally. Entry rejected with reason INSUFFICIENT_MARGIN if available (capital - reserved + realized P&L) is short. Expose ledger in strategy detail API.

7.5 Executor corrections
 - Emergency unwind = a real offsetting market order evaluated against the current quote (cost: spread, slippage, charges), booked as a PaperTrade with ExitReason.EMERGENCY_UNWIND; if no executable quote, leave the leg OPEN and flag basket INCONSISTENT + alert (do not book a fake zero-P&L trade).
 - Leg ordering: place long (hedge) legs first, then short legs; per-leg reject policy from MultiLegExecutionPolicy preserved.
 - Pending order book: persisted open LIMIT/SL/SL_LIMIT orders matched with Group 3 order_matching on every tick/quote for their instrument; DAY expiry at session close; restart recovery.
 - Exit reasons via ExitReason enum -> to_db_exit_reason (delete the substring _exit_reason).
 - Charges via Group 1 engine only (delete duplicated math); per-leg own dates.
 - Tick rounding applied by pricing layer.

7.6 EOD and sessions
 eod.py: auto square-off for intraday strategies at the configured time (default from calendar close minus configurable minutes); daily P&L statement (per trade, per leg, charges breakdown, margin used) persisted and returned by GET /strategies/{id}/daily-statement?date=. Session gating uses the Group 1 calendar (holidays, special sessions) instead of weekday+clock.

7.7 Labels, controls, observability
 - Remove every default "Theoretical Black-Scholes premium" label; pricing_source is derived from actual provenance or None.
 - Kill switches: global (settings + DB flag) and per strategy; endpoints POST /strategies/{id}/kill and /system/kill; paused/killed strategies never open positions; configurable behavior on kill: flatten or hold.
 - Alerts (alerts.py): Telegram and email adapters configured by env; no-op when unset; events: halt, daily loss, rejected entry, reconciliation mismatch, stale feed, order failure, EOD summary. Never include secrets in messages.
 - Decision audit log (audit.py + table StrategyDecisionLog): per evaluated candle store candle time, indicator values used, leaf-condition results, case selected, risk decision, order ids, engine_version, config_hash. Retention setting.
 - Manual controls: re-point manual exit/protection logic to engine state/rules; validations from the existing endpoint are preserved (stop/target must not be immediately breached).
 - API detail endpoint: no fabricated numbers; None where unknown.
 - Live (real broker) path: do NOT extend. Add a docs/COMPLIANCE_CHECKLIST.md listing items to verify against current SEBI/NSE retail-algo rules before enabling (static IP, order rate limits, algo identification, kill switch, audit retention); leave options live execution disabled.

TESTS
 - Simulated tick storm (10k ticks/min across 50 strategies): history fetch count == number of distinct candle closes, not ticks.
 - Missed-candle replay processes N candles in order; stale entry skipped + MISSED_SIGNAL logged.
 - Fill reconciliation: DB net == engine net.
 - Guard isolation across two strategies; daily loss force-exit executed once (idempotent).
 - Margin ledger reserve/release incl. partial exit.
 - Emergency unwind with no quote leaves position open and flags it.
 - Restart: serialize state, rebuild service, continue with identical subsequent decisions.
 - Pending LIMIT fills on later tick; DAY order expires.
 - EOD square-off fires once; holiday session not processed.

ACCEPTANCE
 [ ] No history fetch on tick. [ ] Single fill source; reconciliation passes. [ ] No `or 100.0`/shared guard. [ ] Unwind never books fake zero-cost trade. [ ] No theoretical label. [ ] Migrations up/down tested. [ ] Suite green; ruff/mypy clean.
Write docs/handoff/GROUP_7.md (tables, endpoints, env vars, runbook).
