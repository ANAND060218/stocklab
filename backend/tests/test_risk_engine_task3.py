"""
Comprehensive Unit and Regression Test Suite for Task 3:
Unified RiskCalculator, MarginCalculator, ChargeCalculator, and RiskGuard.
"""

from __future__ import annotations

import unittest
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from backend.app.risk import (
    ChargeCalculator,
    MarginCalculator,
    PortfolioRiskMetrics,
    RiskCalculator,
    RiskGuard,
    RiskGuardStatus,
    RiskLimitsConfig,
)

IST = ZoneInfo("Asia/Kolkata")


class TestUnifiedRiskEngineTask3(unittest.TestCase):
    """Rigorous tests covering all requirements of Task 3."""

    # =========================================================================
    # A. RISK CALCULATOR TESTS
    # =========================================================================

    def test_risk_calculator_long_call_defined_risk(self):
        """Long option has strictly defined risk bounded by premium paid."""
        pos = RiskCalculator.calculate_position_risk(
            position_id="pos_1",
            symbol="NIFTY26NOV25000CE",
            side="BUY",
            quantity=50,
            entry_price=120.0,
            current_price=150.0,
            instrument_type="option",
            option_type="CE",
            strike=25000.0,
        )
        self.assertTrue(pos.is_defined_risk)
        self.assertEqual(pos.max_possible_loss, 6000.0)  # 120 * 50
        self.assertIsNone(pos.max_possible_profit)  # Unlimited upside for CE
        self.assertEqual(pos.current_unrealized_pnl, 1500.0)  # (150-120)*50

    def test_risk_calculator_short_call_undefined_risk(self):
        """Naked short call has undefined max possible loss."""
        pos = RiskCalculator.calculate_position_risk(
            position_id="pos_2",
            symbol="NIFTY26NOV25000CE",
            side="SELL",
            quantity=50,
            entry_price=120.0,
            current_price=110.0,
            instrument_type="option",
            option_type="CE",
            strike=25000.0,
        )
        self.assertFalse(pos.is_defined_risk)
        self.assertEqual(pos.max_possible_profit, 6000.0)  # Premium received
        self.assertIsNone(pos.max_possible_loss)  # Unbounded loss
        self.assertEqual(pos.current_unrealized_pnl, 500.0)  # (120-110)*50

    def test_risk_calculator_equity_with_stop_loss(self):
        """Equity position with stop loss has defined risk and valid R:R ratio."""
        pos = RiskCalculator.calculate_position_risk(
            position_id="pos_3",
            symbol="RELIANCE",
            side="BUY",
            quantity=100,
            entry_price=2500.0,
            current_price=2520.0,
            instrument_type="equity",
            stop_loss=2450.0,
            take_profit=2600.0,
        )
        self.assertTrue(pos.is_defined_risk)
        self.assertEqual(pos.max_possible_loss, 5000.0)  # (2500-2450)*100
        self.assertEqual(pos.max_possible_profit, 10000.0)  # (2600-2500)*100
        self.assertEqual(pos.risk_to_reward_ratio, 2.0)  # 10000 / 5000

    def test_risk_calculator_multi_leg_payoff_bull_call_spread(self):
        """Terminal payoff analysis correctly computes max profit and max loss for a defined spread."""
        legs = [
            {"leg_id": "l1", "side": "BUY", "quantity": 50, "entry_price": 150.0, "option_type": "CE", "strike": 25000.0},
            {"leg_id": "l2", "side": "SELL", "quantity": 50, "entry_price": 50.0, "option_type": "CE", "strike": 25500.0},
        ]
        # Net debit = (150 - 50) * 50 = 5000. Spread width = (25500 - 25000) * 50 = 25000.
        # Max profit = 25000 - 5000 = 20000. Max loss = 5000.
        max_p, max_l, is_def = RiskCalculator.calculate_multi_leg_payoff_extremes(legs, spot=25100.0)
        self.assertTrue(is_def)
        self.assertAlmostEqual(max_l, 5000.0, delta=10.0)
        self.assertAlmostEqual(max_p, 20000.0, delta=10.0)

    def test_risk_calculator_portfolio_drawdown(self):
        """Portfolio metrics accurately reflect peak equity and percentage drawdown."""
        p1 = RiskCalculator.calculate_position_risk(
            position_id="p1", symbol="INFY", side="BUY", quantity=100, entry_price=1800.0, current_price=1750.0
        )
        # Unrealized PnL = -5000. Realized PnL = -2000. Total daily PnL = -7000.
        port = RiskCalculator.calculate_portfolio_metrics(
            total_capital=100000.0,
            utilized_margin=30000.0,
            daily_realized_pnl=-2000.0,
            positions=[p1],
            peak_equity=105000.0,
            max_drawdown_pct=0.0,
        )
        self.assertEqual(port.daily_unrealized_pnl, -5000.0)
        self.assertEqual(port.total_daily_pnl, -7000.0)
        self.assertEqual(port.current_equity, 93000.0)
        self.assertEqual(port.current_drawdown_amount, 12000.0)  # 105000 - 93000
        self.assertAlmostEqual(port.current_drawdown_pct, 11.43, delta=0.1)

    # =========================================================================
    # B. MARGIN CALCULATOR TESTS
    # =========================================================================

    def test_margin_calculator_long_option_full_premium(self):
        """Long options require 100% premium paid upfront and never more/less."""
        leg = MarginCalculator.calculate_leg_margin(
            leg_id="leg_opt_buy",
            instrument_key="OPT_NIFTY_CE",
            instrument_type="option",
            side="BUY",
            quantity=50,
            price=140.0,
            option_type="CE",
            strike=25000.0,
        )
        self.assertEqual(leg.required_margin, 7000.0)  # 140 * 50
        self.assertEqual(leg.margin_type, "PREMIUM_PAID")

    def test_margin_calculator_short_option_span_exposure(self):
        """Short options require full exchange collateral (SPAN + Exposure), not premium."""
        leg = MarginCalculator.calculate_leg_margin(
            leg_id="leg_opt_sell",
            instrument_key="OPT_NIFTY_CE",
            instrument_type="option",
            side="SELL",
            quantity=50,
            price=140.0,
            option_type="CE",
            strike=25000.0,
            underlying_spot=25000.0,
            custom_margin_pct=15.0,
        )
        # Test-only margin input: 25,000 * 50 * 15% = 187,500.
        self.assertGreater(leg.required_margin, 100000.0)
        self.assertEqual(leg.margin_type, "CONFIGURED_PERCENT")

    def test_margin_calculator_never_offsets_required_with_received_credit(self):
        """Selling an option gives cash credit, but that NEVER reduces required initial collateral."""
        short_leg = [{
            "leg_id": "short_1",
            "side": "SELL",
            "instrument_type": "option",
            "quantity": 50,
            "price": 200.0,  # 10,000 received
            "option_type": "CE",
            "strike": 25000.0,
        }]
        res = MarginCalculator.calculate_multi_leg_margin(
            legs=short_leg,
            available_capital=50000.0,
            underlying_spot=25000.0,
            margin_parameters={
                "span_pct": 0.15,
                "exposure_pct": 0.02,
                "needs_verification": False,
            },
            effective_date=date(2026, 11, 19),
        )
        self.assertEqual(res.total_premium_received, 10000.0)
        self.assertGreater(res.total_required_margin, 100000.0)
        # Even though 10,000 was received, required margin is > 1 lakh and must fail deployment with 50k capital
        self.assertFalse(res.is_deployable)
        self.assertEqual(res.status, "INSUFFICIENT_FUNDS")

    def test_margin_calculator_spread_benefit_relief(self):
        """Bull Call Spread receives margin discount compared to independent leg calculations."""
        naked_short = [{
            "leg_id": "short_c", "side": "SELL", "instrument_type": "option",
            "quantity": 50, "price": 100.0, "option_type": "CE", "strike": 25000.0
        }]
        hedged_spread = [
            {"leg_id": "long_c", "side": "BUY", "instrument_type": "option", "quantity": 50, "price": 200.0, "option_type": "CE", "strike": 24800.0},
            {"leg_id": "short_c", "side": "SELL", "instrument_type": "option", "quantity": 50, "price": 100.0, "option_type": "CE", "strike": 25000.0},
        ]
        parameters = {
            "span_pct": 0.15,
            "exposure_pct": 0.02,
            "needs_verification": False,
        }
        res_naked = MarginCalculator.calculate_multi_leg_margin(
            naked_short,
            available_capital=200000.0,
            underlying_spot=25000.0,
            margin_parameters=parameters,
            effective_date=date(2026, 11, 19),
        )
        res_hedged = MarginCalculator.calculate_multi_leg_margin(
            hedged_spread,
            available_capital=200000.0,
            underlying_spot=25000.0,
            margin_parameters=parameters,
            effective_date=date(2026, 11, 19),
        )

        self.assertGreater(res_hedged.spread_benefit_discount, 0.0)
        self.assertLess(res_hedged.total_required_margin, res_naked.total_required_margin + (200.0 * 50))

    # =========================================================================
    # C. CHARGE CALCULATOR TESTS
    # =========================================================================

    def test_charge_calculator_date_effective_stt_hike(self):
        """Verifies STT hike on Options Sell transitions from 0.1% to 0.15% after April 1, 2026."""
        # 1. Trade before hike (e.g. 15 March 2026)
        pre_hike = ChargeCalculator.calculate_exit_charges(
            side="SELL",
            quantity=50,
            price=200.0,  # Turnover = 10,000
            product="OPTIONS",
            instrument_type="options",
            timestamp="2026-03-15",
        )
        # STT = 0.1% of 10,000 = 10.0
        self.assertEqual(pre_hike.stt, 10.0)
        self.assertEqual(pre_hike.effective_stt_schedule, "Pre-April-2026")

        # 2. Trade after hike (e.g. 15 April 2026)
        post_hike = ChargeCalculator.calculate_exit_charges(
            side="SELL",
            quantity=50,
            price=200.0,  # Turnover = 10,000
            product="OPTIONS",
            instrument_type="options",
            timestamp="2026-04-15",
        )
        # STT = 0.15% of 10,000 = 15.0
        self.assertEqual(post_hike.stt, 15.0)
        self.assertEqual(post_hike.effective_stt_schedule, "Post-April-2026")

    def test_charge_calculator_roundtrip_pnl_reconciliation(self):
        """Exact gross PnL, charges, and net PnL reconciliation."""
        # Buy @ 100, Sell @ 150, Qty = 50. Gross PnL = (150-100)*50 = 2500.
        rt = ChargeCalculator.calculate_roundtrip(
            entry_side="BUY",
            quantity=50,
            entry_price=100.0,
            exit_price=150.0,
            product="OPTIONS",
            instrument_type="options",
            exchange="NSE",
            entry_time="2026-11-19",
            exit_time="2026-11-19",
        )
        self.assertEqual(rt.gross_pnl, 2500.0)
        self.assertGreater(rt.total_charges, 40.0)  # Brokerage is 20 + 20 = 40 + taxes
        self.assertEqual(rt.net_pnl, round(2500.0 - rt.total_charges, 2))
        self.assertGreater(rt.brokerage, 0.0)
        self.assertGreater(rt.gst, 0.0)

    # =========================================================================
    # D. RISK GUARD TESTS
    # =========================================================================

    def test_risk_guard_blocks_on_daily_loss(self):
        """RiskGuard immediately rejects new orders once daily loss limit is hit."""
        guard = RiskGuard(limits=RiskLimitsConfig(max_daily_loss=5000.0))
        res = guard.evaluate_order(
            strategy_id="strat_1",
            instrument_id=1,
            symbol="NIFTY",
            side="BUY",
            quantity=50,
            price=100.0,
            available_capital=100000.0,
            daily_realized_pnl=-5500.0,  # Breached!
            daily_unrealized_pnl=0.0,
        )
        self.assertFalse(res.approved)
        self.assertEqual(res.status, RiskGuardStatus.REJECTED)
        self.assertTrue(any("Daily loss limit breached" in r for r in res.rejection_reasons))

    def test_risk_guard_blocks_duplicate_orders(self):
        """RiskGuard detects and blocks identical duplicate orders submitted within window."""
        guard = RiskGuard(limits=RiskLimitsConfig(duplicate_order_window_seconds=3.0))
        t1 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=UTC)
        t2 = datetime(2026, 11, 19, 10, 0, 1, tzinfo=UTC)  # 1s later

        # First order -> approved
        r1 = guard.evaluate_order(
            strategy_id="strat_1", instrument_id=1, symbol="NIFTY", side="BUY",
            quantity=50, price=100.0, available_capital=100000.0, daily_realized_pnl=0.0,
            daily_unrealized_pnl=0.0,
            current_time=t1,
        )
        self.assertTrue(r1.approved)

        # Duplicate order within window -> rejected
        r2 = guard.evaluate_order(
            strategy_id="strat_1", instrument_id=1, symbol="NIFTY", side="BUY",
            quantity=50, price=100.0, available_capital=100000.0, daily_realized_pnl=0.0,
            daily_unrealized_pnl=0.0,
            current_time=t2,
        )
        self.assertFalse(r2.approved)
        self.assertTrue(any("Duplicate order detected" in r for r in r2.rejection_reasons))

    def test_risk_guard_blocks_stale_quotes(self):
        """RiskGuard protects execution against stale market data feeds."""
        guard = RiskGuard(limits=RiskLimitsConfig(stale_feed_timeout_seconds=30.0))
        now = datetime(2026, 11, 19, 10, 0, 0, tzinfo=UTC)
        stale_time = now - timedelta(seconds=45)  # 45s old

        res = guard.evaluate_order(
            strategy_id="strat_1", instrument_id=1, symbol="NIFTY", side="BUY",
            quantity=50, price=100.0, available_capital=100000.0, daily_realized_pnl=0.0,
            daily_unrealized_pnl=0.0,
            quote_timestamp=stale_time, current_time=now,
        )
        self.assertFalse(res.approved)
        self.assertTrue(any("Market quote is stale" in r for r in res.rejection_reasons))

    def test_risk_guard_blocks_wide_or_crossed_spreads(self):
        """RiskGuard rejects orders if market is illiquid or crossed."""
        guard = RiskGuard(limits=RiskLimitsConfig(max_spread_pct=3.0))

        # 1. Wide spread: Bid 100, Ask 110 (Spread = 10, Mid = 105 => ~9.5%)
        res_wide = guard.evaluate_order(
            strategy_id="strat_1", instrument_id=1, symbol="NIFTY", side="BUY",
            quantity=50, price=105.0, available_capital=100000.0, daily_realized_pnl=0.0,
            daily_unrealized_pnl=0.0,
            bid_price=100.0, ask_price=110.0,
        )
        self.assertFalse(res_wide.approved)
        self.assertTrue(any("Bid-Ask spread" in r for r in res_wide.rejection_reasons))

        # 2. Crossed market: Bid 110 > Ask 100
        res_crossed = guard.evaluate_order(
            strategy_id="strat_1", instrument_id=1, symbol="NIFTY", side="BUY",
            quantity=50, price=105.0, available_capital=100000.0, daily_realized_pnl=0.0,
            daily_unrealized_pnl=0.0,
            bid_price=110.0, ask_price=100.0,
        )
        self.assertFalse(res_crossed.approved)
        self.assertTrue(any("Crossed market" in r for r in res_crossed.rejection_reasons))

    def test_risk_guard_emergency_halt_and_resume(self):
        """RiskGuard halts system on extreme drawdown and records complete audit decisions."""
        guard = RiskGuard(limits=RiskLimitsConfig(emergency_drawdown_pct=15.0))
        port = PortfolioRiskMetrics(
            total_capital=100000.0, utilized_margin=0.0, available_margin=100000.0,
            margin_utilization_pct=0.0, total_notional_exposure=0.0, daily_realized_pnl=-20000.0,
            daily_unrealized_pnl=0.0, total_daily_pnl=-20000.0, peak_equity=100000.0,
            current_equity=80000.0, current_drawdown_amount=20000.0, current_drawdown_pct=20.0,
            max_drawdown_pct=20.0, open_positions_count=0, open_risk_amount=0.0,
        )
        should_halt, _reason = guard.evaluate_emergency_exit(port)
        self.assertTrue(should_halt)
        self.assertTrue(guard.is_halted)

        # In halted state, all new orders are blocked
        r = guard.evaluate_order(
            strategy_id="s1", instrument_id=1, symbol="NIFTY", side="BUY", quantity=50, price=100.0,
            available_capital=100000.0, daily_realized_pnl=0.0,
            daily_unrealized_pnl=0.0,
        )
        self.assertEqual(r.status, RiskGuardStatus.HALTED)
        self.assertFalse(r.approved)

        # Audit log preserved
        self.assertGreater(len(guard.audit_log), 0)

        # Manual resume
        guard.resume_trading()
        self.assertFalse(guard.is_halted)


if __name__ == "__main__":
    unittest.main()
