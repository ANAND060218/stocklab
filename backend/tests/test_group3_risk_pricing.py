from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import pytest


def _quote(
    now: datetime,
    *,
    bid: float | None = 99.95,
    ask: float | None = 100.05,
    ltp: float | None = 100.0,
    bids: list[dict[str, float]] | None = None,
    asks: list[dict[str, float]] | None = None,
):
    from backend.app.execution.paper_pricing import MarketDepthLevel, MarketQuote

    return MarketQuote(
        instrument_key="TEST",
        ltp=ltp,
        bid=bid,
        ask=ask,
        bid_qty=sum(level["quantity"] for level in bids) if bids else 10,
        ask_qty=sum(level["quantity"] for level in asks) if asks else 10,
        depth_bids=[MarketDepthLevel(**level) for level in bids or []],
        depth_asks=[MarketDepthLevel(**level) for level in asks or []],
        timestamp=now,
    )


def test_D45_market_fill_walks_depth_and_keeps_partial_remainder():
    from backend.app.execution.paper_pricing import evaluate_order_fill
    from backend.app.models.enums import OrderStatusEnum

    now = datetime(2026, 11, 19, 10, 0, tzinfo=UTC)
    quote = _quote(
        now,
        bid=99.0,
        ask=100.0,
        asks=[
            {"price": 100.0, "quantity": 2},
            {"price": 101.0, "quantity": 3},
            {"price": 102.0, "quantity": 1},
        ],
    )

    result = evaluate_order_fill(
        side="BUY",
        quantity=7,
        quote=quote,
        now=now,
        instrument_tick=0.05,
    )

    assert result.fill_quantity == 6
    assert result.remaining_quantity == 1
    assert result.status is OrderStatusEnum.PARTIALLY_FILLED
    assert result.fill_price == pytest.approx(100.85)
    assert result.slippage == pytest.approx(5 / 6)


def test_quote_depth_age_and_iso_timestamp_are_preserved():
    from backend.app.execution.paper_pricing import MarketQuote

    now = datetime(2026, 11, 19, 10, 0, tzinfo=UTC)
    quote = MarketQuote.from_dict({
        "instrument_key": "TEST",
        "timestamp": now.isoformat(),
        "depth": {
            "buy": [{"price": 99.95, "quantity": 3}, {"price": 99.9, "quantity": 4}],
            "sell": [{"price": 100.05, "quantity": 2}, {"price": 100.1, "quantity": 5}],
        },
    })

    assert quote.timestamp == now
    assert [(level.price, level.quantity) for level in quote.depth_asks] == [
        (100.05, 2),
        (100.1, 5),
    ]
    assert quote.age_seconds(now) == 0


def test_quote_age_rejects_stale_and_naive_timestamps():
    from backend.app.execution.paper_pricing import evaluate_order_fill
    from backend.app.models.enums import OrderStatusEnum

    now = datetime(2026, 11, 19, 10, 0, tzinfo=UTC)
    old_quote = _quote(now - timedelta(seconds=61))

    stale = evaluate_order_fill(
        side="BUY",
        quantity=1,
        quote=old_quote,
        now=now,
        max_quote_age_seconds=60,
    )
    assert stale.status is OrderStatusEnum.REJECTED
    assert "stale" in (stale.rejection_reason or "").casefold()

    naive_quote = _quote(now)
    naive_quote.timestamp = now.replace(tzinfo=None)
    naive = evaluate_order_fill(side="BUY", quantity=1, quote=naive_quote, now=now)
    assert naive.status is OrderStatusEnum.REJECTED
    assert "naive" in (naive.rejection_reason or "").casefold()


