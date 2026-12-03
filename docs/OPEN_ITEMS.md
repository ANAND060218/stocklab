# Owner verification items

These are exchange facts, reference values, credentials, or sign-offs that cannot
be inferred safely from the repository. No values have been fabricated. The data
loaders and files are to be added by their owning group with
`needs_verification: true`; they must not be trusted for real-money decisions
until the owner verifies the source and effective dates.

| Item | Owner must supply or verify | Planned data/location |
|---|---|---|
| NSE holidays and special/Muhurat sessions | Official exchange calendar, session open/close, effective year | `backend/app/market/data/nse_holidays_<year>.json` |
| BSE holidays and special sessions | Official exchange calendar, session open/close, effective year | `backend/app/market/data/bse_holidays_<year>.json` |
| Derivative expiry rules | Underlying-specific weekly weekday, monthly rule, effective dates, exchange circular; provider-listed contracts remain authoritative | `backend/app/market/data/expiry_rules.json` |
| Historical lot sizes | Underlying, effective-from/to dates, Upstox instrument-master or exchange circular | `backend/app/market/data/lot_sizes.json` |
| Historical strike steps | Underlying, effective-from/to dates, listed-contract evidence | `backend/app/market/data/strike_steps.json` |
| Margin parameters | Underlying/date scenario shocks, SPAN/exposure inputs and source circular | `backend/app/risk/data/margin_params.json` |
| Charge/fee schedule | Brokerage, STT/CTT, exchange fees, GST base components, stamp/SEBI/IPFT/DP rates and effective dates; owner/compliance verification | `backend/app/backtest/charge_profiles/upstox_2026_11_14.json` |
| Indicator reference data | TradingView-exported expected values matching the indicator test fixture/timeframe | `backend/tests/golden/indicators_reference.csv` |
| Upstox data credentials | Valid API credentials and permitted test/paper environment; do not commit or log secrets | Environment/secret store only |
| Alert credentials | Optional Telegram and email provider credentials, if alerts are enabled | Environment/secret store only |
| Trading compliance | Current SEBI/NSE retail-algo checklist review and sign-off before any live order capability | `docs/COMPLIANCE_CHECKLIST.md` |
| Financial trust/compliance | Owner/compliance approval of the dated cost profiles, margin assumptions, provenance, and test reference tolerances | Group 9 sign-off |

Until verified, strict mode must fail for any used unverified exchange fact.
Development overrides must be explicit and surface `data_verification=UNVERIFIED`
in results. Set `STRICT_REFERENCE_DATA=true` to make application startup reject
the current unverified market calendar or charge profile; the default remains
disabled for development. Options live execution remains disabled pending
compliance sign-off.

The margin parameter file intentionally contains no SPAN/exposure rates. Its
loader rejects unverified/missing records; an explicitly requested
`allow_premium_only` estimate for an unconfigured short derivative is warned
and remains non-deployable. Supply official underlying/date shock and margin
inputs before using estimated short-derivative margin.
