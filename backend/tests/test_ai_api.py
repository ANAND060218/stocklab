import json
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import backend.app.api.ai as ai_api
from backend.app.core.db import get_db
from backend.app.core.config import settings
from backend.app.main import app
from backend.app.market_data.candle_archives import save_candle_archive
from backend.app.market_data.metadata_snapshots import save_market_data_snapshot
from backend.app.market_data.upstox_derivatives import UpstoxDerivativesData
from backend.app.models import (
    AIApproval,
    AIResearchJob,
    AISettings,
    Base,
    OptimizationJob,
    StrategyConfig,
    StrategyVersion,
)


class AIApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_oversized_tool_result_is_valid_json_with_metrics_preserved(self):
        result = {
            "total_return": 12.5,
            "total_trades": 17,
            "trades": [{"id": index, "details": "x" * 100} for index in range(300)],
        }

        bounded_result, serialized = ai_api._bounded_tool_output(result, limit=1200)

        self.assertLessEqual(len(serialized), 1200)
        self.assertEqual(json.loads(serialized), bounded_result)
        self.assertTrue(bounded_result["truncated"])
        self.assertEqual(bounded_result["summary"]["total_return"], 12.5)
        self.assertEqual(bounded_result["summary"]["total_trades"], 17)
        self.assertEqual(bounded_result["summary"]["trades"]["item_count"], 300)

    async def asyncSetUp(self):
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///:memory:",
            poolclass=StaticPool,
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        session_factory = async_sessionmaker(self.engine, expire_on_commit=False)
        self.session_factory = session_factory

        async def override_get_db():
            async with session_factory() as session:
                try:
                    yield session
                    await session.commit()
                except Exception:
                    await session.rollback()
                    raise

        self.previous_overrides = app.dependency_overrides.copy()
        self.previous_session_local = ai_api.AsyncSessionLocal
        ai_api.AsyncSessionLocal = session_factory
        app.dependency_overrides[get_db] = override_get_db
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.clear()
        app.dependency_overrides.update(self.previous_overrides)
        ai_api.AsyncSessionLocal = self.previous_session_local
        await self.engine.dispose()

    async def test_settings_conversations_and_capability_routes(self):
        settings_response = await self.client.get("/api/ai/settings")
        self.assertEqual(settings_response.status_code, 200)
        self.assertNotIn("api_key", settings_response.json())

        update = await self.client.put("/api/ai/settings", json={
            "provider_base_url": "http://localhost:11434/v1",
            "model": "qwen-test",
            "temperature": 0.2,
            "max_tokens": 1024,
            "timeout_seconds": 30,
            "streaming_enabled": True,
            "tool_calling_enabled": True,
            "permissions": {"read": True, "draft": False, "backtest": True, "optimization": False},
        })
        self.assertEqual(update.status_code, 200, update.text)
        self.assertEqual(update.json()["model"], "qwen-test")
        self.assertFalse(update.json()["permissions"]["draft"])
        self.assertFalse(update.json()["api_key_configured"])

        context_response = await self.client.get("/api/ai/context")
        self.assertEqual(context_response.status_code, 200)
        context = context_response.json()
        self.assertFalse(context["application"]["live_order_tools"])
        self.assertIn("strategy", context)
        self.assertIn("indicators", context)
        self.assertIn("tools", context)
        for endpoint in ("capabilities", "strategy-schema", "indicators", "conditions", "tools"):
            response = await self.client.get(f"/api/ai/{endpoint}")
            self.assertEqual(response.status_code, 200, response.text)
        registered_tools = (await self.client.get("/api/ai/tools")).json()["tools"]
        tool_names = {item["function"]["name"] for item in registered_tools}
        self.assertIn("get_application_context", tool_names)
        self.assertIn("run_strategy_backtest", tool_names)
        self.assertNotIn("place_live_order", tool_names)
        self.assertNotIn("deploy_live_strategy", tool_names)

        created = await self.client.post("/api/ai/conversations", json={"title": "Test"})
        self.assertEqual(created.status_code, 201, created.text)
        conversation_id = created.json()["id"]
        loaded = await self.client.get(f"/api/ai/conversations/{conversation_id}")
        self.assertEqual(loaded.status_code, 200)
        self.assertEqual(loaded.json()["messages"], [])

        chat = await self.client.post(
            f"/api/ai/conversations/{conversation_id}/chat",
            json={"content": "Hello", "context": {}},
        )
        self.assertEqual(chat.status_code, 200)
        self.assertIn("event: error", chat.text)
        self.assertIn("capability probe", chat.text)

        deleted = await self.client.delete(f"/api/ai/conversations/{conversation_id}")
        self.assertEqual(deleted.status_code, 204)
        missing = await self.client.get(f"/api/ai/conversations/{conversation_id}")
        self.assertEqual(missing.status_code, 404)

    async def test_oversized_conversation_context_is_rejected(self):
        response = await self.client.post(
            "/api/ai/conversations",
            json={"context": {"hint": "x" * 13000}},
        )
        self.assertEqual(response.status_code, 422)

    async def test_saved_strategy_tool_returns_compact_paginated_summaries(self):
        from backend.app.ai.tools import list_saved_strategies_tool

        async with self.session_factory() as session:
            session.add_all([
                StrategyConfig(
                    name=f"Saved strategy {index}",
                    description="description " * 100,
                    config_json={
                        "instrument": "NIFTY 50",
                        "timeframe": "5m",
                        "payload": "x" * 15000,
                        "runtime": {"deployed": index == 0},
                    },
                )
                for index in range(3)
            ])
            await session.commit()

            first_page = await list_saved_strategies_tool(
                {"limit": 2, "offset": 0},
                session,
                "conversation",
            )
            second_page = await list_saved_strategies_tool(
                {"limit": 2, "offset": first_page["next_offset"]},
                session,
                "conversation",
            )

        self.assertEqual(first_page["total"], 3)
        self.assertTrue(first_page["has_more"])
        self.assertFalse(second_page["has_more"])
        self.assertEqual(len(first_page["strategies"]), 2)
        self.assertEqual(len(second_page["strategies"]), 1)
        all_strategies = first_page["strategies"] + second_page["strategies"]
        self.assertTrue(any(item["deployed"] for item in all_strategies))
        self.assertTrue(all(not item["snapshot_eligible"] for item in all_strategies))
        self.assertNotIn("config", first_page["strategies"][0])
        self.assertLess(
            len(json.dumps(first_page, default=str).encode("utf-8")),
            12000,
        )

    async def test_optimizer_capability_tool_returns_small_filterable_pages(self):
        from backend.app.ai.tools import describe_optimization_capabilities_tool

        first_page = await describe_optimization_capabilities_tool(
            {"limit": 8},
            None,
            "conversation",
        )
        second_page = await describe_optimization_capabilities_tool(
            {"limit": 8, "offset": first_page["next_offset"]},
            None,
            "conversation",
        )
        matching = await describe_optimization_capabilities_tool(
            {"search": "strike", "limit": 12},
            None,
            "conversation",
        )

        self.assertEqual(first_page["catalog_dimensions"], 61)
        self.assertTrue(first_page["has_more"])
        self.assertEqual(len(first_page["dimensions"]), 8)
        self.assertFalse(
            {item["name"] for item in first_page["dimensions"]}
            & {item["name"] for item in second_page["dimensions"]}
        )
        self.assertTrue(matching["dimensions"])
        self.assertTrue(
            all(
                "strike" in json.dumps(item, default=str).casefold()
                for item in matching["dimensions"]
            )
        )
        self.assertLess(
            len(json.dumps(first_page, default=str).encode("utf-8")),
            12000,
        )

    async def test_optimizer_archive_discovery_hands_local_source_to_preflight(self):
        from backend.app.ai.tools import (
            discover_optimization_data_sources_tool,
            prepare_optimization_tool,
        )

        with tempfile.TemporaryDirectory() as data_directory:
            underlying_key = "NSE_INDEX|Nifty 50"
            contract_key = "NSE_FO|contract-1|2026-01-08"
            timestamps = pd.date_range(
                "2026-01-05 09:15",
                periods=2,
                freq="5min",
                tz="Asia/Kolkata",
                name="timestamp",
            )
            frame = pd.DataFrame(
                {
                    "open": [100.0, 101.0],
                    "high": [102.0, 103.0],
                    "low": [99.0, 100.0],
                    "close": [101.0, 102.0],
                    "volume": [10, 12],
                },
                index=timestamps,
            )
            underlying_hash = save_candle_archive(
                frame,
                instrument_key=underlying_key,
                timeframe="5m",
                from_date="2026-01-05",
                to_date="2026-01-06",
                provider="upstox",
                directory=f"{data_directory}\\candle_archives",
            )
            derivative_hash = save_candle_archive(
                frame,
                instrument_key=contract_key,
                timeframe="5m",
                from_date="2026-01-05",
                to_date="2026-01-06",
                provider="upstox",
                directory=f"{data_directory}\\candle_archives",
            )
            snapshot_hash = save_market_data_snapshot(
                {
                    "snapshot_schema_version": UpstoxDerivativesData.snapshot_schema_version,
                    "resolver_version": UpstoxDerivativesData.resolver_version,
                    "strategy_schema_version": 2,
                    "provider": "upstox",
                    "symbol": "NIFTY 50",
                    "underlying_key": underlying_key,
                    "expiries": ["2026-01-08"],
                    "contracts": {
                        "option|2026-01-08": [{
                            "instrument_key": contract_key,
                            "underlying_key": underlying_key,
                            "instrument_type": "CE",
                            "strike_price": 100,
                            "lot_size": 25,
                            "expiry": "2026-01-08",
                        }]
                    },
                    "instrument_master": [],
                },
                f"{data_directory}\\market_data_snapshots",
            )
            strategy = {
                "schema_version": 2,
                "instrument": "NIFTY 50",
                "timeframe": "5m",
                "from_date": "2026-01-05",
                "to_date": "2026-01-06",
                "cases": [{"legs": [{"segment": "Option"}]}],
            }
            async with self.session_factory() as session:
                session.add(StrategyVersion(
                    id="version-data-source",
                    strategy_id="strategy-data-source",
                    version_number=1,
                    parent_version="ROOT",
                    fingerprint="e" * 64,
                    name="Archive-backed strategy",
                    strategy_config=strategy,
                    original_request={},
                ))
                await session.commit()
                with patch.object(settings, "PARQUET_DATA_DIR", data_directory):
                    discovered = await discover_optimization_data_sources_tool(
                        {"strategy_version_id": "version-data-source"},
                        session,
                        "conversation",
                    )
                    source_id = discovered["sources"][0]["source_id"]
                    with patch(
                        "backend.app.api.optimization._preflight",
                        return_value=(
                            [{"variant_id": "base", "strategy_config": strategy}],
                            {},
                            {},
                            "f" * 64,
                            1.0,
                            2.0,
                        ),
                    ) as preflight, patch(
                        "backend.app.api.optimization._variant_coverage",
                        new=AsyncMock(return_value={
                            "variant_id": "base",
                            "runnable": True,
                            "trade_count": 1,
                        }),
                    ), patch(
                        "backend.app.api.optimization._archive_coverage_inventory",
                        new=AsyncMock(return_value={
                            "schema_version": 1,
                            "underlying_by_timeframe": {},
                            "derivative_contracts": [],
                            "archive_cache": None,
                        }),
                    ):
                        proposal = await prepare_optimization_tool(
                            {
                                "strategy_version_id": "version-data-source",
                                "data_source_id": source_id,
                                "dimensions": [],
                                "objectives": {
                                    "net_profit": "maximize",
                                    "max_drawdown": "minimize",
                                },
                                "split_config": {},
                            },
                            session,
                            "conversation",
                        )

            self.assertEqual(discovered["status"], "AVAILABLE")
            self.assertEqual(discovered["sources"][0]["derivative_archive_count"], 1)
            self.assertEqual(
                discovered["sources"][0]["underlying_archive_hash"],
                underlying_hash,
            )
            self.assertEqual(
                discovered["sources"][0]["market_data_snapshot_hash"],
                snapshot_hash,
            )
            request = preflight.call_args.args[0]
            self.assertEqual(request.candle_archives.underlying, underlying_hash)
            self.assertEqual(
                request.candle_archives.derivatives[0].archive_hash,
                derivative_hash,
            )
            self.assertEqual(request.market_data_snapshot_hash, snapshot_hash)
            self.assertEqual(proposal["status"], "AWAITING_EXPLICIT_USER_APPROVAL")

    async def test_optimizer_rejects_baseline_from_a_different_strategy_version(self):
        from backend.app.ai.tools import prepare_optimization_tool

        async with self.session_factory() as session:
            session.add(StrategyVersion(
                id="version-exact",
                strategy_id="strategy-exact",
                version_number=1,
                parent_version="ROOT",
                fingerprint="a" * 64,
                name="Exact version",
                strategy_config={
                    "instrument": "NIFTY 50",
                    "timeframe": "5m",
                },
                original_request={},
            ))
            session.add(AIResearchJob(
                id="unrelated-baseline",
                conversation_id="conversation",
                job_type="backtest",
                status="completed",
                request={
                    "purpose": "optimizer_baseline",
                    "strategy_version_id": "another-version",
                    "strategy_version_fingerprint": "b" * 64,
                },
                result={
                    "instrument": "NIFTY 50",
                    "timeframe": "5m",
                    "candle_archives": {
                        "underlying": "c" * 64,
                        "derivatives": [],
                    },
                },
            ))
            await session.commit()

            with self.assertRaisesRegex(ValueError, "not linked to this exact"):
                await prepare_optimization_tool(
                    {
                        "strategy_version_id": "version-exact",
                        "source_backtest_job_id": "unrelated-baseline",
                        "dimensions": [],
                        "objectives": {},
                        "split_config": {},
                    },
                    session,
                    "conversation",
                )

    async def test_model_discovery_uses_unsaved_provider_without_selected_model(self):
        mocked_list_models = AsyncMock(return_value=["provider-model-a", "provider-model-b"])
        provider_url = "https://provider.example/v1"
        with patch.object(ai_api, "list_models", new=mocked_list_models):
            response = await self.client.post("/api/ai/models", json={
                "provider_base_url": provider_url,
                "api_key": "test-provider-key",
                "timeout_seconds": 30,
            })

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["models"], ["provider-model-a", "provider-model-b"])
        config = mocked_list_models.await_args.args[0]
        self.assertEqual(config["base_url"], provider_url)
        self.assertEqual(config["api_key"], "test-provider-key")
        self.assertEqual(config["timeout_seconds"], 30)

        saved = await self.client.get("/api/ai/settings")
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["model"], "")
        self.assertFalse(saved.json()["api_key_configured"])

    async def test_api_key_save_reports_missing_encryption_configuration(self):
        with patch.object(
            ai_api,
            "encrypt_api_key",
            side_effect=RuntimeError(
                "Set AI_ENCRYPTION_KEY in the StockLab .env file before saving an API key."
            ),
        ):
            response = await self.client.put("/api/ai/settings", json={
                "provider_base_url": "https://provider.example/v1",
                "model": "provider-model",
                "api_key": "test-provider-key",
            })

        self.assertEqual(response.status_code, 400)
        self.assertIn("AI_ENCRYPTION_KEY", response.json()["detail"])

    async def test_tool_probe_result_is_saved_for_chat_gate(self):
        async with self.session_factory() as session:
            session.add(AISettings(
                id=1,
                provider_base_url="https://provider.example/v1",
                model="tool-model",
                tool_calling_enabled=True,
                tool_probe_passed=False,
                permissions={"read": True, "draft": True, "backtest": True, "optimization": True},
            ))
            await session.commit()

        with patch.object(
            ai_api,
            "probe_tool_call",
            new=AsyncMock(return_value={"supported": True, "message": "Tool call returned."}),
        ) as probe:
            response = await self.client.post("/api/ai/probe-tools")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["supported"])
        probe.assert_awaited_once()

        settings_response = await self.client.get("/api/ai/settings")
        self.assertTrue(settings_response.json()["tool_probe_passed"])

    async def test_optimization_job_requires_explicit_approval_and_is_idempotent(self):
        request_payload = {
            "space": {
                "spec_version": 1,
                "base_strategy": {
                    "schema_version": 2,
                    "name": "Approval test",
                    "instrument": "RELIANCE",
                    "timeframe": "5m",
                    "from_date": "2025-01-06",
                    "to_date": "2025-01-07",
                    "capital": 100000,
                    "slippage": 0,
                    "trading_window": {
                        "start_time": "09:15",
                        "end_time": "15:14",
                    },
                    "cases": [{
                        "case_id": 1,
                        "entry_when": [{
                            "lhs": "Current Candle Close",
                            "op": ">",
                            "rhs_value": 10000,
                        }],
                        "exit_when": [],
                        "legs": [{
                            "segment": "Equity",
                            "action": "Buy",
                            "lots": 1,
                        }],
                    }],
                },
                "dimensions": [],
            },
            "candle_archives": {
                "underlying": "a" * 64,
                "derivatives": [],
            },
            "objectives": {
                "net_profit": "maximize",
                "max_drawdown": "minimize",
            },
            "split_config": {},
        }
        conversation_id = "conversation-approval"
        approval_id = "approval-optimization"
        async with self.session_factory() as session:
            session.add(AIApproval(
                id=approval_id,
                conversation_id=conversation_id,
                action="submit_optimization_job",
                payload={"optimization_request": request_payload},
                status="pending",
            ))
            await session.commit()

        path = (
            f"/api/ai/conversations/{conversation_id}/optimization-approvals/"
            f"{approval_id}/approve"
        )
        refused = await self.client.post(path, json={"confirm": False})
        self.assertEqual(refused.status_code, 400)

        with patch(
            "backend.app.optimization.jobs.enqueue_optimization_job"
        ) as enqueue:
            approved = await self.client.post(path, json={"confirm": True})
            self.assertEqual(approved.status_code, 202, approved.text)
            job_id = approved.json()["job_id"]
            enqueue.assert_called_once_with(job_id)

        repeated = await self.client.post(path, json={"confirm": True})
        self.assertEqual(repeated.status_code, 202, repeated.text)
        self.assertTrue(repeated.json()["already_submitted"])
        self.assertEqual(repeated.json()["job_id"], job_id)

        async with self.session_factory() as session:
            approval = await session.get(AIApproval, approval_id)
            job = await session.get(OptimizationJob, job_id)
        self.assertEqual(approval.status, "approved")
        self.assertEqual(approval.payload["submitted_job_id"], job_id)
        self.assertEqual(job.status, "queued")

    async def test_pending_optimization_can_be_rejected(self):
        approval = AIApproval(
            id="approval-reject",
            conversation_id="conversation-reject",
            action="submit_optimization_job",
            payload={"optimization_request": {}},
            status="pending",
        )
        async with self.session_factory() as session:
            session.add(approval)
            await session.commit()

        response = await self.client.post(
            "/api/ai/conversations/conversation-reject/"
            "optimization-approvals/approval-reject/reject"
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "rejected")

    async def test_prepare_optimizer_tool_creates_proposal_without_submitting_job(self):
        from backend.app.ai.tools import prepare_optimization_tool

        strategy = {
            "schema_version": 2,
            "name": "Versioned base",
            "instrument": "RELIANCE",
            "timeframe": "5m",
            "from_date": "2025-01-06",
            "to_date": "2025-01-07",
            "capital": 100000,
            "slippage": 0,
            "trading_window": {"start_time": "09:15", "end_time": "15:14"},
            "cases": [{
                "case_id": 1,
                "entry_when": [{
                    "lhs": "Current Candle Close",
                    "op": ">",
                    "rhs_value": 10000,
                }],
                "exit_when": [],
                "legs": [{
                    "segment": "Equity",
                    "action": "Buy",
                    "lots": 1,
                }],
            }],
        }
        async with self.session_factory() as session:
            session.add(OptimizationJob(
                id="version-source-job",
                strategy_id="versioned-strategy",
                strategy_version="a" * 64,
                request={},
                search_method="grid",
                objectives={},
                split_config={},
                limits={},
                status="completed",
                total_trials=1,
                completed_trials=1,
            ))
            session.add(StrategyVersion(
                id="immutable-version",
                strategy_id="versioned-strategy",
                version_number=1,
                parent_version="0" * 64,
                fingerprint="b" * 64,
                name="Versioned base",
                strategy_config=strategy,
                original_request={},
                source_job_id="version-source-job",
                source_trial_id="source-trial",
            ))
            await session.commit()

            variant = {
                "variant_id": "variant-a",
                "strategy_config": strategy,
            }
            large_coverage_inventory = {
                "schema_version": 1,
                "underlying_by_timeframe": {
                    "5m": {
                        "archive_hash": "d" * 64,
                        "timeframe": "5m",
                        "candle_count": 4650,
                        "first_candle": "2026-08-14T09:15:00+05:30",
                        "last_candle": "2026-11-13T15:25:00+05:30",
                        "observed_session_count": 62,
                        "observed_sessions": [f"2026-08-{index:02d}" for index in range(1, 61)],
                        "timestamp_gaps": [{"start": "gap", "end": "gap"}] * 100,
                    },
                },
                "derivative_contracts": [
                    {
                        "archive_hash": "e" * 64,
                        "instrument_key": f"NSE_FO|{index}|18-08-2026",
                        "timeframe": "5m",
                        "from_date": "2026-08-14",
                        "to_date": "2026-11-14",
                        "status": "available",
                        "candle_count": 1000,
                        "first_candle": "2026-08-14T09:15:00+05:30",
                        "last_candle": "2026-11-13T15:25:00+05:30",
                        "observed_session_count": 62,
                        "observed_sessions": [f"2026-08-{index:02d}" for index in range(1, 61)],
                        "timestamp_gaps": [{"start": "gap", "end": "gap"}] * 20,
                    }
                    for index in range(215)
                ],
                "archive_cache": {"hits": 222, "loads": 0, "verifications": 0},
            }
            with patch(
                "backend.app.api.optimization._preflight",
                return_value=(
                    [variant],
                    {},
                    {"underlying_hashes": {}, "derivative_references": []},
                    "c" * 64,
                    2.0,
                    4.0,
                ),
            ), patch(
                "backend.app.api.optimization._variant_coverage",
                new=AsyncMock(return_value={
                    "variant_id": "variant-a",
                    "runnable": True,
                    "trade_count": 1,
                }),
            ), patch(
                "backend.app.api.optimization._archive_coverage_inventory",
                new=AsyncMock(return_value=large_coverage_inventory),
            ):
                proposal = await prepare_optimization_tool(
                    {
                        "strategy_version_id": "immutable-version",
                        "dimensions": [],
                        "candle_archives": {"underlying": "d" * 64, "derivatives": []},
                        "objectives": {
                            "net_profit": "maximize",
                            "max_drawdown": "minimize",
                        },
                        "split_config": {},
                    },
                    session,
                    "conversation-proposal",
                )
            approval = await session.get(AIApproval, proposal["approval_id"])
            job_count = await session.scalar(
                select(func.count()).select_from(OptimizationJob)
            )

        self.assertEqual(proposal["status"], "AWAITING_EXPLICIT_USER_APPROVAL")
        self.assertEqual(proposal["variant_count"], 1)
        self.assertEqual(proposal["runnable_count"], 1)
        self.assertNotIn("supported_dimensions", proposal)
        self.assertEqual(proposal["selected_dimensions"], [])
        self.assertEqual(proposal["archive_coverage"]["derivative_contract_count"], 215)
        self.assertEqual(len(proposal["archive_coverage"]["contract_preview"]), 3)
        self.assertLess(
            len(json.dumps(proposal, default=str).encode("utf-8")),
            12000,
        )
        self.assertEqual(approval.status, "pending")
        self.assertNotIn("submitted_job_id", approval.payload)
        self.assertEqual(job_count, 1)

    async def test_research_job_routes_return_status_and_not_found(self):
        async with self.session_factory() as session:
            session.add(AIResearchJob(
                id="job-complete",
                conversation_id="conversation",
                job_type="backtest",
                status="completed",
                progress=100,
                request={"instrument": "NIFTY 50"},
                result={"total_trades": 3},
            ))
            await session.commit()

        loaded = await self.client.get("/api/ai/jobs/job-complete")
        self.assertEqual(loaded.status_code, 200, loaded.text)
        self.assertEqual(loaded.json()["status"], "completed")
        self.assertEqual(loaded.json()["result"], {"total_trades": 3})

        cancelled = await self.client.delete("/api/ai/jobs/job-complete")
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        self.assertFalse(cancelled.json()["cancellation_requested"])

        missing = await self.client.get("/api/ai/jobs/missing")
        self.assertEqual(missing.status_code, 404)
        missing_cancel = await self.client.delete("/api/ai/jobs/missing")
        self.assertEqual(missing_cancel.status_code, 404)

    async def test_chat_stream_executes_registered_tool_and_continues_conversation(self):
        async with self.session_factory() as session:
            session.add(AISettings(
                id=1,
                provider_base_url="http://localhost:11434/v1",
                model="test-model",
                streaming_enabled=True,
                tool_calling_enabled=True,
                tool_probe_passed=True,
                permissions={"read": True, "draft": False, "backtest": False, "optimization": False},
            ))
            await session.commit()

        conversation = await self.client.post("/api/ai/conversations", json={"title": "Tool test"})
        self.assertEqual(conversation.status_code, 201, conversation.text)
        conversation_id = conversation.json()["id"]

        tool_call = SimpleNamespace(
            index=0,
            id="call-context",
            function=SimpleNamespace(name="get_application_context", arguments="{}"),
        )
        tool_delta = SimpleNamespace(
            choices=[SimpleNamespace(delta=SimpleNamespace(content=None, tool_calls=[tool_call]))]
        )
        answer_delta = SimpleNamespace(
            choices=[SimpleNamespace(delta=SimpleNamespace(content="Capabilities loaded.", tool_calls=[]))]
        )

        class FakeStream:
            def __init__(self, chunks):
                self.chunks = chunks

            def __aiter__(self):
                async def iterate():
                    for chunk in self.chunks:
                        yield chunk
                return iterate()

        class FakeCompletions:
            def __init__(self):
                self.calls = []

            async def create(self, **kwargs):
                self.calls.append(kwargs)
                return FakeStream([tool_delta] if len(self.calls) == 1 else [answer_delta])

        class FakeClient:
            def __init__(self):
                self.chat = SimpleNamespace(completions=FakeCompletions())

            async def close(self):
                return None

        fake_client = FakeClient()
        with patch.object(ai_api, "create_client", return_value=fake_client):
            response = await self.client.post(
                f"/api/ai/conversations/{conversation_id}/chat",
                json={"content": "What capabilities are available?", "context": {}},
            )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("event: tool_start", response.text)
        self.assertIn("event: tool_result", response.text)
        self.assertIn("Capabilities loaded.", response.text)
        self.assertIn("event: done", response.text)
        self.assertEqual(len(fake_client.chat.completions.calls), 2)

        loaded = await self.client.get(f"/api/ai/conversations/{conversation_id}")
        roles = [message["role"] for message in loaded.json()["messages"]]
        self.assertEqual(roles, ["user", "assistant", "tool", "assistant"])

    async def test_chat_synthesizes_after_bounded_tool_call_budget(self):
        async with self.session_factory() as session:
            session.add(AISettings(
                id=1,
                provider_base_url="http://localhost:11434/v1",
                model="test-model",
                streaming_enabled=True,
                tool_calling_enabled=True,
                tool_probe_passed=True,
                permissions={"read": True, "draft": False, "backtest": False, "optimization": False},
            ))
            await session.commit()

        conversation = await self.client.post("/api/ai/conversations", json={"title": "Loop test"})
        self.assertEqual(conversation.status_code, 201, conversation.text)
        conversation_id = conversation.json()["id"]
        final_request = SimpleNamespace(
            choices=[SimpleNamespace(delta=SimpleNamespace(
                content="Here is the summary of the available evidence.",
                tool_calls=[],
            ))]
        )

        class FakeStream:
            def __init__(self, chunks):
                self.chunks = chunks

            def __aiter__(self):
                async def iterate():
                    for chunk in self.chunks:
                        yield chunk
                return iterate()

        class FakeCompletions:
            def __init__(self):
                self.calls = []

            async def create(self, **kwargs):
                self.calls.append(kwargs)
                if len(self.calls) > ai_api.MAX_TOOL_CALL_ROUNDS:
                    return FakeStream([final_request])
                tool_call = SimpleNamespace(
                    index=0,
                    id=f"call-context-{len(self.calls)}",
                    function=SimpleNamespace(name="get_application_context", arguments="{}"),
                )
                return FakeStream([SimpleNamespace(choices=[SimpleNamespace(
                    delta=SimpleNamespace(content=None, tool_calls=[tool_call]),
                )])])

        class FakeClient:
            def __init__(self):
                self.chat = SimpleNamespace(completions=FakeCompletions())

            async def close(self):
                return None

        fake_client = FakeClient()
        with patch.object(ai_api, "create_client", return_value=fake_client):
            response = await self.client.post(
                f"/api/ai/conversations/{conversation_id}/chat",
                json={"content": "Make progress on this task.", "context": {}},
            )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("Here is the summary of the available evidence.", response.text)
        self.assertIn('"tool_call_limit_reached": true', response.text)
        self.assertNotIn("maximum tool-call rounds", response.text.lower())
        self.assertEqual(len(fake_client.chat.completions.calls), ai_api.MAX_TOOL_CALL_ROUNDS + 1)
        last_request = fake_client.chat.completions.calls[-1]
        self.assertIsNone(last_request["tools"])
        self.assertEqual(last_request["tool_choice"], "none")

        loaded = await self.client.get(f"/api/ai/conversations/{conversation_id}")
        self.assertEqual(loaded.json()["messages"][-1]["content"], "Here is the summary of the available evidence.")


if __name__ == "__main__":
    unittest.main()