def test_adverse_tick_rounding_and_one_sided_ltp_policy():
    from backend.app.execution.paper_pricing import evaluate_order_fill
    from backend.app.execution.slippage import SlippageModel
    from backend.app.models.enums import OrderStatusEnum, PricingProvenanceEnum

    now = datetime(2026, 11, 19, 10, 0, tzinfo=UTC)
    quote = _quote(now, bid=99.98, ask=100.02)
    buy = evaluate_order_fill(
        side="BUY",
        quantity=1,
        quote=quote,
        now=now,
        instrument_tick=0.05,
    )
    sell = evaluate_order_fill(
        side="SELL",
        quantity=1,
        quote=quote,
        now=now,
        instrument_tick=0.05,
    )
    assert buy.fill_price == pytest.approx(100.05)
    assert sell.fill_price == pytest.approx(99.95)

    one_sided = _quote(now, bid=99.0, ask=None, ltp=100.0)
    rejected = evaluate_order_fill(
        side="BUY",
        quantity=1,
        quote=one_sided,
        now=now,
        allow_ltp_estimate=True,
    )
    assert rejected.status is OrderStatusEnum.REJECTED

    estimated = evaluate_order_fill(
        side="BUY",
        quantity=1,
        quote=one_sided,
        now=now,
        allow_ltp_estimate=True,
        one_sided_policy="ltp_with_widened_slippage",
        slippage_model=SlippageModel(
            mode="fixed_points",
            value=0.1,
            min_tick=0.05,
        ),
    )
    assert estimated.fill_price == pytest.approx(100.1)
    assert estimated.provenance is PricingProvenanceEnum.ACTUAL_LTP_ESTIMATE


def test_pending_limit_and_stop_orders_use_depth_and_trigger_rules():
    from backend.app.execution.order_matching import evaluate_pending
    from backend.app.models.enums import OrderStatusEnum

    now = datetime(2026, 11, 19, 10, 0, tzinfo=UTC)
    quote = _quote(now, bid=97.0, ask=97.5, ltp=99.0)
    limit = evaluate_pending(
        {
            "order_id": "limit",
            "status": "OPEN",
            "type": "LIMIT",
            "side": "BUY",
            "quantity": 2,
            "limit_price": 98.0,
            "validity": "GTC",
        },
        quote,
        now,
    )
    assert limit.status is OrderStatusEnum.FILLED
    assert limit.fill is not None
    assert limit.fill.fill_price == 97.5

    stop = {
        "order_id": "stop",
        "status": "OPEN",
        "type": "SL",
        "side": "BUY",
        "quantity": 2,
        "trigger_price": 100.0,
        "validity": "GTC",
    }
    not_triggered = evaluate_pending(stop, quote, now)
    assert not_triggered.status is OrderStatusEnum.OPEN
    assert not not_triggered.triggered

    quote.ltp = 101.0
    triggered = evaluate_pending(stop, quote, now)
    assert triggered.triggered
    assert triggered.fill is not None

    resting_stop_limit = {
        **stop,
        "type": "SL_LIMIT",
        "status": "TRIGGERED",
        "limit_price": 99.0,
    }
    quote.ltp = 98.0
    quote.ask = 98.5
    resting = evaluate_pending(resting_stop_limit, quote, now)
    assert resting.status is OrderStatusEnum.FILLED
    assert resting.triggered
    assert resting.fill is not None
    assert resting.fill.fill_price == pytest.approx(98.5)


def test_day_order_expires_at_calendar_close_and_ioc_cancels_remainder():
    from backend.app.execution.order_matching import evaluate_pending
    from backend.app.models.enums import OrderStatusEnum

    class TestCalendar:
        def session_hours(self, day, exchange):
            return time(9, 0), time(15, 30)

        def is_trading_day(self, day, exchange):
            return True

    local_now = datetime(2026, 11, 19, 15, 31, tzinfo=UTC)
    quote = _quote(local_now, bid=99.0, ask=101.0, ltp=100.0)
    expired = evaluate_pending(
        {
            "order_id": "day",
            "status": "OPEN",
            "type": "LIMIT",
            "side": "BUY",
            "quantity": 1,
            "limit_price": 99.0,
            "validity": "DAY",
            "exchange": "NSE",
        },
        quote,
        local_now,
        calendar=TestCalendar(),
    )
    assert expired.status is OrderStatusEnum.EXPIRED

    ioc = evaluate_pending(
        {
            "order_id": "ioc",
            "status": "OPEN",
            "type": "LIMIT",
            "side": "BUY",
            "quantity": 1,
            "limit_price": 99.0,
            "validity": "IOC",
        },
        quote,
        local_now,
    )
    assert ioc.status is OrderStatusEnum.CANCELLED
    assert ioc.remaining_quantity == 1


