# StockLab execution progress

## Phase 0 — discovery

- [x] Read `SPEC_GROUP_0_RULES.md`, `SPEC_GROUP_1.md` through `SPEC_GROUP_9.md`,
  and `DEFECT_REGISTER_SEED.md`.
- [x] Identify the Git repository root, actual source/test/frontend tree, local
  data locations, dependency manifests, quality configs, migration layout, and
  CI layout.
- [x] Run frontend baseline tests and build/typecheck.
- [x] Complete the full backend project-venv baseline run and record final
  counts/runtime and all three existing failures in `INVENTORY.md`.
- [x] Search for duplicated lifecycle, cost, risk, indicator, condition,
  calendar, analytics, report, and config paths.
- [x] Map public contracts and current external callers.
- [x] Verify every seed item and record fresh independent findings with evidence.
- [x] Commit Phase 0 artifacts before production changes (`c261620`).

## Groups 1–9

- [x] Group 1 — Foundation implementation and handoff complete. Full backend suite
  matches the Phase 0 failure baseline; the three unchanged failures and
  project-wide static-analysis gaps are documented in `docs/handoff/GROUP_1.md`.
- [x] Group 2 — Indicators and conditions. Focused suite: 94 passed, 1 skipped. Full backend: 569 passed, 3 unchanged baseline failures, 1 skipped. Scoped Ruff/mypy and frontend tests/build passed. Handoff records legacy-engine and save-time wiring deferred to Groups 5/8.
- [~] Group 3 — Pricing, margin, and risk libraries implemented; focused regressions and scoped static checks pass. Group-wide backend gate has 11 new paper-runtime failures because Group 3 freezes limits while the Group 7-owned caller still mutates them and omits required unrealized P&L. User chose to defer that caller fix to Group 7; see `docs/handoff/GROUP_3.md`. Re-run Group 3/runtime gates after Group 7 integration before claiming overall acceptance.
- [~] Group 4 — Analytics library implemented. Focused Group 4/financial tests: 36 passed; scoped Ruff/mypy passed; frontend tests: 41 passed and build passed. Full backend: 586 passed, 14 failed, 1 skipped, 1 warning, 64 subtests passed; the failures are the same 3 Phase 0 cases plus 11 Group 3 paper-runtime failures deferred to Group 7. D50 is fixed; D02/D14 remain partial until their legacy engine/report consumers migrate. See `docs/handoff/GROUP_4.md`.
- [ ] Group 5 — Unified engine core
- [ ] Group 6 — Advanced rules
- [ ] Group 7 — Paper runtime and API
- [ ] Group 8 — Router, data layer, PDF, and frontend
- [ ] Group 9 — Verification and hardening

## Handoffs

`docs/handoff/GROUP_1.md` records Group 1 interfaces, defaults, data files,
deferred work, and verification evidence. Its outstanding suite/static-analysis
gaps are explicit; no project-wide green status is claimed.
`docs/handoff/GROUP_2.md` records the new APIs and integration boundaries.
Condition and indicator regression tests, scoped static checks, and frontend
tests/build pass. The full backend suite retains only the same three Phase 0
failures. The absent TradingView export is explicitly skipped. Legacy root
engine and save-time validation wiring remain assigned to Groups 5 and 8.
`docs/handoff/GROUP_3.md` records the implemented pricing/margin/risk APIs,
owner-unverified margin data, focused validation, and the Group 7 caller
integration that prevents a green full-backend gate.
`docs/handoff/GROUP_4.md` records pure analytics APIs, formulas, engine input
contracts, JSON report schema, and verification evidence. Group 4 library
acceptance is met; the full backend gate remains blocked by the known Phase 0
and Group 7 failures.

## NEXT ACTION

Begin Group 5 by rereading `docs/agent/SPEC_GROUP_5.md`, the Group 5 entry in
`docs/agent/PLAN.md`, and `docs/handoff/GROUP_4.md`. Preserve the three Phase 0
baseline failures, the 11 Group 7 paper-runtime integration failures, and all
owner-verification items. Re-run Group 3 plus paper-execution integration tests
after Group 7 removes immutable-limit mutation and passes realized/unrealized
P&L.
