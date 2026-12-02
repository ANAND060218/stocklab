import unittest
from unittest.mock import patch

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from backend.app.api import strategies as strategies_api
from backend.app.core.db import get_db
from backend.app.main import app
from backend.app.models import (
    Base,
    Instrument,
    OrderSideEnum,
    OrderStatusEnum,
    PaperOrder,
    PaperPosition,
    PositionStatusEnum,
    StrategyConfig,
    StrategyInstance,
    StrategyStatusEnum,
)


class StrategyArchivingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///:memory:",
            poolclass=StaticPool,
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

        async def override_get_db():
            async with self.session_factory() as session:
                yield session

        self.previous_override = app.dependency_overrides.get(get_db)
        app.dependency_overrides[get_db] = override_get_db
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        if self.previous_override is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = self.previous_override
        await self.engine.dispose()

    async def _deploy(self, name, strategy_config):
        return await self.client.post(
            "/api/strategies/deploy",
            json={
                "source": "algoverse",
                "mode": "paper",
                "name": name,
                "capital": 100000,
                "strategy_config": strategy_config,
            },
        )

    async def test_duplicate_deployments_are_blocked_except_when_archived(self):
        base_config = {
            "instrument": "NIFTY 50",
            "timeframe": "5m",
            "capital": 100000,
            "entry_time": "09:55",
            "run_name": "First display name",
        }
        with patch.object(strategies_api.settings, "UPSTOX_ACCESS_TOKEN", "test-token"):
            first = await self._deploy("First strategy", base_config)
            self.assertEqual(first.status_code, 201, first.text)
            first_result = first.json()

            async with self.session_factory() as session:
                instrument = Instrument(symbol="NIFTY 50", name="NIFTY 50")
                session.add(instrument)
                await session.flush()
                session.add(
                    PaperOrder(
                        order_id="ARCHIVE-HISTORY-ORDER",
                        strategy_instance_id=first_result["instance_id"],
                        instrument_id=instrument.id,
                        side=OrderSideEnum.BUY,
                        quantity=1,
                        status=OrderStatusEnum.FILLED,
                    )
                )
                await session.commit()

            duplicate_config = {**base_config, "run_name": "Different display name"}
            duplicate = await self._deploy("Duplicate strategy", duplicate_config)
            self.assertEqual(duplicate.status_code, 409)
            self.assertIn("identical non-archived deployment", duplicate.json()["detail"])

            changed_config = {**base_config, "entry_time": "09:56"}
            changed = await self._deploy("Changed strategy", changed_config)
            self.assertEqual(changed.status_code, 201, changed.text)

            archived = await self.client.post(
                f"/api/strategies/{first_result['id']}/archive"
            )
            self.assertEqual(archived.status_code, 200, archived.text)

            async with self.session_factory() as session:
                order = await session.scalar(
                    select(PaperOrder).where(
                        PaperOrder.order_id == "ARCHIVE-HISTORY-ORDER"
                    )
                )
                self.assertIsNotNone(order)

            default_list = await self.client.get("/api/strategies")
            self.assertNotIn(
                first_result["id"],
                [item["id"] for item in default_list.json()],
            )
            archived_list = await self.client.get(
                "/api/strategies?include_archived=true"
            )
            archived_item = next(
                item for item in archived_list.json() if item["id"] == first_result["id"]
            )
            self.assertTrue(archived_item["archived"])

            recreated = await self._deploy("Recreated strategy", base_config)
            self.assertEqual(recreated.status_code, 201, recreated.text)

            restored = await self.client.post(
                f"/api/strategies/{first_result['id']}/restore"
            )
            self.assertEqual(restored.status_code, 200, restored.text)
            restored_list = await self.client.get("/api/strategies")
            restored_item = next(
                item for item in restored_list.json() if item["id"] == first_result["id"]
            )
            self.assertFalse(restored_item["archived"])
            self.assertEqual(restored_item["status"], "stopped")

    async def test_explicit_start_rearms_after_manual_exit_block(self):
        with patch.object(strategies_api.settings, "UPSTOX_ACCESS_TOKEN", "test-token"):
            deployed = await self._deploy(
                "Manual exit re-entry test",
                {
                    "instrument": "NIFTY 50",
                    "timeframe": "5m",
                    "capital": 100000,
                    "entry_time": "09:55",
                },
            )
        self.assertEqual(deployed.status_code, 201, deployed.text)
        strategy_id = deployed.json()["id"]

        async with self.session_factory() as session:
            strategy = await session.get(StrategyConfig, strategy_id)
            strategy_config = dict(strategy.config_json)
            strategy_config["runtime"] = {
                **strategy_config.get("runtime", {}),
                "manual_exit_blocked_date": "2026-11-19",
            }
            strategy.config_json = strategy_config
            strategy.status = StrategyStatusEnum.PAUSED
            await session.commit()

        with patch.object(strategies_api.strategy_runtime, "notify_strategy_change"):
            resumed = await self.client.post(f"/api/strategies/{strategy_id}/start")

        self.assertEqual(resumed.status_code, 200, resumed.text)
        async with self.session_factory() as session:
            strategy = await session.get(StrategyConfig, strategy_id)
            self.assertNotIn(
                "manual_exit_blocked_date",
                strategy.config_json["runtime"],
            )

    async def test_archive_rejects_strategy_with_open_position(self):
        async with self.session_factory() as session:
            instrument = Instrument(symbol="NIFTY 50", name="NIFTY 50")
            session.add(instrument)
            await session.flush()
            strategy = StrategyConfig(
                name="Strategy with open position",
                status=StrategyStatusEnum.RUNNING,
                config_json={
                    "source": "algoverse",
                    "mode": "paper",
                    "symbol": "NIFTY 50",
                    "timeframe": "5m",
                    "runtime": {"deployed": True},
                },
            )
            session.add(strategy)
            await session.flush()
            instance = StrategyInstance(
                strategy_id=strategy.id,
                instance_name=strategy.name,
                current_position="FLAT",
                status=StrategyStatusEnum.RUNNING,
            )
            session.add(instance)
            await session.flush()
            session.add(
                PaperPosition(
                    position_id="OPEN-ARCHIVE-POSITION",
                    strategy_instance_id=instance.id,
                    instrument_id=instrument.id,
                    side=OrderSideEnum.BUY,
                    quantity=1,
                    entry_price=100,
                    status=PositionStatusEnum.OPEN,
                )
            )
            await session.commit()
            strategy_id = strategy.id

        response = await self.client.post(f"/api/strategies/{strategy_id}/archive")
        self.assertEqual(response.status_code, 409)
        self.assertIn("Close the open position", response.json()["detail"])

    async def test_paper_configuration_update_persists_only_after_strategy_is_paused_and_flat(self):
        async with self.session_factory() as session:
            strategy = StrategyConfig(
                name="Editable paper strategy",
                status=StrategyStatusEnum.PAUSED,
                config_json={
                    "source": "algoverse",
                    "mode": "paper",
                    "symbol": "NIFTY 50",
                    "timeframe": "5m",
                    "capital": 100000,
                    "runtime": {"deployed": True},
                    "strategy_config": {
                        "schema_version": 2,
                        "instrument": "NIFTY 50",
                        "timeframe": "5m",
                        "capital": 100000,
                        "cases": [{
                            "name": "Entry",
                            "entry_when": [],
                            "exit_when": [],
                            "legs": [{
                                "segment": "Option",
                                "action": "Buy",
                                "strike_selection": "ATM",
                                "option_type": "CE",
                                "lots": 1,
                            }],
                        }],
                    },
                },
            )
            session.add(strategy)
            await session.flush()
            instance = StrategyInstance(
                strategy_id=strategy.id,
                instance_name=strategy.name,
                current_position="FLAT",
                allocated_capital=100000,
                status=StrategyStatusEnum.PAUSED,
            )
            session.add(instance)
            await session.commit()
            strategy_id = strategy.id

        with patch.object(strategies_api.strategy_runtime, "notify_strategy_change"):
            loaded = await self.client.get(f"/api/strategies/{strategy_id}/paper-config")
            self.assertEqual(loaded.status_code, 200, loaded.text)
            self.assertTrue(loaded.json()["editable"])
            configuration = loaded.json()["configuration"]
            configuration["capital"] = 150000
            updated = await self.client.put(
                f"/api/strategies/{strategy_id}/paper-config",
                json={"configuration": configuration},
            )

        self.assertEqual(updated.status_code, 200, updated.text)
        async with self.session_factory() as session:
            strategy = await session.get(StrategyConfig, strategy_id)
            instance = await session.scalar(
                select(StrategyInstance).where(
                    StrategyInstance.strategy_id == strategy_id
                )
            )
            self.assertEqual(strategy.config_json["mode"], "paper")
            self.assertTrue(strategy.config_json["runtime"]["deployed"])
            self.assertEqual(strategy.config_json["strategy_config"]["capital"], 150000)
            self.assertEqual(strategy.virtual_capital, 150000)
            self.assertEqual(instance.allocated_capital, 150000)

    async def test_paper_margin_endpoint_quotes_all_open_legs_from_upstox(self):
        async with self.session_factory() as session:
            instrument = Instrument(symbol="NIFTY 50", name="Nifty 50")
            session.add(instrument)
            await session.flush()
            strategy = StrategyConfig(
                name="Margin quote paper strategy",
                status=StrategyStatusEnum.PAUSED,
                config_json={
                    "source": "algoverse",
                    "mode": "paper",
                    "symbol": "NIFTY 50",
                    "timeframe": "5m",
                    "runtime": {"deployed": True},
                    "strategy_config": {"strategy_type": "intraday"},
                },
            )
            session.add(strategy)
            await session.flush()
            instance = StrategyInstance(
                strategy_id=strategy.id,
                instance_name=strategy.name,
                current_position="LONG",
                status=StrategyStatusEnum.PAUSED,
            )
            session.add(instance)
            await session.flush()
            for index, (option_type, side) in enumerate((
                ("CE", OrderSideEnum.BUY),
                ("PE", OrderSideEnum.SELL),
            ), start=1):
                order = PaperOrder(
                    order_id=f"MARGIN-ENTRY-{index}",
                    strategy_instance_id=instance.id,
                    instrument_id=instrument.id,
                    instrument_key=f"NSE_FO|CONTRACT{index}",
                    leg_id=str(index),
                    lot_size=65,
                    side=side,
                    quantity=65,
                    status=OrderStatusEnum.FILLED,
                )
                session.add(order)
                await session.flush()
                session.add(
                    PaperPosition(
                        position_id=f"MARGIN-POSITION-{index}",
                        strategy_instance_id=instance.id,
                        instrument_id=instrument.id,
                        instrument_key=order.instrument_key,
                        leg_id=str(index),
                        option_type=option_type,
                        side=side,
                        quantity=65,
                        entry_price=100,
                        entry_order_id=order.id,
                        status=PositionStatusEnum.OPEN,
                    )
                )
            await session.commit()
            strategy_id = strategy.id

        quoted = {}

        class FakeChargesClient:
            def __init__(self, access_token):
                self.access_token = access_token

            async def calculate_margin(self, instruments):
                quoted["instruments"] = instruments
                return {
                    "required_margin": 50000,
                    "final_margin": 45000,
                    "margins": [],
                    "provenance": {
                        "source": "upstox_api",
                        "retrieved_at": "2026-11-20T08:30:00+00:00",
                        "historical": False,
                    },
                    "historical_status": "current_provider_quote",
                }

            async def close(self):
                return None

        with (
            patch.object(strategies_api.settings, "UPSTOX_ACCESS_TOKEN", "test-token"),
            patch.object(strategies_api, "UpstoxChargesClient", FakeChargesClient),
        ):
            response = await self.client.get(
                f"/api/strategies/{strategy_id}/margin"
            )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "current_provider_quote")
        self.assertEqual(response.json()["final_margin"], 45000)
        self.assertEqual(len(quoted["instruments"]), 2)
        self.assertEqual(
            [item["transaction_type"] for item in quoted["instruments"]],
            ["BUY", "SELL"],
        )
