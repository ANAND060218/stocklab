import json
import asyncio
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from backend.app.core.db import get_db
from backend.app.api.strategies import (
    ManualPositionActionRequest,
    _open_parent_order_ids,
    _paper_trade_iso,
    _paper_order_leg_details,
    _paper_order_group_legs,
    _paper_order_group_pricing_source,
    apply_manual_position_action,
)
from backend.app.execution.strategy_runtime import strategy_runtime
from backend.app.main import app
from backend.app.models import (
    Base,
    ExitReasonEnum,
    Instrument,
    OrderSideEnum,
    OrderStatusEnum,
    OrderTypeEnum,
    PaperOrder,
    PaperOrderFill,
    PaperPosition,
    PaperTrade,
    PositionStatusEnum,
    StrategyConfig,
    StrategyInstance,
    StrategyStatusEnum,
)


class StrategyOrderDetailsTests(unittest.IsolatedAsyncioTestCase):
    def test_manual_engine_trade_times_keep_legacy_ist_clock_and_normalize_new_utc_rows(self):
        legacy = SimpleNamespace(
            trade_id="STRAT-12-legacy",
            meta=None,
            exit_indicators={"manual_exit": True},
        )
        normalized = SimpleNamespace(
            trade_id="STRAT-12-normalized",
            meta={"timestamps_normalized_utc": True},
            exit_indicators={"manual_exit": True},
        )

        self.assertEqual(
            _paper_trade_iso(legacy, datetime(2026, 11, 20, 11, 56)),
            "2026-11-20T11:56:00+05:30",
        )
        self.assertEqual(
            _paper_trade_iso(
                normalized,
                datetime(2026, 11, 20, 6, 26),
            ),
            "2026-11-20T11:56:00+05:30",
        )

    def test_open_child_positions_mark_the_basket_parent_open(self):
        orders = [
            SimpleNamespace(id=10, order_id="PAPER-GRP-10", parent_order_id=None),
            SimpleNamespace(id=11, order_id="PAPER-LEG-11", parent_order_id="PAPER-GRP-10"),
        ]

        self.assertEqual(_open_parent_order_ids(orders, {11}), {"PAPER-GRP-10"})

    def test_basket_order_details_use_current_option_marks_and_actual_quote_provenance(self):
        child = SimpleNamespace(
            id=11,
            leg_id="1",
            side=OrderSideEnum.BUY,
            trading_symbol="NIFTY 25650 CE",
            instrument_key="NSE_FO|TEST",
            strike=25650,
            option_type="CE",
            expiry="2026-11-23",
            quantity=65,
            remaining_quantity=0,
            market_price=66.55,
            avg_fill_price=66.90,
            pricing_provenance="ACTUAL_BID_ASK",
            bid_at_order=66.5,
            ask_at_order=66.9,
            slippage=0,
        )
        legs = _paper_order_group_legs(
            [child],
            [{
                "leg_id": 1,
                "qty": 65,
                "current_premium": 68.05,
                "current_premium_provenance": "Upstox Market Data Feed V3",
                "current_quote_timestamp": "2026-11-20T05:48:00+00:00",
            }],
            True,
        )

        self.assertEqual(_paper_order_group_pricing_source([child]), "Actual Upstox bid/ask quotes")
        self.assertEqual(legs[0]["segment"], "Option")
        self.assertEqual(legs[0]["open_quantity"], 65)
        self.assertEqual(legs[0]["current_price"], 68.05)
        self.assertEqual(legs[0]["unrealized_pnl"], 74.75)

    def test_paper_order_details_do_not_shift_quotes_onto_closed_legs(self):
        fill_time = datetime(2026, 11, 18, 4, 30, tzinfo=timezone.utc)
        fills = [
            SimpleNamespace(
                notes=json.dumps({
                    "leg_id": leg_id,
                    "action": action,
                    "market_price_provenance": "ACTUAL_UPSTOX_QUOTE",
                }),
                fill_quantity=65,
                fill_price=fill_price,
                fill_timestamp=fill_time,
            )
            for leg_id, action, fill_price in [
                (1, "BUY", 127.71),
                (2, "SELL", 170.96),
                (3, "SELL", 194.65),
                (4, "BUY", 147.87),
            ]
        ]
        open_legs = [
            {
                "leg_id": 2,
                "action": "SELL",
                "qty": 65,
                "current_premium": 131.0,
                "current_premium_provenance": "Upstox Market Data Feed V3",
            },
            {
                "leg_id": 4,
                "action": "BUY",
                "qty": 65,
                "current_premium": 180.35,
                "current_premium_provenance": "Upstox Market Data Feed V3",
            },
        ]

        details = _paper_order_leg_details(
            fills,
            open_legs,
            closed_leg_ids={"1", "3"},
        )

        self.assertEqual(details[0]["open_quantity"], 0.0)
        self.assertEqual(details[0]["position_status"], "closed")
        self.assertNotIn("current_price", details[0])
        self.assertNotIn("unrealized_pnl", details[0])
        self.assertEqual(details[1]["open_quantity"], 65.0)
        self.assertEqual(details[1]["current_price"], 131.0)
        self.assertEqual(details[1]["unrealized_pnl"], 2597.4)
        self.assertEqual(details[2]["open_quantity"], 0.0)
        self.assertEqual(details[2]["position_status"], "closed")
        self.assertNotIn("unrealized_pnl", details[2])
        self.assertEqual(details[3]["open_quantity"], 65.0)
        self.assertEqual(details[3]["current_price"], 180.35)
    async def test_manual_paper_controls_are_trade_scoped_and_do_not_change_definition(self):
        strategy_definition = {"name": "EMA strategy", "parameters": {"fast": 9}}
        config = {
            "source": "pine",
            "mode": "paper",
            "symbol": "RELIANCE",
            "timeframe": "5m",
            "backtest_execution": "underlying",
            "strategy_config": strategy_definition,
            "runtime": {
                "deployed": True,
                "paper_position_snapshot": {
                    "side": "LONG",
                    "entry_time": "2026-11-17T10:00:00+05:30",
                    "entry_price": 100.0,
                    "quantity": 10,
                },
            },
        }
        strategy = SimpleNamespace(
            id=5,
            status=StrategyStatusEnum.RUNNING,
            config_json=config,
        )
        instance = SimpleNamespace(
            current_position="LONG",
            position_qty=10,
            status=StrategyStatusEnum.RUNNING,
        )
        db = SimpleNamespace(
            get=AsyncMock(return_value=strategy),
            commit=AsyncMock(),
        )
        request = ManualPositionActionRequest(
            action="set_protection",
            scope="position",
            target_pnl=500,
            stop_loss_pnl=200,
        )

        with patch(
            "backend.app.api.strategies._load_instance",
            new_callable=AsyncMock,
            return_value=instance,
        ), patch("backend.app.api.strategies.strategy_runtime.notify_strategy_change"):
            result = await apply_manual_position_action(5, request, db)

        self.assertEqual(result["status"], "updated")
        saved_config = strategy.config_json
        self.assertEqual(saved_config["runtime"]["manual_trade_controls"]["target_pnl"], 500)
        self.assertEqual(saved_config["runtime"]["manual_trade_controls"]["stop_loss_pnl"], 200)
        self.assertEqual(saved_config["strategy_config"], strategy_definition)
        self.assertEqual(
            saved_config["runtime"]["paper_position_snapshot"]["entry_price"],
            100.0,
        )

    async def test_manual_option_exit_waits_for_runtime_cycle_and_persists(self):
        engine = create_async_engine(
            "sqlite+aiosqlite:///:memory:",
            poolclass=StaticPool,
        )
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)

        async def override_get_db():
            async with session_factory() as session:
                yield session

        previous_override = app.dependency_overrides.get(get_db)
        app.dependency_overrides[get_db] = override_get_db
        strategy_id = None
        lock = None
        try:
            leg = {
                "leg_id": 2,
                "segment": "Option",
                "action": "Sell",
                "qty": 65,
                "lot_size": 65,
                "entry_market_price_provenance": "ACTUAL_UPSTOX_QUOTE",
                "instrument_key": "NSE_FO|TEST",
            }
            async with session_factory() as session:
                strategy = StrategyConfig(
                    name="Manual lock test",
                    status=StrategyStatusEnum.RUNNING,
                    config_json={
                        "source": "algoverse",
                        "mode": "paper",
                        "symbol": "NIFTY 50",
                        "timeframe": "5m",
                        "runtime": {
                            "deployed": True,
                            "paper_position_snapshot": {
                                "entry_time": "2026-11-18T09:30:00+05:30",
                                "legs": [leg],
                                "engine_state": {
                                    "legs": [leg],
                                    "manual_controls": {},
                                    "partial_exits": [],
                                },
                            },
                        },
                    },
                )
                session.add(strategy)
                await session.flush()
                instance = StrategyInstance(
                    strategy_id=strategy.id,
                    instance_name=strategy.name,
                    current_position="LONG",
                    position_qty=65,
                    status=StrategyStatusEnum.RUNNING,
                )
                session.add(instance)
                await session.commit()
                strategy_id = strategy.id

            lock = strategy_runtime.strategy_lock(strategy_id)
            await lock.acquire()
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client:
                request = asyncio.create_task(client.post(
                    f"/api/strategies/{strategy_id}/position/manual",
                    json={"action": "exit", "scope": "leg", "leg_id": 2},
                ))
                await asyncio.sleep(0)
                self.assertFalse(request.done())
                lock.release()
                response = await request

            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["status"], "queued")
            async with session_factory() as session:
                saved = await session.get(StrategyConfig, strategy_id)
                saved_leg = (
                    saved.config_json["runtime"]["paper_position_snapshot"]
                    ["engine_state"]["legs"][0]
                )
                self.assertIn("manual_control", saved_leg, repr(saved.config_json))
                self.assertEqual(saved_leg["manual_control"]["exit_quantity"], 65)
                self.assertEqual(
                    saved_leg["manual_control"]["action_id"],
                    response.json()["action_id"],
                )
        finally:
            if lock is not None and lock.locked():
                lock.release()
            if previous_override is None:
                app.dependency_overrides.pop(get_db, None)
            else:
                app.dependency_overrides[get_db] = previous_override
            await engine.dispose()

    async def test_strategy_order_detail_returns_legs_and_live_per_leg_pnl(self):
        engine = create_async_engine(
            "sqlite+aiosqlite:///:memory:",
            poolclass=StaticPool,
        )
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)

        async def override_get_db():
            async with session_factory() as session:
                yield session

        previous_override = app.dependency_overrides.get(get_db)
        app.dependency_overrides[get_db] = override_get_db
        try:
            async with session_factory() as session:
                instrument = Instrument(symbol="NIFTY 50", name="NIFTY 50")
                session.add(instrument)
                await session.flush()
                strategy = StrategyConfig(
                    name="Iron Condor order detail test",
                    status=StrategyStatusEnum.RUNNING,
                    config_json={
                        "source": "algoverse",
                        "mode": "paper",
                        "symbol": "NIFTY 50",
                        "timeframe": "5m",
                        "runtime": {
                            "deployed": True,
                            "paper_position_snapshot": {
                                "legs": [
                                    {
                                        "leg_id": 1,
                                        "segment": "Option",
                                        "action": "Buy",
                                        "option_type": "CE",
                                        "strike": 25400,
                                        "qty": 65,
                                        "entry_market_price": 100.0,
                                        "entry_market_price_provenance": "THEORETICAL",
                                        "entry_fill_price": 100.05,
                                        "entry_fill_price_provenance": "CONFIGURED_MODEL",
                                        "current_premium": 110.0,
                                        "current_premium_provenance": "Upstox Market Data Feed V3",
                                    },
                                    {
                                        "leg_id": 2,
                                        "segment": "Option",
                                        "action": "Sell",
                                        "option_type": "PE",
                                        "strike": 25200,
                                        "qty": 65,
                                        "entry_market_price": 80.0,
                                        "entry_market_price_provenance": "THEORETICAL",
                                        "entry_fill_price": 79.96,
                                        "entry_fill_price_provenance": "CONFIGURED_MODEL",
                                        "current_premium": 70.0,
                                        "current_premium_provenance": "Upstox Market Data Feed V3",
                                    },
                                ],
                            },
                        },
                    },
                )
                session.add(strategy)
                await session.flush()
                instance = StrategyInstance(
                    strategy_id=strategy.id,
                    instance_name=strategy.name,
                    current_position="LONG",
                    status=StrategyStatusEnum.RUNNING,
                )
                session.add(instance)
                await session.flush()
                filled_at = datetime(2026, 11, 17, 4, 30, tzinfo=timezone.utc)
                order = PaperOrder(
                    order_id="PAPER-order-details",
                    strategy_instance_id=instance.id,
                    instrument_id=instrument.id,
                    side=OrderSideEnum.BUY,
                    order_type=OrderTypeEnum.MARKET,
                    quantity=130,
                    price=0.0,
                    filled_quantity=130,
                    avg_fill_price=0.0,
                    status=OrderStatusEnum.FILLED,
                    created_at=filled_at,
                    filled_at=filled_at,
                    notes="Iron condor paper entry",
                )
                session.add(order)
                await session.flush()
                session.add_all([
                    PaperOrderFill(
                        order_id=order.id,
                        fill_quantity=65,
                        fill_price=100.05,
                        fill_timestamp=filled_at,
                        notes=json.dumps({
                            "leg_index": 0,
                            "leg_id": 1,
                            "segment": "Option",
                            "action": "BUY",
                            "option_type": "CE",
                            "strike": 25400,
                            "market_price": 100.0,
                            "market_price_provenance": "ACTUAL_UPSTOX_QUOTE",
                            "fill_price_provenance": "CONFIGURED_MODEL",
                        }),
                    ),
                    PaperOrderFill(
                        order_id=order.id,
                        fill_quantity=65,
                        fill_price=79.96,
                        fill_timestamp=filled_at,
                        notes=json.dumps({
                            "leg_index": 1,
                            "leg_id": 2,
                            "segment": "Option",
                            "action": "SELL",
                            "option_type": "PE",
                            "strike": 25200,
                            "market_price": 80.0,
                            "market_price_provenance": "THEORETICAL",
                            "fill_price_provenance": "CONFIGURED_MODEL",
                        }),
                    ),
                ])
                position = PaperPosition(
                    position_id="PAPER-position-details",
                    strategy_instance_id=instance.id,
                    instrument_id=instrument.id,
                    side=OrderSideEnum.BUY,
                    quantity=130,
                    entry_price=0.0,
                    current_price=25000,
                    status=PositionStatusEnum.OPEN,
                    opened_at=filled_at,
                    entry_order_id=order.id,
                )
                session.add(position)
                session.add(
                    PaperTrade(
                        trade_id="STRAT-quote-backed-exit",
                        strategy_instance_id=instance.id,
                        instrument_id=instrument.id,
                        entry_time=filled_at,
                        entry_price=25000,
                        exit_time=datetime(2026, 11, 17, 4, 35, tzinfo=timezone.utc),
                        exit_price=25010,
                        exit_reason=ExitReasonEnum.TAKE_PROFIT,
                        side=OrderSideEnum.BUY,
                        quantity=130,
                        leg_id=1,
                        gross_pnl=1500,
                        total_charges=57.44,
                        net_pnl=1442.56,
                        entry_indicators=[{
                            "leg_id": 1,
                            "action": "BUY",
                            "qty": 65,
                            "pnl": 1442.56,
                            "exit_fill": {
                                "market_price": 80.0,
                                "market_price_provenance": "ACTUAL_UPSTOX_QUOTE",
                                "market_quote_timestamp": "2026-11-17T04:35:00+00:00",
                                "fill_price": 79.96,
                                "fill_price_provenance": "CONFIGURED_MODEL",
                            },
                        }],
                        exit_indicators={
                            "price_provenance": "ACTUAL_UPSTOX_QUOTE",
                            "premium_exit_price": 80.0,
                            "slippage_cost": 2.6,
                        },
                    )
                )
                await session.commit()
                strategy_id = strategy.id

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client:
                list_response = await client.get("/api/strategies")
                response = await client.get(f"/api/strategies/{strategy_id}")

            self.assertEqual(list_response.status_code, 200)
            listed_strategy = next(
                item for item in list_response.json() if item["id"] == strategy_id
            )
            self.assertIn("fresh Upstox option quotes", listed_strategy["description"])
            self.assertEqual(response.status_code, 200)
            self.assertIn("fresh Upstox option quotes", response.json()["description"])
            completed_trade = response.json()["trades"][0]
            self.assertEqual(
                completed_trade["price_provenance"],
                "ACTUAL_UPSTOX_QUOTE",
            )
            self.assertEqual(
                completed_trade["legs"][0]["exit_fill"]["market_price"],
                80.0,
            )
            self.assertEqual(
                completed_trade["legs"][0]["exit_time"],
                "2026-11-17T10:05:00+05:30",
            )
            self.assertEqual(
                completed_trade["legs"][0]["exit_reason"],
                ExitReasonEnum.TAKE_PROFIT.value,
            )
            self.assertEqual(
                completed_trade["legs"][0]["exit_fill"]["market_quote_timestamp"],
                "2026-11-17T10:05:00+05:30",
            )
            self.assertEqual(completed_trade["total_charges"], 57.44)
            order_result = response.json()["orders"][0]
            self.assertTrue(order_result["is_open_position"])
            self.assertEqual(len(order_result["legs"]), 2)
            self.assertEqual(order_result["legs"][0]["strike"], 25400)
            self.assertEqual(order_result["legs"][0]["fill_price"], 100.05)
            self.assertEqual(order_result["legs"][0]["current_price"], 110.0)
            self.assertEqual(order_result["legs"][0]["unrealized_pnl"], 646.75)
            self.assertIsNone(order_result["legs"][1]["unrealized_pnl"])
            self.assertEqual(
                order_result["legs"][1]["pnl_unavailable_reason"],
                "Entry premium was not recorded from an actual Upstox quote.",
            )
            self.assertEqual(
                order_result["legs"][0]["current_price_provenance"],
                "Upstox Market Data Feed V3",
            )
        finally:
            if previous_override is None:
                app.dependency_overrides.pop(get_db, None)
            else:
                app.dependency_overrides[get_db] = previous_override
            await engine.dispose()
