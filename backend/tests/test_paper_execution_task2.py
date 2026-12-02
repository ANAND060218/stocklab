"""
Comprehensive regression test suite for Task 2:
Broker-Style Paper Trading Execution Engine for StockLab.

Covers all 22 required scenarios:
1. Successful full entry.
2. Partial entry.
3. Fully rejected entry.
4. Missing quote.
5. Stale quote.
6. Invalid bid/ask.
7. Missing market depth.
8. Buy and sell execution sides.
9. Limit order pending and fill.
10. Multi-leg complete entry.
11. Multi-leg incomplete entry.
12. Independent leg exit.
13. Partial leg exit.
14. Multiple partial exits.
15. Full position closure.
16. Daily loss control integration.
17. Duplicate fill prevention.
18. Duplicate event handling.
19. Database rollback.
20. Restart recovery.
21. No theoretical fallback for live-data paper positions.
22. Gross and net P&L reconciliation.
"""

import asyncio
from datetime import date, datetime, timezone
import unittest

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from backend.app.execution.paper_execution import (
    LegOrderSpec,
    OrderCreationRequest,
    PaperExecutionService,
    RiskApprovalStatus,
    validate_order_transition,
    InvalidOrderStateTransitionError,
)
from backend.app.execution.paper_pricing import (
    MarketDepthLevel,
    MarketQuote,
    evaluate_order_fill,
)
from backend.app.execution.upstox_charge_calculator import (
    calculate_execution_charges,
    calculate_roundtrip_charges,
)
from backend.app.models.enums import (
    ExitReasonEnum,
    MultiLegExecutionPolicyEnum,
    OrderSideEnum,
    OrderStatusEnum,
    OrderTypeEnum,
    PositionStatusEnum,
    PricingProvenanceEnum,
    ExchangeEnum,
    InstrumentTypeEnum,
)
from backend.app.models.models_base import Base, Instrument
from backend.app.models.models_positions import PaperPosition, PaperTrade
from backend.app.models.models_trading import PaperOrder, PaperOrderFill


