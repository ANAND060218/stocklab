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
- [ ] Group 2 — Indicators and conditions
- [ ] Group 3 — Pricing, margin, and risk libraries
- [ ] Group 4 — Analytics library
- [ ] Group 5 — Unified engine core
- [ ] Group 6 — Advanced rules
- [ ] Group 7 — Paper runtime and API
- [ ] Group 8 — Router, data layer, PDF, and frontend
- [ ] Group 9 — Verification and hardening

## Handoffs

`docs/handoff/GROUP_1.md` records Group 1 interfaces, defaults, data files,
deferred work, and verification evidence. Its outstanding suite/static-analysis
gaps are explicit; no project-wide green status is claimed.

## NEXT ACTION

Reread `SPEC_GROUP_2.md`, this plan, the defect register, and
`docs/handoff/GROUP_1.md`. Start Group 2 by adding failing tests for its assigned
indicator and condition defects, then implement only Group 2 ownership. Preserve
the three Phase 0 baseline failures and all owner-verification items until their
assigned groups or the owner address them.
