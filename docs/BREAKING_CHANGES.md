# Breaking changes

## Unconfigured charge schedules require explicit opt-in

`backend.app.backtest.financial.calculate_published_charges()` now defaults to
`allow_unconfigured=False`. Calls that lack a complete dated charge schedule,
including an exchange transaction schedule, raise `ChargeConfigurationError`
instead of returning an `UNCONFIGURED` result implicitly.

Callers that intentionally need a partial diagnostic result must pass
`allow_unconfigured=True`; the returned total remains `None`, with
`cost_basis="UNCONFIGURED"` and warnings. It must not be interpreted as zero
charges or trusted as a real-money estimate.
