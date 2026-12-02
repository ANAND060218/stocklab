import asyncio
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from zoneinfo import ZoneInfo

from backend.app.execution.strategy_runtime import (
    StrategyRuntimeService,
    _reset_daily_pnl,
)
from backend.app.market_data.upstox_feed import SYMBOLS_BY_KEY
from backend.app.models import (
    Instrument,
    SignalTypeEnum,
    StrategyConfig,
    StrategyInstance,
    StrategyStatusEnum,
)


class StrategyRuntimeSafetyTests(unittest.IsolatedAsyncioTestCase):
    async def test_strategy_processing_waits_for_manual_action_lock(self):
        service = StrategyRuntimeService()
        lock = service.strategy_lock(42)
        await lock.acquire()
        try:
            with patch.object(
                service,
                "_process_strategy_locked",
                new_callable=AsyncMock,
            ) as process:
                task = asyncio.create_task(service._process_strategy(42))
                await asyncio.sleep(0)
                process.assert_not_awaited()
                lock.release()
                await task
                process.assert_awaited_once_with(42, None)
        finally:
            if lock.locked():
                lock.release()

    def test_paper_manual_exit_uses_fresh_quote_and_preserves_partial_position(self):
        service = StrategyRuntimeService()
        entry_time = "2025-01-01T10:00:00+05:30"
        runtime = {
            "paper_position_snapshot": {
                "side": "LONG",
                "entry_price": 100.0,
                "current_price": 100.0,
                "quantity": 10,
                "entry_time": entry_time,
            },
            "manual_trade_controls": {
                "entry_time": entry_time,
                "remaining_quantity": 10,
                "pending_exit": {
                    "quantity": 4,
                    "action_id": "manual-123",
                    "reason": "Manual Exit",
                },
            },
        }
        result = service._apply_manual_paper_controls(
            {"open_position": {
                "side": "LONG",
                "entry_price": 100.0,
                "current_price": 100.0,
                "quantity": 10,
                "entry_time": entry_time,
            }, "trades": []},
            {"source": "pine", "parameters": {"commission_pct": 0, "slippage_pct": 0}},
            runtime,
            105.0,
            "2025-01-01T10:01:00+05:30",
            True,
        )

        self.assertEqual(result["open_position"]["quantity"], 6)
        self.assertEqual(result["trades"][0]["quantity"], 4)
        self.assertEqual(result["trades"][0]["exit_price"], 105.0)
        self.assertEqual(result["trades"][0]["manual_action_id"], "manual-123")
        self.assertEqual(runtime["manual_trade_controls"]["remaining_quantity"], 6)
        self.assertNotIn("pending_exit", runtime["manual_trade_controls"])

    def test_paper_manual_exit_waits_when_quote_is_not_fresh(self):
        service = StrategyRuntimeService()
        entry_time = "2025-01-01T10:00:00+05:30"
        runtime = {
            "paper_position_snapshot": {
                "side": "LONG",
                "entry_price": 100.0,
                "quantity": 2,
                "entry_time": entry_time,
            },
            "manual_trade_controls": {
                "entry_time": entry_time,
                "remaining_quantity": 2,
                "pending_exit": {"quantity": 2, "action_id": "manual-456"},
            },
        }

        result = service._apply_manual_paper_controls(
            {"open_position": None, "trades": []},
            {"source": "pine", "parameters": {}},
            runtime,
            105.0,
            "2025-01-01T10:01:00+05:30",
            False,
        )

        self.assertEqual(result["open_position"]["quantity"], 2)
        self.assertEqual(result["trades"], [])
        self.assertIn("pending_exit", runtime["manual_trade_controls"])

    def test_strategy_close_scales_to_quantity_left_after_manual_partial_exit(self):
        service = StrategyRuntimeService()
        entry_time = "2025-01-01T10:00:00+05:30"
        runtime = {
            "paper_position_snapshot": {
                "side": "LONG",
                "entry_price": 100.0,
                "quantity": 6,
                "entry_time": entry_time,
            },
            "manual_trade_controls": {
                "entry_time": entry_time,
                "remaining_quantity": 6,
                "original_quantity": 10,
                "realized_partial_pnl": 20.0,
            },
        }
        result = service._apply_manual_paper_controls(
            {"open_position": None, "trades": [{
                "entry_time": datetime.fromisoformat(entry_time),
                "exit_time": datetime.fromisoformat("2025-01-01T10:05:00+05:30"),
                "quantity": 10,
                "pnl": 100.0,
                "profit": 100.0,
                "gross_profit": 120.0,
                "transaction_costs": 20.0,
            }]},
            {"source": "pine", "parameters": {}},
            runtime,
            105.0,
            "2025-01-01T10:05:00+05:30",
            True,
        )

        self.assertEqual(result["trades"][0]["quantity"], 6)
        self.assertEqual(result["trades"][0]["pnl"], 60.0)
        self.assertEqual(result["trades"][0]["gross_profit"], 72.0)
        self.assertEqual(runtime["manual_trade_controls"]["remaining_quantity"], 0)
        self.assertEqual(runtime["manual_trade_controls"]["closed_entry_time"], entry_time)

    async def test_live_manual_exit_submits_only_for_fresh_quote(self):
        service = StrategyRuntimeService()
        strategy = SimpleNamespace(status=StrategyStatusEnum.RUNNING)
        instance = SimpleNamespace(
            id=3,
            current_position="LONG",
            position_qty=10,
            avg_entry_price=100.0,
            unrealized_pnl=0.0,
            status=StrategyStatusEnum.RUNNING,
        )
        runtime = {
            "manual_trade_controls": {
                "pending_exit": {
                    "quantity": 3,
                    "action_id": "manual-789",
                    "reason": "Manual Exit",
                },
            },
            "trading_windows": [],
        }

        with patch("backend.app.execution.strategy_runtime.settings.ENABLE_LIVE_TRADING", True):
            with patch.object(service, "_submit_live_order", new_callable=AsyncMock) as submit:
                await service._sync_live(
                    SimpleNamespace(),
                    strategy,
                    instance,
                    Instrument(id=2),
                    {"side": "LONG"},
                    105.0,
                    [],
                    runtime,
                    True,
                )

        submit.assert_awaited_once()
        self.assertEqual(submit.await_args.args[5:10], ("SELL", 3, 105.0, "CLOSE", "LONG"))
        self.assertEqual(submit.await_args.kwargs["exit_reason"], "Manual Exit")
        self.assertEqual(submit.await_args.kwargs["manual_action_id"], "manual-789")

    async def test_stale_feed_disarms_live_strategy_before_new_entry(self):
        service = StrategyRuntimeService()
        db = SimpleNamespace()
        strategy = StrategyConfig(status=StrategyStatusEnum.RUNNING)
        instance = StrategyInstance(
            id=3,
            current_position="FLAT",
            position_qty=0,
            avg_entry_price=0,
            unrealized_pnl=0,
            realized_pnl=0,
            total_trades=0,
            winning_trades=0,
        )
        runtime = {"live_armed_at": "2026-11-12T09:15:00+05:30"}

        with patch("backend.app.execution.strategy_runtime.settings.ENABLE_LIVE_TRADING", True):
            with patch.object(service, "_submit_live_order", new_callable=AsyncMock) as submit:
                await service._sync_live(
                    db,
                    strategy,
                    instance,
                    Instrument(id=2),
                    {"side": "LONG"},
                    100.0,
                    [],
                    runtime,
                    False,
                )

        submit.assert_not_awaited()
        self.assertEqual(strategy.status, StrategyStatusEnum.PAUSED)
        self.assertIsNone(runtime["live_armed_at"])
        self.assertIn("stale", runtime["last_error"])

    async def test_global_kill_switch_blocks_live_entries(self):
        service = StrategyRuntimeService()
        strategy = StrategyConfig(status=StrategyStatusEnum.RUNNING)
        instance = StrategyInstance(
            id=3,
            current_position="FLAT",
            position_qty=0,
            avg_entry_price=0,
            unrealized_pnl=0,
            realized_pnl=0,
            total_trades=0,
            winning_trades=0,
        )
        runtime = {"live_armed_at": "2026-11-12T09:15:00+05:30"}

        with patch("backend.app.execution.strategy_runtime.settings.ENABLE_LIVE_TRADING", False):
            with patch.object(service, "_submit_live_order", new_callable=AsyncMock) as submit:
                await service._sync_live(
                    SimpleNamespace(),
                    strategy,
                    instance,
                    Instrument(id=2),
                    {"side": "LONG"},
                    100.0,
                    [],
                    runtime,
                    True,
                )

        submit.assert_not_awaited()
        self.assertEqual(strategy.status, StrategyStatusEnum.PAUSED)
        self.assertIn("kill switch", runtime["last_error"])

    async def test_signal_snapshot_keeps_provenance_without_faking_execution(self):
        db = SimpleNamespace(add=Mock(), flush=AsyncMock())
        instance = SimpleNamespace(id=3)
        instrument = SimpleNamespace(id=2)
        provenance = {
            "source_candle_time": "2026-11-12T09:15:00+05:30",
            "strategy_version": "abc123",
            "evaluation_mode": "completed_candle",
            "indicator_values": {"ema_fast": 100.5},
        }

        await StrategyRuntimeService()._add_signal(
            db,
            instance,
            instrument,
            SignalTypeEnum.LONG_ENTRY,
            101.0,
            "Awaiting execution.",
            False,
            provenance,
        )

        signal = db.add.call_args.args[0]
        self.assertEqual(signal.indicators_snapshot["source_candle_time"], provenance["source_candle_time"])
        self.assertEqual(signal.indicators_snapshot["strategy_version"], "abc123")
        self.assertIn("generated_at", signal.indicators_snapshot)
        self.assertFalse(signal.was_executed)
        self.assertIsNone(signal.execution_price)

    def test_feed_aliases_cover_index_symbol_variants(self):
        aliases = SYMBOLS_BY_KEY["NSE_INDEX|Nifty 50"]
        self.assertTrue({"NIFTY", "NIFTY 50", "^NSEI"}.issubset(aliases))

    def test_daily_pnl_rolls_over_at_ist_midnight(self):
        runtime = {"daily_pnl_date": "2025-01-01", "daily_pnl": -500}
        _reset_daily_pnl(runtime, datetime(2025, 1, 2, 0, 1, tzinfo=ZoneInfo("Asia/Kolkata")))
        self.assertEqual(runtime["daily_pnl_date"], "2025-01-02")
        self.assertEqual(runtime["daily_pnl"], 0.0)

    async def test_cancelled_order_partial_exit_updates_position_and_pnl(self):
        order = SimpleNamespace(
            id=8,
            broker_order_id="broker-8",
            status="PENDING",
            filled_quantity=0,
            avg_fill_price=None,
            message=None,
            updated_at=None,
        )
        db = SimpleNamespace(
            get=AsyncMock(side_effect=[order, None]),
            add=Mock(),
        )
        strategy = SimpleNamespace(status=StrategyStatusEnum.RUNNING)
        instance = SimpleNamespace(
            id=3,
            current_position="LONG",
            position_qty=10,
            avg_entry_price=100.0,
            current_sl=95.0,
            current_tp=110.0,
            unrealized_pnl=0.0,
            realized_pnl=0.0,
            total_trades=0,
            winning_trades=0,
        )
        runtime = {
            "pending_order": {
                "broker_order_db_id": 8,
                "broker_order_id": "broker-8",
                "action": "CLOSE",
                "signal_id": 20,
            },
            "position_entry_order_db_id": 4,
            "position_entry_time": "2025-01-01T10:00:00+00:00",
            "last_quote": {"price": 102.0},
            "daily_pnl": 0.0,
        }

        with patch(
            "backend.app.execution.strategy_runtime.get_order_status",
            new_callable=AsyncMock,
            return_value={
                "status": "CANCELLED",
                "filled_quantity": 3,
                "average_price": 105.0,
            },
        ):
            await StrategyRuntimeService()._reconcile_live_order(
                db,
                strategy,
                instance,
                SimpleNamespace(id=2),
                runtime,
                runtime["pending_order"],
            )

        self.assertEqual(instance.current_position, "LONG")
        self.assertEqual(instance.position_qty, 7)
        # ₹15 gross less the centralized ₹0.83 two-fill charge result is ₹14.17.
        self.assertAlmostEqual(instance.realized_pnl, 14.17, places=2)
        self.assertAlmostEqual(runtime["daily_pnl"], 14.17, places=2)
        self.assertNotIn("pending_order", runtime)
        self.assertEqual(strategy.status, StrategyStatusEnum.PAUSED)
        trade = db.add.call_args.args[0]
        self.assertEqual(trade.quantity, 3)
        self.assertEqual(trade.gross_pnl, 15.0)
        self.assertAlmostEqual(trade.total_charges, 0.83, places=2)
        self.assertEqual(trade.net_pnl, 14.17)


if __name__ == "__main__":
    unittest.main()