def test_D44_exact_payoff_reports_unbounded_short_straddle_and_defined_condor():
    from backend.app.risk.risk_calculator import RiskCalculator

    short_straddle = [
        {"instrument_type": "option", "side": "SELL", "quantity": 1,
         "entry_price": 5, "option_type": "CE", "strike": 100},
        {"instrument_type": "option", "side": "SELL", "quantity": 1,
         "entry_price": 5, "option_type": "PE", "strike": 100},
    ]
    unbounded = RiskCalculator.calculate_multi_leg_payoff_extremes(
        short_straddle,
        spot=100,
    )
    assert unbounded.max_profit == 10
    assert unbounded.max_loss is None
    assert unbounded.is_defined_risk is False

    iron_condor = [
        {"instrument_type": "option", "side": "BUY", "quantity": 1,
         "entry_price": 1, "option_type": "PE", "strike": 90},
        {"instrument_type": "option", "side": "SELL", "quantity": 1,
         "entry_price": 3, "option_type": "PE", "strike": 95},
        {"instrument_type": "option", "side": "SELL", "quantity": 1,
         "entry_price": 3, "option_type": "CE", "strike": 105},
        {"instrument_type": "option", "side": "BUY", "quantity": 1,
         "entry_price": 1, "option_type": "CE", "strike": 110},
    ]
    defined = RiskCalculator.calculate_multi_leg_payoff_extremes(
        iron_condor,
        spot=100,
    )
    assert defined.max_loss == pytest.approx(1)
    assert defined.max_profit == pytest.approx(4)
    assert defined.is_defined_risk is True
    assert defined.breakevens == pytest.approx([91, 109])
    assert defined.payoff_at_breakpoints[90] == pytest.approx(-1)
    assert defined.payoff_at_breakpoints[95] == pytest.approx(4)


def test_exact_payoff_handles_long_put_and_short_future():
    from backend.app.risk.risk_calculator import RiskCalculator

    long_put = RiskCalculator.calculate_multi_leg_payoff_extremes(
        [{
            "instrument_type": "option",
            "side": "BUY",
            "quantity": 2,
            "entry_price": 5,
            "option_type": "PE",
            "strike": 100,
        }],
        spot=100,
    )
    assert long_put.max_loss == 10
    assert long_put.max_profit == 190
    assert long_put.payoff_at_breakpoints[0] == 190

    short_future = RiskCalculator.calculate_multi_leg_payoff_extremes(
        [{
            "instrument_type": "futures",
            "side": "SELL",
            "quantity": 2,
            "entry_price": 100,
        }],
        spot=100,
    )
    assert short_future.max_profit == 200
    assert short_future.max_loss is None
    assert not short_future.is_defined_risk


def test_margin_requires_verified_parameters_and_uses_exact_hedge_payoff():
    from backend.app.risk.margin_calculator import (
        MarginCalculator,
        MarginParameterUnavailable,
    )

    condor = [
        {"instrument_type": "option", "side": "BUY", "quantity": 1,
         "entry_price": 1, "option_type": "PE", "strike": 90},
        {"instrument_type": "option", "side": "SELL", "quantity": 1,
         "entry_price": 3, "option_type": "PE", "strike": 95},
        {"instrument_type": "option", "side": "SELL", "quantity": 1,
         "entry_price": 3, "option_type": "CE", "strike": 105},
        {"instrument_type": "option", "side": "BUY", "quantity": 1,
         "entry_price": 1, "option_type": "CE", "strike": 110},
    ]
    with pytest.raises(MarginParameterUnavailable):
        MarginCalculator.estimate_margin(
            condor,
            underlying="TEST",
            effective_date=date(2026, 11, 19),
            underlying_spot=100,
            available_capital=1000,
        )

    parameters = {
        "span_pct": 0.2,
        "exposure_pct": 0.02,
        "needs_verification": False,
    }
    estimate = MarginCalculator.estimate_margin(
        condor,
        underlying="TEST",
        effective_date=date(2026, 11, 19),
        underlying_spot=100,
        available_capital=1000,
        margin_parameters=parameters,
    )
    naked_short = MarginCalculator.estimate_margin(
        [condor[1]],
        underlying="TEST",
        effective_date=date(2026, 11, 19),
        underlying_spot=100,
        available_capital=1000,
        margin_parameters=parameters,
    )
    assert estimate.basis == "APPROX_SCENARIO"
    assert estimate.hedge_benefit > 0
    assert estimate.required < naked_short.required * 2
    assert estimate.is_deployable


