PROMPT 9: Verification and hardening
GROUP 9 of 9: PROVE IT. Read ALL handoffs. You may edit production code ONLY to fix a defect you can demonstrate with a failing test; each such fix must be listed in the report with the test name.

OWNS: tests/golden/, tests/parity/, tests/property/, tests/perf/, scripts/audit_forbidden_patterns.py, CI config, docs/ARCHITECTURE.md, docs/RUNBOOK.md, docs/OPEN_ITEMS.md.

TASKS

9.1 Golden scenarios (>= 25), each a named test with inputs, hand-calculated expected outputs and the arithmetic in comments:
 single CE TP / SL / gap; PE with underlying stops; short straddle (one leg SL then other); iron condor full-profit and max-loss; trailing; move-to-cost; lock-and-trail; re-execute; wait-and-trade; daily max loss mid-trade; re-entry + cooldown; expiry-day settlement ITM and OTM; missing candle forward-fill; IV-carry synthetic leg flagged; margin rejection; charges for each segment (one trade each); both-side slippage; holiday expiry shift; lot-size change across dates; next_open vs same_close; crossover edge cases; precedence; NaN warm-up; zero-P&L streak handling; Sharpe/Sortino/MaxDD exact on a 10-day equity series.

9.2 Parity test (paper vs backtest): record a scripted session (quote tape + candle tape fixtures), run (a) the backtest broker on the candles and (b) the paper runtime with a replayed quote tape through the real runtime/executor/risk guard against an in-memory DB; assert identical decisions (entries, exits, reasons) and P&L within tolerance (documented) with fills coming from the same slippage model. Include a case with a restart in the middle.

9.3 Property tests (hypothesis): no look-ahead (changing future bars never changes past signals/trades); determinism; equity reconciliation (sum of trade net == final equity - initial); net = gross - slippage - charges for every trade; margin ledger never negative; risk guard isolation; schema migrator idempotence (migrate twice == once); drawdown in [0,100]%.

9.4 Forbidden-pattern audit (scripts/audit_forbidden_patterns.py, runs in CI and fails the build): regex/AST checks for: bare except or `except Exception` followed by pass/return default in engine/, costs/, analytics/, execution/, risk/; `or 100.0`; `1000000.0` capital fallback; `-1.0` sentinels in risk; "Theoretical Black-Scholes premium" defaults; `1.45 if`; hardcoded Thursday expiry; static LOT_SIZES usage; `.iloc[` inside for-loops over bars in indicators/engine/conditions; CONFIGURED_MODEL accepted by provenance checks; unseeded random in analytics.

9.5 Performance and load: 100k-bar, 2-case, 4-leg backtest under a documented time budget with the fake provider; memory ceiling; tick-storm test from Group 7 in CI; benchmark results stored in docs.

9.6 Static quality: ruff, mypy/pyright strict on engine/, analytics/, costs/, risk/, execution/; tsc strict + eslint on frontend; migrations upgrade/downgrade on a clean DB and on a DB seeded with v1 data; OpenAPI schema snapshot test.

9.7 End-to-end smoke with recorded fixtures: validate template -> backtest -> analytics report -> PDF render (headless) -> deploy paper -> replay tape -> daily statement. No network.

9.8 Documentation: ARCHITECTURE.md (diagram of data flow and the single lifecycle), RUNBOOK.md (env vars, kill switches, restart, reconciliation failures), OPEN_ITEMS.md listing EVERYTHING the owner must supply or verify: each needs_verification data file (holidays, expiry rules, lot sizes, margin params, charge profile), TradingView reference CSV for indicator goldens, Telegram/email credentials, SEBI/NSE compliance checklist sign-off, any item the agent could not complete. Strict-mode startup check that refuses to run live/paper if any used data file is unverified (with an override flag for dev only).

ACCEPTANCE (all must be PASS in the final report; paste evidence)
 [ ] All golden/parity/property tests pass. [ ] Audit script clean. [ ] Static gates clean. [ ] Perf budget met. [ ] E2E smoke passes. [ ] OPEN_ITEMS.md complete. [ ] Zero skipped tests except the explicitly documented TradingView-reference test.
Final report must include a table: requirement from groups 1-8 -> test that proves it -> PASS/FAIL.
