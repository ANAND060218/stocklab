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

- [ ] Group 1 — Foundation
- [ ] Group 2 — Indicators and conditions
- [ ] Group 3 — Pricing, margin, and risk libraries
- [ ] Group 4 — Analytics library
- [ ] Group 5 — Unified engine core
- [ ] Group 6 — Advanced rules
- [ ] Group 7 — Paper runtime and API
- [ ] Group 8 — Router, data layer, PDF, and frontend
- [ ] Group 9 — Verification and hardening

## Handoffs

No Group 1–9 handoff exists yet. Do not begin a later group until its predecessor
has a passing handoff and committed progress entry.

## NEXT ACTION

Reread `SPEC_GROUP_1.md`, this plan, and the defect register; add Group 1 failing
tests before touching production code. Then implement only Group 1 ownership,
validate, write its handoff, update progress, and commit.