def test_margin_provider_override_reports_estimate_difference_and_premium_only_warning():
    from backend.app.risk.margin_calculator import MarginCalculator

    short_call = [{
        "instrument_type": "option",
        "side": "SELL",
        "quantity": 1,
        "entry_fill_price": 5,
        "option_type": "CE",
        "strike": 100,
    }]
    parameters = {
        "span_pct": 0.2,
        "exposure_pct": 0.02,
        "needs_verification": False,
    }
    provider = MarginCalculator.estimate_margin(
        short_call,
        underlying="TEST",
        effective_date=date(2026, 11, 19),
        underlying_spot=100,
        available_capital=1000,
        margin_parameters=parameters,
        provider_margin={"final_margin": 125},
    )
    assert provider.basis == "PROVIDER_CURRENT"
    assert provider.required == 125
    assert provider.estimated_required is not None
    assert provider.provider_difference == pytest.approx(125 - provider.estimated_required)

    premium_only = MarginCalculator.estimate_margin(
        short_call,
        underlying="TEST",
        effective_date=date(2026, 11, 19),
        underlying_spot=100,
        available_capital=1000,
        allow_premium_only=True,
    )
    assert premium_only.basis == "PREMIUM_ONLY"
    assert premium_only.required == 0
    assert premium_only.warnings
    assert not premium_only.is_deployable


def test_margin_requires_cash_equity_notional_for_long_equity():
    from backend.app.risk.margin_calculator import MarginCalculator

    estimate = MarginCalculator.estimate_margin(
        [{
            "instrument_type": "equity",
            "side": "BUY",
            "quantity": 3,
            "price": 125,
        }],
        underlying="TEST",
        effective_date=date(2026, 11, 19),
        underlying_spot=125,
        available_capital=500,
    )
    assert estimate.required == 375
    assert estimate.cash_component == 375
    assert estimate.is_deployable


def test_D100_running_max_drawdown_and_trade_risk_unbounded_are_none():
    from backend.app.risk.risk_calculator import RiskCalculator

    metrics = RiskCalculator.calculate_portfolio_metrics(
        total_capital=100,
        utilized_margin=0,
        daily_realized_pnl=-10,
        positions=[],
        peak_equity=120,
        max_drawdown_pct=12,
    )
    assert metrics.current_drawdown_pct == pytest.approx(25)
    assert metrics.max_drawdown_pct == pytest.approx(25)

    position = RiskCalculator.calculate_position_risk(
        position_id="call",
        symbol="TEST",
        side="SELL",
        quantity=1,
        entry_price=5,
        current_price=4,
        instrument_type="option",
        option_type="CE",
        strike=100,
    )
    assert position.max_possible_loss is None
    assert position.max_possible_profit == 5


def test_D40_risk_guard_rejects_missing_price_and_combines_unrealized_loss():
    from backend.app.risk.models import RiskLimitsConfig
    from backend.app.risk.risk_guard import RiskGuard

    guard = RiskGuard(limits=RiskLimitsConfig(max_daily_loss=100))
    base = {
        "strategy_id": "s1",
        "instrument_id": 1,
        "symbol": "TEST",
        "side": "BUY",
        "quantity": 1,
        "available_capital": 1000,
        "daily_realized_pnl": 0,
        "daily_unrealized_pnl": -101,
    }
    missing_price = guard.evaluate_order(**base, price=None)
    assert not missing_price.approved
    assert any("price" in reason.casefold() for reason in missing_price.rejection_reasons)

    loss = guard.evaluate_order(**{**base, "daily_unrealized_pnl": -101}, price=1)
    assert not loss.approved
    assert any("daily loss limit" in reason.casefold() for reason in loss.rejection_reasons)


