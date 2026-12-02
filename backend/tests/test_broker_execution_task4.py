"""
Comprehensive Unit and Regression Test Suite for Task 4:
Real Broker Execution, Order Lifecycle, Timeout Safety, and Reconciliation Engine.
"""

from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch
from datetime import datetime, timezone
import uuid

from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession

from backend.app.models.models_base import Base, Instrument
from backend.app.models.models_strategy import StrategyConfig, StrategyInstance
from backend.app.models.models_trading import BrokerOrder, BrokerTrade
from backend.app.models.enums import OrderSideEnum, OrderStatusEnum, StrategyStatusEnum
from backend.app.execution.broker_execution_service import (
    BrokerExecutionService,
    BrokerOrderIntent,
    BrokerExecutionError,
    PositionMismatchError,
    PositionReconciliationReport,
)
from backend.app.execution.upstox_orders import UpstoxOrderError


class TestBrokerExecutionTask4(unittest.IsolatedAsyncioTestCase):
    """Test suite covering all requirements of Task 4."""

    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
        self.Session = async_sessionmaker(bind=self.engine, expire_on_commit=False, class_=AsyncSession)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        self.service = BrokerExecutionService()

        # Seed test instrument, strategy, and instance
        async with self.Session() as session:
            self.inst = Instrument(symbol="RELIANCE", name="Reliance Industries", exchange="NSE", lot_size=1)
            session.add(self.inst)
            await session.flush()

            self.strat = StrategyConfig(
                name="Live Test Strat",
                strategy_type="pine",
                config_json={"symbol": "RELIANCE", "timeframe": "5m"},
            )
            session.add(self.strat)
            await session.flush()

            self.instance = StrategyInstance(
                strategy_id=self.strat.id,
                instance_name="Live Test Instance",
                current_position="FLAT",
                position_qty=0,
                allocated_capital=100000.0,
            )
            session.add(self.instance)
            await session.commit()

    async def asyncTearDown(self):
        await self.engine.dispose()

    # =========================================================================
    # 1. SAFETY & LIVE AUTHORIZATION
    # =========================================================================

    def test_01_global_live_trading_disabled_by_default(self):
        """Global live trading is disabled by default; real orders cannot be sent."""
        with patch("backend.app.execution.broker_execution_service.settings.ENABLE_LIVE_TRADING", False):
            with self.assertRaises(BrokerExecutionError) as ctx:
                self.service.validate_live_authorization(
                    strategy_source="pine",
                    instrument_type="equity",
                    symbol="RELIANCE",
                    quantity=5,
                    price=2500.0,
                )
            self.assertIn("globally DISABLED", str(ctx.exception))

    def test_02_algoverse_live_deployment_strictly_rejected(self):
        """Algoverse live deployment must be rejected under all circumstances."""
        with patch("backend.app.execution.broker_execution_service.settings.ENABLE_LIVE_TRADING", True):
            with self.assertRaises(BrokerExecutionError) as ctx:
                self.service.validate_live_authorization(
                    strategy_source="algoverse",
                    instrument_type="equity",
                    symbol="RELIANCE",
                    quantity=5,
                    price=2500.0,
                )
            self.assertIn("Algoverse multi-case/multi-leg live broker execution is strictly prohibited", str(ctx.exception))

    def test_03_real_options_trading_strictly_disabled(self):
        """Real options broker orders are rejected."""
        with patch("backend.app.execution.broker_execution_service.settings.ENABLE_LIVE_TRADING", True):
            with self.assertRaises(BrokerExecutionError) as ctx:
                self.service.validate_live_authorization(
                    strategy_source="pine",
                    instrument_type="option",
                    symbol="NIFTY26NOV25000CE",
                    quantity=50,
                    price=120.0,
                )
            self.assertIn("Real options trading is currently disabled", str(ctx.exception))

    def test_04_quantity_and_notional_limits_enforced(self):
        """Orders exceeding max quantity or max notional are rejected."""
        with patch("backend.app.execution.broker_execution_service.settings.ENABLE_LIVE_TRADING", True):
            with patch("backend.app.execution.broker_execution_service.settings.LIVE_MAX_ORDER_QUANTITY", 10):
                with self.assertRaises(BrokerExecutionError) as ctx:
                    self.service.validate_live_authorization(
                        strategy_source="pine",
                        instrument_type="equity",
                        symbol="RELIANCE",
                        quantity=25,  # Exceeds 10
                        price=100.0,
                    )
                self.assertIn("violates limits", str(ctx.exception))

    # =========================================================================
    # 2. DURABLE ORDER INTENTS & LIFECYCLE
    # =========================================================================

    async def test_05_durable_intent_created_before_network_call(self):
        """Durable order intent is persisted in database before network execution."""
        async with self.Session() as session:
            intent = BrokerOrderIntent(
                intent_id=f"INT-{uuid.uuid4().hex[:12]}",
                client_order_id=uuid.uuid4().hex,
                strategy_instance_id=self.instance.id,
                instrument_id=self.inst.id,
                symbol="RELIANCE",
                side=OrderSideEnum.BUY,
                quantity=5,
                limit_price=2500.0,
            )
            order = await self.service.create_durable_intent(session, intent)
            self.assertEqual(order.status, OrderStatusEnum.VALIDATED.value)
            self.assertEqual(order.client_order_id, intent.client_order_id)
            self.assertEqual(order.intent_id, intent.intent_id)

    # =========================================================================
    # 3. TIMEOUT-SAFE SUBMISSION
    # =========================================================================

    async def test_06_timeout_marks_submission_unknown_not_rejected(self):
        """Network timeout during submission marks order as SUBMISSION_UNKNOWN, never REJECTED."""
        async with self.Session() as session:
            intent = BrokerOrderIntent(
                intent_id=f"INT-{uuid.uuid4().hex[:12]}",
                client_order_id=uuid.uuid4().hex,
                strategy_instance_id=self.instance.id,
                instrument_id=self.inst.id,
                symbol="RELIANCE",
                side=OrderSideEnum.BUY,
                quantity=5,
            )
            order = await self.service.create_durable_intent(session, intent)

            # Mock network timeout in place_market_order
            with patch(
                "backend.app.execution.broker_execution_service.place_market_order",
                side_effect=UpstoxOrderError("Could not connect to the Upstox order API. Read timed out."),
            ):
                updated_order = await self.service.submit_order_timeout_safe(
                    session, order, symbol="RELIANCE", price=2500.0
                )
                self.assertEqual(updated_order.status, OrderStatusEnum.SUBMISSION_UNKNOWN.value)
                self.assertEqual(updated_order.reconciliation_status, "RECONCILIATION_REQUIRED")
                self.assertIn("timeout", updated_order.message.lower())

    async def test_07_successful_submission_marks_acknowledged(self):
        """Successful submission transitions order to ACKNOWLEDGED with broker order ID."""
        async with self.Session() as session:
            intent = BrokerOrderIntent(
                intent_id=f"INT-{uuid.uuid4().hex[:12]}",
                client_order_id=uuid.uuid4().hex,
                strategy_instance_id=self.instance.id,
                instrument_id=self.inst.id,
                symbol="RELIANCE",
                side=OrderSideEnum.BUY,
                quantity=5,
            )
            order = await self.service.create_durable_intent(session, intent)

            with patch(
                "backend.app.execution.broker_execution_service.place_market_order",
                return_value={"broker_order_id": "261119000123456", "status": "PENDING"},
            ):
                updated_order = await self.service.submit_order_timeout_safe(
                    session, order, symbol="RELIANCE", price=2500.0
                )
                self.assertEqual(updated_order.status, OrderStatusEnum.ACKNOWLEDGED.value)
                self.assertEqual(updated_order.broker_order_id, "261119000123456")

    # =========================================================================
    # 4. FILL RECONCILIATION & PARTIAL FILLS
    # =========================================================================

    async def test_08_fill_reconciliation_incremental_and_idempotent(self):
        """Incremental fills are accurately accumulated without double counting."""
        async with self.Session() as session:
            order = BrokerOrder(
                client_order_id=uuid.uuid4().hex,
                broker_order_id="BROKER-1001",
                strategy_instance_id=self.instance.id,
                instrument_id=self.inst.id,
                side="BUY",
                quantity=10,
                status=OrderStatusEnum.OPEN.value,
                fills_json=[],
            )
            session.add(order)
            await session.flush()

            # Mock first partial fill: 4 shares @ 2500
            class MockProvider1:
                async def get_status(self, broker_id):
                    return {
                        "status": "OPEN",
                        "filled_quantity": 4,
                        "average_price": 2500.0,
                        "fills": [{"fill_id": "F1", "quantity": 4, "price": 2500.0, "timestamp": "2026-11-19T10:00:00Z"}],
                    }

            order = await self.service.reconcile_order(session, order, MockProvider1())
            self.assertEqual(order.status, OrderStatusEnum.PARTIALLY_FILLED.value)
            self.assertEqual(order.filled_quantity, 4)
            self.assertEqual(len(order.fills_json), 1)

            # Re-reconcile with same fill payload (must be idempotent)
            order = await self.service.reconcile_order(session, order, MockProvider1())
            self.assertEqual(len(order.fills_json), 1)  # No duplicate fill added!

            # Mock complete fill: remaining 6 shares @ 2510 (total 10 @ average 2506)
            class MockProvider2:
                async def get_status(self, broker_id):
                    return {
                        "status": "COMPLETE",
                        "filled_quantity": 10,
                        "average_price": 2506.0,
                        "fills": [
                            {"fill_id": "F1", "quantity": 4, "price": 2500.0, "timestamp": "2026-11-19T10:00:00Z"},
                            {"fill_id": "F2", "quantity": 6, "price": 2510.0, "timestamp": "2026-11-19T10:01:00Z"},
                        ],
                    }

            order = await self.service.reconcile_order(session, order, MockProvider2())
            self.assertEqual(order.status, OrderStatusEnum.FILLED.value)
            self.assertEqual(order.filled_quantity, 10)
            self.assertEqual(order.avg_fill_price, 2506.0)
            self.assertEqual(len(order.fills_json), 2)

    # =========================================================================
    # 5. POSITION RECONCILIATION & ORPHAN DETECTION
    # =========================================================================

    def test_09_position_reconciliation_detects_mismatch_and_orphans(self):
        """Compares local strategy instance position against actual broker holdings."""
        # Case 1: Perfectly matched
        self.instance.current_position = "LONG"
        self.instance.position_qty = 10
        rep_matched = self.service.reconcile_portfolio_position(
            strategy_instance=self.instance,
            symbol="RELIANCE",
            broker_positions=[{"symbol": "RELIANCE", "quantity": 10}],
        )
        self.assertTrue(rep_matched.is_matched)
        self.assertEqual(rep_matched.status, "SYNCED")

        # Case 2: Discrepancy detected (Strategy expects 10, Broker reports 5)
        rep_mismatch = self.service.reconcile_portfolio_position(
            strategy_instance=self.instance,
            symbol="RELIANCE",
            broker_positions=[{"symbol": "RELIANCE", "quantity": 5}],
        )
        self.assertFalse(rep_mismatch.is_matched)
        self.assertEqual(rep_mismatch.status, "DISCREPANCY_DETECTED")

        # Case 3: Orphan broker position (Strategy is FLAT, Broker holds 10)
        self.instance.current_position = "FLAT"
        self.instance.position_qty = 0
        rep_orphan = self.service.reconcile_portfolio_position(
            strategy_instance=self.instance,
            symbol="RELIANCE",
            broker_positions=[{"symbol": "RELIANCE", "quantity": 10}],
        )
        self.assertFalse(rep_orphan.is_matched)
        self.assertEqual(rep_orphan.status, "ORPHAN_BROKER_POSITION")

    # =========================================================================
    # 6. ACCOUNTING & CHARGES RECONCILIATION
    # =========================================================================

    async def test_10_reconciled_trade_accounting(self):
        """Trade execution calculates statutory charges, gross P&L, and net P&L."""
        async with self.Session() as session:
            entry_ord = BrokerOrder(
                client_order_id="CID-1",
                broker_order_id="BID-1",
                strategy_instance_id=self.instance.id,
                instrument_id=self.inst.id,
                side="BUY",
                quantity=10,
                filled_quantity=10,
                avg_fill_price=2500.0,
                status=OrderStatusEnum.FILLED.value,
                submitted_at=datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc),
            )
            exit_ord = BrokerOrder(
                client_order_id="CID-2",
                broker_order_id="BID-2",
                strategy_instance_id=self.instance.id,
                instrument_id=self.inst.id,
                side="SELL",
                quantity=10,
                filled_quantity=10,
                avg_fill_price=2550.0,
                status=OrderStatusEnum.FILLED.value,
                submitted_at=datetime(2026, 11, 19, 11, 0, 0, tzinfo=timezone.utc),
            )
            session.add_all([entry_ord, exit_ord])
            await session.flush()

            # Buy @ 2500, Sell @ 2550, Qty = 10. Gross PnL = (2550-2500)*10 = 500.
            trade = await self.service.execute_reconciled_trade(
                session, self.instance, self.inst, entry_ord, exit_ord, "Take Profit Hit"
            )
            self.assertEqual(trade.gross_pnl, 500.0)
            self.assertGreater(trade.total_charges, 0.0)
            self.assertEqual(trade.net_pnl, round(500.0 - trade.total_charges, 2))
            self.assertIsNotNone(trade.charges_breakdown)
            self.assertGreater(trade.brokerage, 0.0)


if __name__ == "__main__":
    unittest.main()
