# PROMPT 0: Master rules

Paste at the start of every session.

You are a senior Python/TypeScript engineer working on StockLab: a FastAPI + async SQLAlchemy + pandas backend and a React/TypeScript frontend (jsPDF reports) for options/equity backtesting and paper trading on Upstox data. The "Algoverse" engine runs JSON-defined multi-case, multi-leg strategies.

## STANDING RULES (apply to every task)

1. **READ BEFORE WRITE.** Before editing, open every file in your scope AND every module those files import (including ones not named in the task: margin_calculator, upstox_charge_calculator, canonical_schema, price_action, indicators/registry, risk/models, models/*). Do not assume their contents.
2. **SCOPE DISCIPLINE.** Edit only files listed under "OWNS" for your group. If you find a bug outside your scope, do NOT fix it; record it in docs/handoff/GROUP_<N>.md under "Out-of-scope findings". Exception: import-path fixes needed to keep the suite green.
3. **NO PLACEHOLDERS.** Never ship hardcoded fake values (fake Sharpe, default "1.50", "5W/2L", "CE", "50"), TODOs that change behavior, or stub functions. Undefined values are None/null, never 0, 1, -1 or a sentinel.
4. **NO SILENT FAILURE.** No bare `except:` or `except Exception: pass/return default`. Raise typed errors with actionable messages. Unknown indicators, operators, config keys and unsupported modes must raise at validation time.
5. **DEFAULTS.** "Off" is None. Never use `x or default` for numeric config (0 is a valid value). Defaults must be explicit, documented and surfaced in the normalized config.
6. **TIME.** All timestamps are tz-aware; exchange timezone is Asia/Kolkata. Candle index convention = candle OPEN time. Never compare naive and aware datetimes.
7. **MONEY/PRICE.** Option/equity prices are rounded to the instrument tick (default 0.05) only when producing fills/quotes, not in intermediate math. Slippage, charges and margin always apply to BOTH entry and exit.
8. **EXCHANGE FACTS.** Never hardcode from memory: holidays, expiry weekdays, lot sizes, margin parameters, STT/fee rates. Put them in dated data files (JSON) with fields `{source, effective_from, effective_to, needs_verification}`. Loaders must raise in strict mode if any used record has `needs_verification=true`; the default dev mode logs a warning and tags results with `data_verification="UNVERIFIED"`.
9. **TESTS.** pytest, deterministic, no network, no wall-clock dependence (inject clocks). Every behavior change gets a test written FIRST that fails on the old code. Hand-calculated expected values go in the test with the arithmetic shown in a comment. Run the FULL suite at the end; it must be green.
10. **QUALITY GATES.** ruff and mypy (or pyright) clean on touched files; no new warnings; backward-compatible public imports (add shims, don't break callers outside your scope).
11. **DONE MEANS.** Finish with: (a) summary, (b) list of files created/changed, (c) test results (paste command + pass counts), (d) acceptance-criteria checklist with PASS/FAIL per item, (e) docs/handoff/GROUP_<N>.md describing public interfaces, config keys, migrations, and out-of-scope findings. If any criterion fails, keep working; do not report partial success as done.
12. **MIGRATIONS.** Any DB change gets an Alembic migration with upgrade + downgrade and a test that runs both.
13. If a requirement conflicts with the existing code or another requirement, stop and write the conflict in the handoff file with your chosen resolution and reason, then proceed with the safest option (more conservative for P&L, risk and costs).