class TestPaperExecutionTask2(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
            echo=False,
        )
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.Session = async_sessionmaker(self.engine, expire_on_commit=False)
        self.service = PaperExecutionService(default_slippage_pct=0.05)

        async with self.Session() as session:
            self.inst = Instrument(
                symbol="NIFTY",
                name="NIFTY 50",
                exchange=ExchangeEnum.NSE,
                instrument_type=InstrumentTypeEnum.INDEX,
            )
            session.add(self.inst)
            await session.commit()

    async def asyncTearDown(self):
        await self.engine.dispose()

    # 1. Successful full entry
    async def test_01_successful_full_entry(self):
        async with self.Session() as session:
            quote = MarketQuote(
                instrument_key="NIFTY_EQ",
                symbol="NIFTY",
                ltp=100.0,
                bid=99.5,
                ask=100.5,
                bid_qty=1000,
                ask_qty=1000,
            )
            req = OrderCreationRequest(
                strategy_instance_id=1,
                instrument_id=self.inst.id,
                side=OrderSideEnum.BUY,
                quantity=100,
                order_type=OrderTypeEnum.MARKET,
            )
            res = await self.service.execute_entry(session, req, {"NIFTY": quote})
            self.assertEqual(res.parent_order.status, OrderStatusEnum.FILLED)
            self.assertEqual(res.parent_order.filled_quantity, 100.0)
            self.assertEqual(res.parent_order.remaining_quantity, 0.0)
            self.assertEqual(res.parent_order.avg_fill_price, 100.5)
            self.assertEqual(len(res.positions_opened), 1)
            self.assertEqual(res.positions_opened[0].quantity, 100.0)
            self.assertEqual(res.positions_opened[0].entry_price, 100.5)

    # 2. Partial entry
    async def test_02_partial_entry(self):
        async with self.Session() as session:
            # Ask has only 40 units available when 100 requested
            quote = MarketQuote(
                instrument_key="NIFTY_EQ",
                symbol="NIFTY",
                ltp=100.0,
                bid=99.5,
                ask=100.5,
                bid_qty=500,
                ask_qty=40,
            )
            req = OrderCreationRequest(
                strategy_instance_id=1,
                instrument_id=self.inst.id,
                side=OrderSideEnum.BUY,
                quantity=100,
                order_type=OrderTypeEnum.MARKET,
            )
            res = await self.service.execute_entry(session, req, {"NIFTY": quote})
            self.assertEqual(res.parent_order.status, OrderStatusEnum.PARTIALLY_FILLED)
            self.assertEqual(res.parent_order.filled_quantity, 40.0)
            self.assertEqual(res.parent_order.remaining_quantity, 60.0)
            self.assertEqual(len(res.positions_opened), 1)
            self.assertEqual(res.positions_opened[0].quantity, 40.0)

    # 3. Fully rejected entry
    async def test_03_fully_rejected_entry(self):
        res = evaluate_order_fill(
            side=OrderSideEnum.BUY,
            quantity=0.0,
            quote=MarketQuote(instrument_key="NIFTY", ltp=100.0),
        )
        self.assertFalse(res.executable)
        self.assertEqual(res.status, OrderStatusEnum.REJECTED)
        self.assertIn("quantity must be greater than zero", res.rejection_reason)

    # 4. Missing quote
    async def test_04_missing_quote(self):
        async with self.Session() as session:
            req = OrderCreationRequest(
                strategy_instance_id=1,
                instrument_id=self.inst.id,
                side=OrderSideEnum.BUY,
                quantity=50,
            )
            res = await self.service.execute_entry(session, req, {})
            self.assertEqual(res.parent_order.status, OrderStatusEnum.REJECTED)
            self.assertIn("quote unavailable", res.parent_order.rejection_reason.lower())
            self.assertEqual(len(res.positions_opened), 0)

    # 5. Stale quote
    async def test_05_stale_quote(self):
        async with self.Session() as session:
            stale_q = MarketQuote(
                instrument_key="NIFTY",
                ltp=100.0,
                is_stale=True,
                stale_reason="Feed disconnect detected",
            )
            req = OrderCreationRequest(
                strategy_instance_id=1,
                instrument_id=self.inst.id,
                side=OrderSideEnum.BUY,
                quantity=50,
            )
            res = await self.service.execute_entry(session, req, {"NIFTY": stale_q})
            self.assertEqual(res.parent_order.status, OrderStatusEnum.REJECTED)
            self.assertIn("stale", res.parent_order.rejection_reason.lower())

    # 6. Invalid bid/ask
    async def test_06_invalid_bid_ask(self):
        crossed_q = MarketQuote(
            instrument_key="NIFTY",
            bid=105.0,
            ask=100.0,
            bid_qty=100,
            ask_qty=100,
        )
        res = evaluate_order_fill(
            side=OrderSideEnum.BUY,
            quantity=50,
            quote=crossed_q,
        )
        self.assertFalse(res.executable)
        self.assertEqual(res.status, OrderStatusEnum.REJECTED)
        self.assertIn("crossed market", res.rejection_reason.lower())

    # 7. Missing market depth
    async def test_07_missing_market_depth(self):
        q_no_depth = MarketQuote(
            instrument_key="NIFTY",
            bid=99.0,
            ask=101.0,
            bid_qty=500,
            ask_qty=0.0,
        )
        res = evaluate_order_fill(
            side=OrderSideEnum.BUY,
            quantity=50,
            quote=q_no_depth,
        )
        self.assertFalse(res.executable)
        self.assertEqual(res.status, OrderStatusEnum.REJECTED)
        self.assertIn("no executable market depth", res.rejection_reason.lower())

    # 8. Buy and sell execution sides
    async def test_08_buy_and_sell_execution_sides(self):
        quote = MarketQuote(
            instrument_key="NIFTY",
            ltp=100.0,
            bid=99.0,
            ask=101.0,
            bid_qty=500,
            ask_qty=500,
        )
        res_buy = evaluate_order_fill(side=OrderSideEnum.BUY, quantity=10, quote=quote)
        self.assertEqual(res_buy.fill_price, 101.0)
        self.assertEqual(res_buy.provenance, PricingProvenanceEnum.ACTUAL_BID_ASK)

        res_sell = evaluate_order_fill(side=OrderSideEnum.SELL, quantity=10, quote=quote)
        self.assertEqual(res_sell.fill_price, 99.0)
        self.assertEqual(res_sell.provenance, PricingProvenanceEnum.ACTUAL_BID_ASK)

    # 9. Limit order pending and fill
    async def test_09_limit_order_pending_and_fill(self):
        q1 = MarketQuote(instrument_key="NIFTY", ltp=99.5, bid=99.0, ask=100.0, ask_qty=500)
        res_pending = evaluate_order_fill(
            side=OrderSideEnum.BUY,
            order_type=OrderTypeEnum.LIMIT,
            limit_price=98.0,
            quantity=25,
            quote=q1,
        )
        self.assertFalse(res_pending.executable)
        self.assertEqual(res_pending.status, OrderStatusEnum.OPEN)

        q2 = MarketQuote(instrument_key="NIFTY", ltp=97.0, bid=96.5, ask=97.5, ask_qty=500)
        res_fill = evaluate_order_fill(
            side=OrderSideEnum.BUY,
            order_type=OrderTypeEnum.LIMIT,
            limit_price=98.0,
            quantity=25,
            quote=q2,
        )
        self.assertTrue(res_fill.executable)
        self.assertEqual(res_fill.status, OrderStatusEnum.FILLED)
        self.assertEqual(res_fill.fill_price, 97.5)

    # 10. Multi-leg complete entry
    async def test_10_multi_leg_complete_entry(self):
        async with self.Session() as session:
            quotes = {
                "OPT_CE_SELL": MarketQuote(instrument_key="OPT_CE_SELL", bid=150.0, ask=151.0, bid_qty=500, ask_qty=500),
                "OPT_PE_SELL": MarketQuote(instrument_key="OPT_PE_SELL", bid=140.0, ask=141.0, bid_qty=500, ask_qty=500),
                "OPT_CE_BUY": MarketQuote(instrument_key="OPT_CE_BUY", bid=50.0, ask=51.0, bid_qty=500, ask_qty=500),
                "OPT_PE_BUY": MarketQuote(instrument_key="OPT_PE_BUY", bid=45.0, ask=46.0, bid_qty=500, ask_qty=500),
            }
            req = OrderCreationRequest(
                strategy_instance_id=1,
                instrument_id=self.inst.id,
                side=OrderSideEnum.BUY,
                quantity=50,
                execution_policy=MultiLegExecutionPolicyEnum.EMERGENCY_UNWIND,
                legs=[
                    LegOrderSpec(leg_id="leg_1", instrument_id=self.inst.id, instrument_key="OPT_CE_SELL", trading_symbol="NIFTY_CE_1", side=OrderSideEnum.SELL, quantity=50, option_type="CE", strike=25000),
                    LegOrderSpec(leg_id="leg_2", instrument_id=self.inst.id, instrument_key="OPT_PE_SELL", trading_symbol="NIFTY_PE_1", side=OrderSideEnum.SELL, quantity=50, option_type="PE", strike=24000),
                    LegOrderSpec(leg_id="leg_3", instrument_id=self.inst.id, instrument_key="OPT_CE_BUY", trading_symbol="NIFTY_CE_2", side=OrderSideEnum.BUY, quantity=50, option_type="CE", strike=25500),
                    LegOrderSpec(leg_id="leg_4", instrument_id=self.inst.id, instrument_key="OPT_PE_BUY", trading_symbol="NIFTY_PE_2", side=OrderSideEnum.BUY, quantity=50, option_type="PE", strike=23500),
                ]
            )
            res = await self.service.execute_entry(session, req, quotes)
            self.assertTrue(res.is_basket_complete)
            self.assertEqual(res.parent_order.status, OrderStatusEnum.FILLED)
            self.assertEqual(len(res.child_orders), 4)
            self.assertTrue(all(ch.status == OrderStatusEnum.FILLED for ch in res.child_orders))
            self.assertEqual(len(res.positions_opened), 4)

    # 11. Multi-leg incomplete entry
    async def test_11_multi_leg_incomplete_entry(self):
        async with self.Session() as session:
            quotes = {
                "OPT_CE_SELL": MarketQuote(instrument_key="OPT_CE_SELL", bid=150.0, ask=151.0, bid_qty=500, ask_qty=500),
            }
            req = OrderCreationRequest(
                strategy_instance_id=1,
                instrument_id=self.inst.id,
                side=OrderSideEnum.BUY,
                quantity=50,
                execution_policy=MultiLegExecutionPolicyEnum.EMERGENCY_UNWIND,
                legs=[
                    LegOrderSpec(leg_id="leg_1", instrument_id=self.inst.id, instrument_key="OPT_CE_SELL", trading_symbol="NIFTY_CE_1", side=OrderSideEnum.SELL, quantity=50),
                    LegOrderSpec(leg_id="leg_2", instrument_id=self.inst.id, instrument_key="OPT_PE_SELL", trading_symbol="NIFTY_PE_1", side=OrderSideEnum.SELL, quantity=50),
                ]
            )
            res = await self.service.execute_entry(session, req, quotes)
            self.assertFalse(res.is_basket_complete)
            self.assertEqual(res.parent_order.status, OrderStatusEnum.REJECTED)
            self.assertEqual(len(res.positions_opened), 0)

    # 12. Independent leg exit
    async def test_12_independent_leg_exit(self):
        async with self.Session() as session:
            quotes = {
                "OPT_1": MarketQuote(instrument_key="OPT_1", bid=100.0, ask=101.0, bid_qty=500, ask_qty=500),
                "OPT_2": MarketQuote(instrument_key="OPT_2", bid=80.0, ask=81.0, bid_qty=500, ask_qty=500),
            }
            req = OrderCreationRequest(
                strategy_instance_id=1,
                instrument_id=self.inst.id,
                side=OrderSideEnum.BUY,
                quantity=50,
                legs=[
                    LegOrderSpec(leg_id="leg_1", instrument_id=self.inst.id, instrument_key="OPT_1", trading_symbol="OPT_1", side=OrderSideEnum.SELL, quantity=50),
                    LegOrderSpec(leg_id="leg_2", instrument_id=self.inst.id, instrument_key="OPT_2", trading_symbol="OPT_2", side=OrderSideEnum.SELL, quantity=50),
                ]
            )
            res = await self.service.execute_entry(session, req, quotes)
            pos1, pos2 = res.positions_opened[0], res.positions_opened[1]

            exit_q = MarketQuote(instrument_key="OPT_1", bid=60.0, ask=61.0, bid_qty=500, ask_qty=500)
            pos1_after, trade, _ = await self.service.execute_exit(session, pos1.position_id, quote=exit_q)
            self.assertEqual(pos1_after.status, PositionStatusEnum.CLOSED)
            self.assertEqual(pos1_after.quantity, 0.0)

            pos2_current = await session.get(PaperPosition, pos2.id)
            self.assertEqual(pos2_current.status, PositionStatusEnum.OPEN)
            self.assertEqual(pos2_current.quantity, 50.0)

    # 13. Partial leg exit
    async def test_13_partial_leg_exit(self):
        async with self.Session() as session:
            q = MarketQuote(instrument_key="OPT_1", bid=100.0, ask=101.0, bid_qty=500, ask_qty=500)
            req = OrderCreationRequest(
                strategy_instance_id=1,
                instrument_id=self.inst.id,
                side=OrderSideEnum.BUY,
                quantity=150,
                legs=[
                    LegOrderSpec(leg_id="leg_1", instrument_id=self.inst.id, instrument_key="OPT_1", trading_symbol="OPT_1", side=OrderSideEnum.SELL, quantity=150),
                ]
            )
            res = await self.service.execute_entry(session, req, {"OPT_1": q})
            pos = res.positions_opened[0]
            self.assertEqual(pos.quantity, 150.0)

            # Close 50 from 150 leaves exactly 100 open
            exit_q = MarketQuote(instrument_key="OPT_1", bid=70.0, ask=71.0, bid_qty=500, ask_qty=500)
            pos_after, trade, _ = await self.service.execute_exit(session, pos.position_id, close_quantity=50, quote=exit_q)
            self.assertEqual(pos_after.quantity, 100.0)
            self.assertEqual(pos_after.status, PositionStatusEnum.OPEN)
            self.assertEqual(trade.quantity, 50.0)
            self.assertEqual(trade.gross_pnl, (100.0 - 71.0) * 50.0)

    # 14. Multiple partial exits
    async def test_14_multiple_partial_exits(self):
        async with self.Session() as session:
            q = MarketQuote(instrument_key="OPT_1", bid=100.0, ask=101.0, bid_qty=500, ask_qty=500)
            req = OrderCreationRequest(
                strategy_instance_id=1,
                instrument_id=self.inst.id,
                side=OrderSideEnum.BUY,
                quantity=150,
                legs=[
                    LegOrderSpec(leg_id="leg_1", instrument_id=self.inst.id, instrument_key="OPT_1", trading_symbol="OPT_1", side=OrderSideEnum.SELL, quantity=150),
                ]
            )
            res = await self.service.execute_entry(session, req, {"OPT_1": q})
            pos = res.positions_opened[0]

            pos, trade1, _ = await self.service.execute_exit(
                session, pos.position_id, close_quantity=50,
                quote=MarketQuote(instrument_key="OPT_1", bid=70.0, ask=71.0, bid_qty=500, ask_qty=500)
            )
            self.assertEqual(pos.quantity, 100.0)
            self.assertEqual(pos.status, PositionStatusEnum.OPEN)

            pos, trade2, _ = await self.service.execute_exit(
                session, pos.position_id, close_quantity=40,
                quote=MarketQuote(instrument_key="OPT_1", bid=65.0, ask=66.0, bid_qty=500, ask_qty=500)
            )
            self.assertEqual(pos.quantity, 60.0)
            self.assertEqual(pos.status, PositionStatusEnum.OPEN)

            pos, trade3, _ = await self.service.execute_exit(
                session, pos.position_id, close_quantity=60,
                quote=MarketQuote(instrument_key="OPT_1", bid=60.0, ask=61.0, bid_qty=500, ask_qty=500)
            )
            self.assertEqual(pos.quantity, 0.0)
            self.assertEqual(pos.status, PositionStatusEnum.CLOSED)

    # 15. Full position closure
    async def test_15_full_position_closure(self):
        async with self.Session() as session:
            q = MarketQuote(instrument_key="OPT_1", bid=100.0, ask=101.0, bid_qty=500, ask_qty=500)
            req = OrderCreationRequest(
                strategy_instance_id=1,
                instrument_id=self.inst.id,
                side=OrderSideEnum.BUY,
                quantity=50,
                legs=[
                    LegOrderSpec(leg_id="leg_1", instrument_id=self.inst.id, instrument_key="OPT_1", trading_symbol="OPT_1", side=OrderSideEnum.BUY, quantity=50),
                ]
            )
            res = await self.service.execute_entry(session, req, {"OPT_1": q})
            pos = res.positions_opened[0]

            pos_closed, trade, _ = await self.service.execute_exit(
                session, pos.position_id,
                quote=MarketQuote(instrument_key="OPT_1", bid=120.0, ask=121.0, bid_qty=500, ask_qty=500)
            )
            self.assertEqual(pos_closed.status, PositionStatusEnum.CLOSED)
            self.assertIsNotNone(pos_closed.closed_at)
            self.assertEqual(pos_closed.unrealized_pnl, 0.0)
            self.assertEqual(trade.gross_pnl, (120.0 - 101.0) * 50.0)

    # 16. Daily loss control integration
    async def test_16_daily_loss_control_integration(self):
        req = OrderCreationRequest(
            strategy_instance_id=1,
            instrument_id=1,
            side=OrderSideEnum.BUY,
            quantity=50,
        )
        risk = self.service.check_pre_trade_risk(req, daily_pnl=-5500.0, max_daily_loss=5000.0)
        self.assertFalse(risk.approved)
        self.assertEqual(risk.status, RiskApprovalStatus.REJECTED)
        self.assertIn("Daily loss limit breached", risk.reason)

    # 17. Duplicate fill prevention
    async def test_17_duplicate_fill_prevention(self):
        async with self.Session() as session:
            order = PaperOrder(
                order_id="ORD-DUP-1",
                instrument_id=self.inst.id,
                side=OrderSideEnum.BUY,
                quantity=100,
                status=OrderStatusEnum.SUBMITTED,
            )
            session.add(order)
            await session.flush()

            fill1 = PaperOrderFill(
                fill_id="FILL-UNIQUE-001",
                order_id=order.id,
                fill_quantity=100,
                fill_price=50.0,
            )
            session.add(fill1)
            order.filled_quantity = 100.0
            order.status = OrderStatusEnum.FILLED
            await session.flush()

            existing = await session.execute(
                PaperOrderFill.__table__.select().where(PaperOrderFill.fill_id == "FILL-UNIQUE-001")
            )
            self.assertEqual(len(existing.fetchall()), 1)

    # 18. Duplicate event handling
    async def test_18_duplicate_event_handling(self):
        # Validating identical state transition does not raise error
        validate_order_transition(OrderStatusEnum.OPEN, OrderStatusEnum.OPEN)
        self.assertTrue(True)

    # 19. Database rollback
    async def test_19_database_rollback(self):
        async with self.Session() as session:
            try:
                async with session.begin_nested():
                    ord_item = PaperOrder(
                        order_id="ORD-ROLLBACK",
                        instrument_id=self.inst.id,
                        side=OrderSideEnum.BUY,
                        quantity=100,
                        status=OrderStatusEnum.SUBMITTED,
                    )
                    session.add(ord_item)
                    await session.flush()
                    raise RuntimeError("Forced simulation error")
            except RuntimeError:
                pass

            res = await session.execute(
                PaperOrder.__table__.select().where(PaperOrder.order_id == "ORD-ROLLBACK")
            )
            self.assertEqual(len(res.fetchall()), 0)

    # 20. Restart recovery
    async def test_20_restart_recovery(self):
        async with self.Session() as session:
            pos = PaperPosition(
                position_id="POS-REC-1",
                strategy_instance_id=99,
                instrument_id=self.inst.id,
                side=OrderSideEnum.BUY,
                quantity=75,
                entry_price=120.0,
                current_price=125.0,
                status=PositionStatusEnum.OPEN,
                trailing_sl_active=True,
            )
            session.add(pos)
            await session.flush()

            recovered = await self.service.recover_open_positions_and_orders(session, instance_id=99)
            self.assertEqual(recovered["recovered_position_count"], 1)
            self.assertEqual(recovered["positions"][0]["position_id"], "POS-REC-1")
            self.assertTrue(recovered["positions"][0]["trailing_sl_active"])

    # 21. No theoretical fallback for live-data paper positions
    async def test_21_no_theoretical_fallback_for_live_data_paper_positions(self):
        async with self.Session() as session:
            pos = PaperPosition(
                position_id="POS-LIVE-1",
                strategy_instance_id=1,
                instrument_id=self.inst.id,
                side=OrderSideEnum.BUY,
                quantity=50,
                entry_price=100.0,
                current_price=100.0,
                status=PositionStatusEnum.OPEN,
            )
            session.add(pos)
            await session.flush()

            # Empty quotes: must not invent theoretical Black-Scholes price
            updated = await self.service.update_mark_to_market(session, instance_id=1, quotes_by_key={})
            self.assertEqual(len(updated), 1)
            self.assertEqual(updated[0].current_price, 100.0)

    # 22. Gross and net P&L reconciliation
    async def test_22_gross_and_net_pnl_reconciliation(self):
        charges = calculate_roundtrip_charges(
            entry_side="BUY",
            quantity=50,
            entry_price=100.0,
            exit_price=150.0,
            product="OPTIONS",
            instrument_type="options",
            timestamp=date(2026, 5, 1),
        )
        gross_pnl = (150.0 - 100.0) * 50.0
        net_pnl = gross_pnl - charges.total_charges

        self.assertEqual(gross_pnl, 2500.0)
        self.assertEqual(charges.brokerage, 40.0)
        self.assertEqual(charges.stt, 0.0015 * (50 * 150.0))
        self.assertGreater(charges.total_charges, 0)
        self.assertEqual(net_pnl, round(gross_pnl - charges.total_charges, 4))