def test_risk_guard_uses_underlying_notional_for_option_exposure():
    from backend.app.risk.models import MarginEstimate, RiskLimitsConfig
    from backend.app.risk.risk_guard import RiskGuard

    guard = RiskGuard(limits=RiskLimitsConfig(max_position_exposure=500))
    margin = MarginEstimate(
        required=10,
        span_component=10,
        exposure_component=0,
        premium_component=0,
        hedge_benefit=0,
        basis="APPROX_SCENARIO",
        available_capital=1000,
        is_deployable=True,
    )
    result = guard.evaluate_order(
        strategy_id="option-instance",
        instrument_id=7,
        symbol="TEST",
        side="BUY",
        quantity=10,
        price=5,
        legs=[{
            "instrument_type": "option",
            "side": "BUY",
            "quantity": 10,
            "price": 5,
            "option_type": "CE",
            "strike": 100,
            "bid": 90,
            "ask": 110,
        }],
        instrument_type="option",
        option_type="CE",
        strike=100,
        underlying_spot=100,
        available_capital=1000,
        daily_realized_pnl=0,
        daily_unrealized_pnl=0,
        margin_estimate=margin,
    )
    assert not result.approved
    assert any("portfolio exposure" in reason.casefold() for reason in result.rejection_reasons)
    assert any("risk leg 0 bid-ask spread" in reason.casefold() for reason in result.rejection_reasons)


def test_D41_guard_registry_isolated_limits_and_bounded_audit():
    from dataclasses import FrozenInstanceError

    from backend.app.risk.models import RiskLimitsConfig
    from backend.app.risk.risk_guard import RiskGuardRegistry

    registry = RiskGuardRegistry(audit_capacity=2)
    strict = RiskLimitsConfig(max_daily_loss=100)
    permissive = RiskLimitsConfig(max_daily_loss=1000)
    first = registry.get("instance-a", strict)
    second = registry.get("instance-b", permissive)
    assert first is not second
    with pytest.raises(FrozenInstanceError):
        strict.max_daily_loss = 200

    now = datetime(2026, 11, 19, 10, 0, tzinfo=UTC)
    for index in range(3):
        first.record_decision(
            "instance-a",
            "CHECK",
            first.evaluate_order(
                strategy_id="instance-a",
                instrument_id=index,
                symbol="NSE_EQ|TEST",
                side="BUY",
                quantity=1,
                price=1,
                available_capital=1000,
                daily_realized_pnl=0,
                daily_unrealized_pnl=0,
                order_fingerprint=f"order-{index}",
                current_time=now,
            ),
        )
    assert len(first.audit_log) == 2
    rejected = first.evaluate_order(
        strategy_id="instance-a",
        instrument_id=4,
        symbol="NSE_EQ|TEST",
        side="BUY",
        quantity=1,
        price=1,
        available_capital=1000,
        daily_realized_pnl=-101,
        daily_unrealized_pnl=0,
        current_time=now,
    )
    approved = second.evaluate_order(
        strategy_id="instance-b",
        instrument_id=4,
        symbol="NSE_EQ|TEST",
        side="BUY",
        quantity=1,
        price=1,
        available_capital=1000,
        daily_realized_pnl=-101,
        daily_unrealized_pnl=0,
        current_time=now,
    )
    assert not rejected.approved
    assert approved.approved


def test_risk_guard_emergency_state_is_serializable_and_requires_resume():
    from backend.app.risk.models import RiskLimitsConfig
    from backend.app.risk.risk_calculator import RiskCalculator
    from backend.app.risk.risk_guard import RiskAction, RiskGuard

    guard = RiskGuard(limits=RiskLimitsConfig(emergency_drawdown_pct=10))
    portfolio = RiskCalculator.calculate_portfolio_metrics(
        total_capital=100,
        utilized_margin=0,
        daily_realized_pnl=-20,
        positions=[],
        peak_equity=100,
        max_drawdown_pct=0,
    )

    actions = guard.evaluate_in_trade(portfolio, daily_pnl=-20)
    assert actions == [RiskAction.HALT, RiskAction.FORCE_EXIT_ALL]
    restored = RiskGuard.from_dict(guard.to_dict(), limits=guard.limits)
    assert restored.is_halted
    assert restored.halt_reason == guard.halt_reason
    restored.resume_trading()
    assert not restored.is_halted
