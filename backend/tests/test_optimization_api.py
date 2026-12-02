import tempfile
import unittest
from datetime import datetime
from pathlib import Path
import json
import random
import zlib
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import httpx
import pandas as pd
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from backend.app.core.config import settings
from backend.app.core.db import get_db
from backend.app.main import app
from backend.app.market_data.candle_archives import save_candle_archive
from backend.app.market_data.metadata_snapshots import save_market_data_snapshot
from backend.app.market_data.upstox_derivatives import UpstoxDerivativesData
from backend.app.models import (
    Base,
    OptimizationJob,
    OptimizationTrial,
    StrategyConfig,
    StrategyVersion,
)
from backend.app.optimization.variant_space import VariantSpace, generate_variants


class OptimizationApiTests(unittest.IsolatedAsyncioTestCase):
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
        app.dependency_overrides[get_db] = override_get_db
        self.previous_data_dir = settings.PARQUET_DATA_DIR
        self.temp_dir = tempfile.TemporaryDirectory()
        settings.PARQUET_DATA_DIR = self.temp_dir.name
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.clear()
        app.dependency_overrides.update(self.previous_overrides)
        settings.PARQUET_DATA_DIR = self.previous_data_dir
        self.temp_dir.cleanup()
        await self.engine.dispose()

    def _request_body(self):
        frame = pd.DataFrame(
            {
                "open": [100.0, 100.5, 101.0, 101.5, 102.0],
                "high": [101.0, 101.5, 102.0, 102.5, 103.0],
                "low": [99.5, 100.0, 100.5, 101.0, 101.5],
                "close": [100.5, 101.0, 101.5, 102.0, 102.5],
                "volume": [1000, 1100, 1200, 1300, 1400],
            },
            index=pd.DatetimeIndex(
                [
                    datetime(2025, 1, 6, 9, 15, tzinfo=ZoneInfo("Asia/Kolkata")),
                    datetime(2025, 1, 6, 9, 20, tzinfo=ZoneInfo("Asia/Kolkata")),
                    datetime(2025, 1, 6, 9, 25, tzinfo=ZoneInfo("Asia/Kolkata")),
                    datetime(2025, 1, 7, 9, 15, tzinfo=ZoneInfo("Asia/Kolkata")),
                    datetime(2025, 1, 7, 9, 20, tzinfo=ZoneInfo("Asia/Kolkata")),
                ],
                name="timestamp",
            ),
        )
        archive_hash = save_candle_archive(
            frame,
            instrument_key="RELIANCE",
            timeframe="5m",
            from_date="2025-01-06",
            to_date="2025-01-07",
            provider="upstox",
        )
        higher_timeframe_hash = save_candle_archive(
            frame.iloc[[0]],
            instrument_key="RELIANCE",
            timeframe="15m",
            from_date="2025-01-06",
            to_date="2025-01-06",
            provider="upstox",
        )
        return {
            "space": {
                "spec_version": 1,
                "base_strategy": {
                    "schema_version": 2,
                    "name": "Archive-only optimizer test",
                    "instrument": "RELIANCE",
                    "timeframe": "5m",
                    "from_date": "2025-01-06",
                    "to_date": "2025-01-06",
                    "capital": 100000,
                    "slippage": 0,
                    "transaction_costs": {"exchange": "NSE"},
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
                "dimensions": [
                    {
                        "name": "condition_threshold",
                        "path": "/cases/0/entry_when/0/rhs_value",
                        "values": [10000, 10001],
                    },
                    {
                        "name": "fixed_lots",
                        "path": "/cases/0/legs/0/lots",
                        "values": [1, 2],
                    },
                    {
                        "name": "base_timeframe",
                        "path": "/timeframe",
                        "values": ["5m", "15m"],
                    },
                ],
            },
            "candle_archives": {
                "underlying": archive_hash,
                "derivatives": [],
                "underlying_by_timeframe": {"15m": higher_timeframe_hash},
            },
            "market_data_snapshot_hash": None,
        }

    async def test_validation_estimate_run_and_result_fetch_are_archive_only(self):
        body = self._request_body()

        dimensions = await self.client.get("/api/optimization/dimensions")
        self.assertEqual(dimensions.status_code, 200, dimensions.text)
        self.assertTrue(dimensions.json()["dimensions"])

        validated = await self.client.post(
            "/api/optimization/variant-space/validate",
            json={"space": body["space"]},
        )
        self.assertEqual(validated.status_code, 200, validated.text)
        self.assertEqual(validated.json()["counts"]["variant_count"], 8)

        estimate = await self.client.post(
            "/api/optimization/variant-space/estimate",
            json=body,
        )
        self.assertEqual(estimate.status_code, 200, estimate.text)
        self.assertEqual(estimate.json()["variant_count"], 8)
        self.assertEqual(estimate.json()["candle_count"], 4)
        self.assertGreater(estimate.json()["estimated_memory_mib"], 0)

        run = await self.client.post("/api/optimization/batches", json=body)
        self.assertEqual(run.status_code, 200, run.text)
        batch_id = run.json()["batch_id"]
        self.assertEqual(run.json()["variant_count"], 8)
        self.assertGreater(run.json()["runtime_seconds"], 0)
        self.assertGreater(run.json()["execution_seconds"], 0)
        self.assertGreaterEqual(
            run.json()["runtime_seconds"],
            run.json()["execution_seconds"],
        )
        self.assertAlmostEqual(
            run.json()["variants_per_second"],
            8 / run.json()["runtime_seconds"],
            places=1,
        )

        batch = await self.client.get(f"/api/optimization/batches/{batch_id}")
        self.assertEqual(batch.status_code, 200, batch.text)
        self.assertAlmostEqual(
            batch.json()["runtime_seconds"],
            run.json()["runtime_seconds"],
            places=3,
        )

        listed = await self.client.get(
            f"/api/optimization/batches/{batch_id}/variants"
        )
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(len(listed.json()["variants"]), 8)
        checked_timeframes = set()
        for variant in listed.json()["variants"]:
            detail = await self.client.get(
                f"/api/optimization/batches/{batch_id}/variants/"
                f"{variant['variant_id']}"
            )
            self.assertEqual(detail.status_code, 200, detail.text)
            timeframe = detail.json()["strategy_config"]["timeframe"]
            if timeframe in checked_timeframes:
                continue
            checked_timeframes.add(timeframe)
            expected_hash = body["candle_archives"]["underlying_by_timeframe"].get(
                timeframe,
                body["candle_archives"]["underlying"],
            )
            self.assertEqual(
                detail.json()["provenance_summary"]["underlying_archive_hash"],
                expected_hash,
            )
        first_id = listed.json()["variants"][0]["variant_id"]
        result = await self.client.get(
            f"/api/optimization/batches/{batch_id}/variants/{first_id}"
        )
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["strategy_config"]["instrument"], "RELIANCE")
        self.assertEqual(result.json()["trades"], [])
        self.assertEqual(
            result.json()["provenance_summary"]["price_provenance"],
            "ACTUAL_HISTORICAL",
        )
        self.assertIn("db://", result.json()["trade_list_ref"])

    async def test_durable_job_submission_progress_and_cancellation(self):
        body = self._request_body()
        with patch(
            "backend.app.optimization.jobs.enqueue_optimization_job"
        ) as enqueue:
            submitted = await self.client.post(
                "/api/optimization/jobs",
                json=body,
            )

        self.assertEqual(submitted.status_code, 202, submitted.text)
        job_id = submitted.json()["job_id"]
        self.assertEqual(submitted.json()["total_trials"], 8)
        enqueue.assert_called_once_with(job_id)

        status = await self.client.get(f"/api/optimization/jobs/{job_id}")
        self.assertEqual(status.status_code, 200, status.text)
        self.assertEqual(status.json()["status"], "queued")
        self.assertEqual(status.json()["completed_trials"], 0)
        self.assertEqual(
            status.json()["progress"],
            {"completed": 0, "total": 8},
        )

        trials = await self.client.get(
            f"/api/optimization/jobs/{job_id}/trials"
        )
        self.assertEqual(trials.status_code, 200, trials.text)
        self.assertEqual(trials.json()["trials"], [])

        cancelled = await self.client.post(
            f"/api/optimization/jobs/{job_id}/cancel"
        )
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        self.assertEqual(cancelled.json()["status"], "cancelled")
        self.assertEqual(cancelled.json()["completed_trials"], 0)

    async def test_job_submission_enforces_trial_caps(self):
        body = self._request_body()
        body["execution_mode"] = "seeded_sample"
        body["sample_count"] = 2
        body["max_trials"] = 3
        original_cap = settings.OPTIMIZATION_MAX_VARIANTS
        settings.OPTIMIZATION_MAX_VARIANTS = 2
        try:
            response = await self.client.post(
                "/api/optimization/jobs",
                json=body,
            )
        finally:
            settings.OPTIMIZATION_MAX_VARIANTS = original_cap

        self.assertEqual(response.status_code, 413)
        self.assertIn("max_trials", response.json()["detail"])

    async def test_job_submission_cannot_raise_runtime_or_memory_caps(self):
        body = self._request_body()
        body["max_runtime_seconds"] = settings.OPTIMIZATION_RUNTIME_CAP_SECONDS + 1
        runtime = await self.client.post(
            "/api/optimization/jobs",
            json=body,
        )
        self.assertEqual(runtime.status_code, 413)
        self.assertIn("runtime", runtime.json()["detail"].lower())

        body.pop("max_runtime_seconds")
        body["max_memory_mib"] = settings.OPTIMIZATION_MEMORY_CAP_MB + 1
        memory = await self.client.post(
            "/api/optimization/jobs",
            json=body,
        )
        self.assertEqual(memory.status_code, 413)
        self.assertIn("memory", memory.json()["detail"].lower())

    async def test_job_submission_supports_condition_ablation_search(self):
        body = self._request_body()
        body["space"]["dimensions"] = []
        body["execution_mode"] = "condition_ablation"
        with patch(
            "backend.app.optimization.jobs.enqueue_optimization_job"
        ) as enqueue:
            response = await self.client.post(
                "/api/optimization/jobs",
                json=body,
            )

        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json()["search_method"], "condition_ablation")
        self.assertEqual(response.json()["total_trials"], 2)
        enqueue.assert_called_once_with(response.json()["job_id"])

    async def test_resumed_job_skips_trials_already_persisted(self):
        from backend.app.api.optimization import OptimizationJobRequest
        from backend.app.optimization import jobs
        from backend.app.optimization.variant_space import generate_variants

        body = self._request_body()
        body.update({
            "strategy_id": "strategy-resume-test",
            "objectives": {
                "net_profit": "maximize",
                "max_drawdown": "minimize",
            },
            "split_config": {"finalist_count": 16},
        })
        request = OptimizationJobRequest.model_validate(body)
        variants = generate_variants(request.space)
        job_id = "job-resume-test"
        data_fingerprint = "b" * 64
        snapshot_fingerprint = request.market_data_snapshot_hash
        limits = {
            "max_trials": 256,
            "max_runtime_seconds": 120,
            "max_memory_mib": 512,
            "max_concurrent_jobs": 1,
            "max_data_range_days": 365,
        }
        async with self.session_factory() as session:
            session.add(
                OptimizationJob(
                    id=job_id,
                    strategy_id=request.strategy_id,
                    strategy_version="a" * 64,
                    request=request.model_dump(mode="json"),
                    search_method="grid",
                    objectives=request.objectives,
                    split_config=request.split_config,
                    limits=limits,
                    status="queued",
                    total_trials=len(variants),
                    completed_trials=1,
                )
            )
            first = variants[0]
            session.add(
                OptimizationTrial(
                    job_id=job_id,
                    variant_id=first["variant_id"],
                    fingerprint=first["fingerprint"],
                    status="completed",
                    overrides=first["overrides"],
                    metrics_by_segment={"full": {"net_profit": 1.0}},
                    cost_basis="ACTUAL_HISTORICAL",
                    provenance_summary={"price_provenance": "ACTUAL_HISTORICAL"},
                    data_fingerprint=data_fingerprint,
                    snapshot_fingerprint=snapshot_fingerprint,
                    duration_seconds=0.1,
                    compressed_strategy_config=zlib.compress(
                        json.dumps(first["strategy_config"]).encode("utf-8")
                    ),
                    compressed_trades=zlib.compress(b"[]"),
                )
            )
            await session.commit()

        candles = pd.DataFrame(
            {
                "open": [1.0, 1.0, 1.0],
                "high": [1.0, 1.0, 1.0],
                "low": [1.0, 1.0, 1.0],
                "close": [1.0, 1.0, 1.0],
                "volume": [1, 1, 1],
            },
            index=pd.DatetimeIndex(
                [
                    datetime(2025, 1, 6, 9, 15, tzinfo=ZoneInfo("Asia/Kolkata")),
                    datetime(2025, 1, 7, 9, 15, tzinfo=ZoneInfo("Asia/Kolkata")),
                    datetime(2025, 1, 8, 9, 15, tzinfo=ZoneInfo("Asia/Kolkata")),
                ],
                name="timestamp",
            ),
        )
        archive_context = {
            "derivative_references": [],
            "base_strategy": variants[0]["strategy_config"],
            "metadata_snapshot": None,
        }
        replayed_ids = []

        async def replay(_space, **kwargs):
            for item in kwargs["variant_records"]:
                replayed_ids.append(item["variant_id"])
                await kwargs["result_callback"]({
                    **item,
                    "status": "completed",
                    "duration_seconds": 0.01,
                    "result": {
                        "net_profit": 2.0,
                        "max_drawdown": 0.1,
                        "cost_basis": "ACTUAL_HISTORICAL",
                        "price_provenance": "ACTUAL_HISTORICAL",
                        "trades": [],
                    },
                })

        with patch(
            "backend.app.optimization.jobs.AsyncSessionLocal",
            self.session_factory,
        ) as session_factory_patch, patch(
            "backend.app.api.optimization._preflight",
            return_value=(
                variants,
                {"5m": candles, "15m": candles},
                archive_context,
                data_fingerprint,
                1.0,
                1.0,
            ),
        ) as preflight_mock, patch(
            "backend.app.api.optimization._archive_coverage_inventory",
            new=AsyncMock(return_value={
                "schema_version": 1,
                "underlying_by_timeframe": {},
                "derivative_contracts": [],
            }),
        ), patch(
            "backend.app.optimization.jobs.replay_variants",
            side_effect=replay,
        ) as replay_mock:
            self.assertIsNotNone(session_factory_patch)
            await jobs.process_optimization_job(job_id)
            await jobs.process_optimization_job(job_id)

        preflight_mock.assert_called_once()
        self.assertEqual(
            replayed_ids,
            [
                item["variant_id"]
                for _ in range(3)
                for item in variants[1:]
            ],
        )
        self.assertEqual(replay_mock.call_count, 3)
        async with self.session_factory() as session:
            job = await session.get(OptimizationJob, job_id)
            trials = (
                await session.execute(
                    select(OptimizationTrial).where(
                        OptimizationTrial.job_id == job_id
                    )
                )
            ).scalars().all()
        self.assertEqual(job.status, "completed")
        self.assertEqual(job.completed_trials, len(variants))
        self.assertEqual(len(trials), len(variants))
        self.assertEqual(
            {trial.status for trial in trials},
            {"completed"},
        )
        job_status = await self.client.get(
            f"/api/optimization/jobs/{job_id}"
        )
        self.assertEqual(job_status.status_code, 200, job_status.text)
        self.assertEqual(job_status.json()["completed_trials"], len(variants))
        frozen_selection = job_status.json()["split_config"]["selections"][
            "chronological"
        ]
        self.assertEqual(
            frozen_selection["source_segments"],
            ["train", "validation"],
        )
        self.assertTrue(job_status.json()["split_config"]["test_touched"])
        self.assertEqual(
            job_status.json()["split_config"]["archive_coverage"]["schema_version"],
            1,
        )
        self.assertTrue(
            all(
                item["touched"]
                for item in job_status.json()["split_config"]["test_evaluations"]
            )
        )
        trial_detail = await self.client.get(
            f"/api/optimization/jobs/{job_id}/trials/"
            f"{variants[1]['variant_id']}"
        )
        self.assertEqual(trial_detail.status_code, 200, trial_detail.text)
        self.assertEqual(
            trial_detail.json()["trades"],
            {"train": [], "validation": [], "test": []},
        )
        self.assertEqual(
            trial_detail.json()["metrics_by_segment"]["test"]["status"],
            "COMPLETED",
        )
        robustness = trial_detail.json()["metrics_by_segment"]["robustness"][
            "chronological"
        ]
        self.assertEqual(robustness["source_segments"], ["validation"])
        self.assertEqual(robustness["total_variants_tried"], len(variants))
        self.assertEqual(
            robustness["cross_instrument"]["status"],
            "NOT_RUN",
        )
        self.assertEqual(
            trial_detail.json()["provenance_summary"]["price_provenance"],
            "ACTUAL_HISTORICAL",
        )

    async def test_save_recommended_candidate_creates_idempotent_version(self):
        body = self._request_body()
        variants = generate_variants(VariantSpace.model_validate(body["space"]))
        variant = variants[0]
        job_id = "job-version-test"
        async with self.session_factory() as session:
            session.add(
                OptimizationJob(
                    id=job_id,
                    strategy_id="strategy-version-test",
                    strategy_version="a" * 64,
                    request=body,
                    search_method="grid",
                    objectives={"net_profit": "maximize", "max_drawdown": "minimize"},
                    split_config={},
                    limits={},
                    status="completed",
                    total_trials=1,
                    completed_trials=1,
                )
            )
            session.add(
                OptimizationTrial(
                    job_id=job_id,
                    variant_id=variant["variant_id"],
                    fingerprint=variant["fingerprint"],
                    status="completed",
                    overrides=variant["overrides"],
                    metrics_by_segment={
                        "candidate_assessments": {
                            "chronological": {
                                "status": "RECOMMENDED",
                                "reasons": [],
                            }
                        }
                    },
                    cost_basis="ACTUAL_HISTORICAL",
                    provenance_summary={"price_provenance": "ACTUAL_HISTORICAL"},
                    data_fingerprint="b" * 64,
                    snapshot_fingerprint=None,
                    duration_seconds=1.0,
                    compressed_strategy_config=zlib.compress(
                        json.dumps(variant["strategy_config"]).encode("utf-8")
                    ),
                    compressed_trades=zlib.compress(b"{}"),
                )
            )
            await session.commit()

        path = (
            f"/api/optimization/jobs/{job_id}/trials/"
            f"{variant['variant_id']}/save-candidate"
        )
        first = await self.client.post(path, json={"name": "Approved candidate"})
        self.assertEqual(first.status_code, 201, first.text)
        first_version = first.json()
        self.assertEqual(first_version["version_number"], 1)
        self.assertEqual(first_version["parent_version"], "a" * 64)
        self.assertFalse(first_version["already_saved"])

        second = await self.client.post(path, json={"name": "Rename attempt"})
        self.assertEqual(second.status_code, 201, second.text)
        self.assertTrue(second.json()["already_saved"])
        self.assertEqual(second.json()["version_id"], first_version["version_id"])
        self.assertEqual(second.json()["name"], "Approved candidate")

        listed = await self.client.get(
            f"/api/optimization/jobs/{job_id}/versions"
        )
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(len(listed.json()["versions"]), 1)
        async with self.session_factory() as session:
            stored = await session.get(StrategyVersion, first_version["version_id"])
        self.assertEqual(stored.strategy_config, variant["strategy_config"])

    async def test_saved_strategy_snapshot_is_immutable_and_idempotent(self):
        body = self._request_body()
        strategy = body["space"]["base_strategy"]
        async with self.session_factory() as session:
            saved = StrategyConfig(
                name="Snapshot source",
                config_json=strategy,
                indicators_config=[],
            )
            session.add(saved)
            await session.commit()
            await session.refresh(saved)
            saved_id = saved.id

        first = await self.client.post(
            "/api/optimization/strategy-versions/from-saved-strategy",
            json={"strategy_config_id": saved_id},
        )
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(first.json()["version_number"], 1)
        self.assertEqual(first.json()["parent_version"], "ROOT")
        self.assertFalse(first.json()["already_saved"])

        second = await self.client.post(
            "/api/optimization/strategy-versions/from-saved-strategy",
            json={"strategy_config_id": saved_id},
        )
        self.assertEqual(second.status_code, 201, second.text)
        self.assertTrue(second.json()["already_saved"])
        self.assertEqual(second.json()["version_id"], first.json()["version_id"])

        listed = await self.client.get(
            f"/api/optimization/strategy-versions/{saved_id}"
        )
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(len(listed.json()["versions"]), 1)
        self.assertEqual(
            listed.json()["versions"][0]["source_kind"],
            "saved_strategy_snapshot",
        )

    async def test_startup_requeues_interrupted_optimization_jobs(self):
        from backend.app.optimization import jobs

        async with self.session_factory() as session:
            session.add(
                OptimizationJob(
                    id="job-interrupted",
                    strategy_id=None,
                    strategy_version="c" * 64,
                    request={},
                    search_method="grid",
                    objectives={},
                    split_config={},
                    limits={},
                    status="running",
                    total_trials=1,
                    completed_trials=0,
                )
            )
            await session.commit()

        enqueued = []
        with (
            patch("backend.app.optimization.jobs.AsyncSessionLocal", self.session_factory),
            patch(
                "backend.app.optimization.jobs.enqueue_optimization_job",
                side_effect=enqueued.append,
            ),
        ):
            await jobs.resume_queued_optimization_jobs()

        async with self.session_factory() as session:
            job = await session.get(OptimizationJob, "job-interrupted")
        self.assertEqual(job.status, "queued")
        self.assertEqual(enqueued, ["job-interrupted"])

    async def test_coverage_preflight_reports_runnable_variants_and_archive_sessions(self):
        body = self._request_body()

        response = await self.client.post(
            "/api/optimization/coverage/preflight",
            json=body,
        )

        self.assertEqual(response.status_code, 200, response.text)
        report = response.json()
        self.assertTrue(report["valid"])
        self.assertEqual(report["variant_count"], 8)
        self.assertEqual(report["runnable_count"], 8)
        self.assertEqual(report["rejected_count"], 0)
        self.assertEqual(len(report["runnable_variants"]), 8)
        self.assertEqual(report["rejected_variants"], [])
        underlying = report["archive_coverage"]["underlying_by_timeframe"]
        self.assertEqual(
            underlying["5m"]["observed_sessions"],
            ["2025-01-06"],
        )
        self.assertEqual(underlying["5m"]["candle_count"], 3)
        self.assertEqual(report["archive_coverage"]["derivative_contracts"], [])

    async def test_coverage_preflight_rejects_contract_without_actual_archived_prices(self):
        timezone_ist = ZoneInfo("Asia/Kolkata")
        underlying = pd.DataFrame(
            {
                "open": [101.0, 102.0, 103.0],
                "high": [102.0, 103.0, 104.0],
                "low": [100.0, 101.0, 102.0],
                "close": [101.0, 102.0, 103.0],
                "volume": [1000, 1100, 1200],
            },
            index=pd.DatetimeIndex([
                datetime(2025, 1, 6, 9, 20, tzinfo=timezone_ist),
                datetime(2025, 1, 6, 9, 25, tzinfo=timezone_ist),
                datetime(2025, 1, 6, 9, 30, tzinfo=timezone_ist),
            ], name="timestamp"),
        )
        underlying_hash = save_candle_archive(
            underlying,
            instrument_key="NSE_INDEX|Nifty 50",
            timeframe="5m",
            from_date="2025-01-06",
            to_date="2025-01-06",
            provider="upstox",
        )
        derivative_times = pd.date_range(
            "2025-01-06T09:15:00+05:30",
            periods=15,
            freq="1min",
        )
        derivative_frame = pd.DataFrame(
            {
                "open": [10.0] * 15,
                "high": [11.0] * 15,
                "low": [9.0] * 15,
                "close": [10.5] * 15,
                "volume": [100] * 15,
                "oi": [1000] * 15,
            },
            index=pd.DatetimeIndex(derivative_times, name="timestamp"),
        )
        contract_key = "NSE_FO|atm-contract|2025-01-30"
        derivative_hash = save_candle_archive(
            derivative_frame,
            instrument_key=contract_key,
            timeframe="5m",
            from_date="2025-01-06",
            to_date="2025-01-06",
            provider="upstox",
        )
        snapshot_payload = {
            "snapshot_schema_version": UpstoxDerivativesData.snapshot_schema_version,
            "resolver_version": UpstoxDerivativesData.resolver_version,
            "strategy_schema_version": 2,
            "provider": "upstox",
            "symbol": "NIFTY 50",
            "underlying_key": "NSE_INDEX|Nifty 50",
            "expiries": ["2025-01-30"],
            "contracts": {
                "option|2025-01-30": [
                    {
                        "instrument_key": contract_key,
                        "underlying_key": "NSE_INDEX|Nifty 50",
                        "instrument_type": "CE",
                        "strike_price": 100,
                        "lot_size": 25,
                        "expiry": "2025-01-30",
                    },
                    {
                        "instrument_key": "NSE_FO|missing-contract|2025-01-30",
                        "underlying_key": "NSE_INDEX|Nifty 50",
                        "instrument_type": "CE",
                        "strike_price": 110,
                        "lot_size": 25,
                        "expiry": "2025-01-30",
                    },
                ]
            },
            "contract_sources": {
                "option|2025-01-30": "fixture metadata snapshot",
            },
            "instrument_master": [],
        }
        snapshot_hash = save_market_data_snapshot(snapshot_payload)
        body = {
            "space": {
                "spec_version": 1,
                "base_strategy": {
                    "schema_version": 2,
                    "name": "Strike coverage preflight",
                    "instrument": "NIFTY 50",
                    "timeframe": "5m",
                    "from_date": "2025-01-06",
                    "to_date": "2025-01-06",
                    "capital": 100000,
                    "slippage": 0,
                    "transaction_costs": {"exchange": "NSE"},
                    "trading_window": {
                        "start_time": "09:15",
                        "end_time": "15:14",
                    },
                    "risk_management": {
                        "max_transactions_per_day": 1,
                        "transaction_sl_pct": None,
                        "transaction_tp_pct": None,
                    },
                    "cases": [{
                        "case_id": 1,
                        "entry_when": [{
                            "lhs": "Current Candle Close",
                            "op": ">=",
                            "rhs_value": 101,
                        }],
                        "exit_when": [{
                            "lhs": "Current Candle Close",
                            "op": ">=",
                            "rhs_value": 103,
                        }],
                        "legs": [{
                            "segment": "Option",
                            "action": "Buy",
                            "option_type": "CE",
                            "expiry": "NEAREST_EXPIRY",
                            "strike_selection": "ATM",
                            "lots": 1,
                        }],
                    }],
                },
                "dimensions": [{
                    "name": "contract_selector",
                    "path": "/cases/0/legs/0/strike_selection",
                    "values": ["ATM", "OTM 1"],
                }],
            },
            "candle_archives": {
                "underlying": underlying_hash,
                "derivatives": [{
                    "archive_hash": derivative_hash,
                    "instrument_key": contract_key,
                    "timeframe": "5m",
                    "from_date": "2025-01-06",
                    "to_date": "2025-01-06",
                    "columns": [
                        "timestamp", "open", "high", "low", "close", "volume", "oi",
                    ],
                }],
            },
            "market_data_snapshot_hash": snapshot_hash,
        }

        response = await self.client.post(
            "/api/optimization/coverage/preflight",
            json=body,
        )

        self.assertEqual(response.status_code, 200, response.text)
        report = response.json()
        self.assertEqual(report["variant_count"], 2)
        self.assertEqual(report["runnable_count"], 1, report)
        self.assertEqual(report["rejected_count"], 1)
        self.assertTrue(report["runnable_variants"][0]["runnable"])
        self.assertFalse(report["rejected_variants"][0]["runnable"])
        self.assertIn(
            "No overlapping stored candle archive",
            report["rejected_variants"][0]["reason"],
        )
        self.assertEqual(
            report["archive_coverage"]["derivative_contracts"][0]["status"],
            "available",
        )

    async def test_fingerprint_mismatch_blocks_estimation(self):
        body = self._request_body()
        archive_path = (
            Path(settings.PARQUET_DATA_DIR)
            / "candle_archives"
            / f"{body['candle_archives']['underlying']}.parquet"
        )
        corrupted = pd.read_parquet(archive_path)
        corrupted.loc[0, "close"] += 1
        corrupted.to_parquet(archive_path, index=False)
        response = await self.client.post(
            "/api/optimization/variant-space/estimate",
            json=body,
        )
        self.assertEqual(response.status_code, 422)
        self.assertIn("fingerprint mismatch", response.json()["detail"].lower())

    async def test_cap_response_offers_deterministic_sample_alternative(self):
        body = self._request_body()
        original_cap = settings.OPTIMIZATION_MAX_VARIANTS
        settings.OPTIMIZATION_MAX_VARIANTS = 2
        try:
            validation = await self.client.post(
                "/api/optimization/variant-space/validate",
                json={"space": body["space"]},
            )
            self.assertEqual(validation.status_code, 200, validation.text)
            self.assertFalse(validation.json()["runnable"])
            self.assertTrue(validation.json()["counts"]["cap_exceeded"])

            body["execution_mode"] = "seeded_sample"
            body["sample_count"] = 2
            body["sample_seed"] = 42
            estimate = await self.client.post(
                "/api/optimization/variant-space/estimate",
                json=body,
            )
            self.assertEqual(estimate.status_code, 200, estimate.text)
            self.assertEqual(estimate.json()["variant_count"], 2)
            self.assertEqual(estimate.json()["execution_mode"], "seeded_sample")
        finally:
            settings.OPTIMIZATION_MAX_VARIANTS = original_cap

    async def test_runtime_and_memory_caps_block_estimation(self):
        body = self._request_body()
        original_runtime_cap = settings.OPTIMIZATION_RUNTIME_CAP_SECONDS
        original_memory_cap = settings.OPTIMIZATION_MEMORY_CAP_MB
        try:
            settings.OPTIMIZATION_RUNTIME_CAP_SECONDS = 0.001
            runtime = await self.client.post(
                "/api/optimization/variant-space/estimate",
                json=body,
            )
            self.assertEqual(runtime.status_code, 413)
            self.assertIn("runtime", runtime.json()["detail"].lower())

            settings.OPTIMIZATION_RUNTIME_CAP_SECONDS = original_runtime_cap
            settings.OPTIMIZATION_MEMORY_CAP_MB = 1
            memory = await self.client.post(
                "/api/optimization/variant-space/estimate",
                json=body,
            )
            self.assertEqual(memory.status_code, 413)
            self.assertIn("memory", memory.json()["detail"].lower())
        finally:
            settings.OPTIMIZATION_RUNTIME_CAP_SECONDS = original_runtime_cap
            settings.OPTIMIZATION_MEMORY_CAP_MB = original_memory_cap

    async def test_no_edge_search_pipeline_has_zero_recommendations_over_20_seeds(self):
        from backend.app.optimization import jobs

        timezone_ist = ZoneInfo("Asia/Kolkata")
        session_dates = pd.bdate_range("2025-01-06", periods=20)
        underlying_times = []
        derivative_times = []
        for session_date in session_dates:
            session_start = pd.Timestamp(session_date.date(), tz=timezone_ist)
            underlying_times.extend(
                session_start + pd.Timedelta(hours=hour, minutes=minute)
                for hour, minute in (
                    (9, 20),
                    (10, 20),
                    (12, 20),
                    (13, 20),
                    (15, 10),
                )
            )
            derivative_times.extend(
                pd.date_range(
                    session_start + pd.Timedelta(hours=9, minutes=15),
                    periods=375,
                    freq="1min",
                )
            )

        underlying = pd.DataFrame(
            {
                "open": 100.0,
                "high": 100.0,
                "low": 100.0,
                "close": 100.0,
                "volume": 1000,
            },
            index=pd.DatetimeIndex(underlying_times, name="timestamp"),
        )
        derivative = pd.DataFrame(
            {
                "open": 10.0,
                "high": 10.0,
                "low": 10.0,
                "close": 10.0,
                "volume": 100,
                "oi": 1000,
            },
            index=pd.DatetimeIndex(derivative_times, name="timestamp"),
        )
        underlying_hash = save_candle_archive(
            underlying,
            instrument_key="NSE_INDEX|Nifty 50",
            timeframe="5m",
            from_date=session_dates[0].date().isoformat(),
            to_date=session_dates[-1].date().isoformat(),
            provider="upstox",
        )
        contract_key = "NSE_FO|no-edge-atm|27-02-2025"
        derivative_hash = save_candle_archive(
            derivative,
            instrument_key=contract_key,
            timeframe="5m",
            from_date=session_dates[0].date().isoformat(),
            to_date=session_dates[-1].date().isoformat(),
            provider="upstox",
        )
        snapshot_hash = save_market_data_snapshot({
            "snapshot_schema_version": UpstoxDerivativesData.snapshot_schema_version,
            "resolver_version": UpstoxDerivativesData.resolver_version,
            "strategy_schema_version": 2,
            "provider": "upstox",
            "symbol": "NIFTY 50",
            "underlying_key": "NSE_INDEX|Nifty 50",
            "expiries": ["2025-02-27"],
            "contracts": {
                "option|2025-02-27": [{
                    "instrument_key": contract_key,
                    "underlying_key": "NSE_INDEX|Nifty 50",
                    "instrument_type": "CE",
                    "strike_price": 100,
                    "lot_size": 1,
                    "expiry": "2025-02-27",
                    "weekly": False,
                }],
            },
            "contract_sources": {
                "option|2025-02-27": "fixed no-edge test fixture",
            },
            "instrument_master": [],
        })
        archive_reference = {
            "archive_hash": derivative_hash,
            "instrument_key": contract_key,
            "timeframe": "5m",
            "from_date": session_dates[0].date().isoformat(),
            "to_date": session_dates[-1].date().isoformat(),
            "columns": [
                "timestamp",
                "open",
                "high",
                "low",
                "close",
                "volume",
                "oi",
            ],
        }
        limits = {
            "max_trials": 4,
            "max_runtime_seconds": 120,
            "max_memory_mib": 512,
            "max_concurrent_jobs": 1,
            "max_data_range_days": 365,
        }
        recommendation_count = 0
        entry_start_times = set()

        with patch(
            "backend.app.optimization.jobs.AsyncSessionLocal",
            self.session_factory,
        ):
            for seed in range(20):
                entry_start = random.Random(seed).choice(
                    ("09:20", "10:20", "12:20", "13:20")
                )
                entry_start_times.add(entry_start)
                strategy = {
                    "schema_version": 2,
                    "name": f"No-edge control {seed}",
                    "instrument": "NIFTY 50",
                    "timeframe": "5m",
                    "from_date": session_dates[0].date().isoformat(),
                    "to_date": session_dates[-1].date().isoformat(),
                    "capital": 100000,
                    "slippage": 0.1,
                    "transaction_costs": {"exchange": "NSE"},
                    "trading_window": {
                        "start_time": entry_start,
                        "end_time": "15:14",
                    },
                    "risk_management": {
                        "max_transactions_per_day": 1,
                        "transaction_sl_pct": None,
                        "transaction_tp_pct": None,
                    },
                    "cases": [{
                        "case_id": 1,
                        "entry_when": [{
                            "lhs": "Current Candle Close",
                            "op": ">=",
                            "rhs_value": 100,
                        }],
                        "exit_when": [{
                            "lhs": "Time",
                            "op": ">=",
                            "rhs_value": "15:10",
                        }],
                        "legs": [{
                            "segment": "Option",
                            "action": "Buy",
                            "option_type": "CE",
                            "expiry": "NEAREST_EXPIRY",
                            "strike_selection": "ATM",
                            "lots": 1,
                        }],
                    }],
                }
                request = {
                    "space": {
                        "spec_version": 1,
                        "base_strategy": strategy,
                        "dimensions": [
                            {
                                "name": "fixed_lots",
                                "path": "/cases/0/legs/0/lots",
                                "values": [1, 2],
                            },
                            {
                                "name": "stop_loss_percent",
                                "path": "/risk_management/transaction_sl_pct",
                                "values": [None, 5],
                            },
                        ],
                    },
                    "candle_archives": {
                        "underlying": underlying_hash,
                        "derivatives": [archive_reference],
                        "underlying_by_timeframe": {},
                    },
                    "market_data_snapshot_hash": snapshot_hash,
                    "sample_seed": seed,
                    "objectives": {
                        "net_profit": "maximize",
                        "max_drawdown": "minimize",
                    },
                    "split_config": {
                        "min_sessions_per_segment": 5,
                        "min_trades_per_segment": 10,
                        "finalist_count": 1,
                    },
                    "max_trials": 4,
                    "max_runtime_seconds": 120,
                    "max_memory_mib": 512,
                }
                job_id = f"no-edge-{seed:02d}"
                async with self.session_factory() as session:
                    session.add(
                        OptimizationJob(
                            id=job_id,
                            strategy_version="a" * 64,
                            request=request,
                            search_method="grid",
                            seed=seed,
                            objectives=request["objectives"],
                            split_config=request["split_config"],
                            limits=limits,
                            status="queued",
                            total_trials=4,
                        )
                    )
                    await session.commit()

                await jobs.process_optimization_job(job_id)

                async with self.session_factory() as session:
                    job = await session.get(OptimizationJob, job_id)
                    trials = (
                        await session.execute(
                            select(OptimizationTrial).where(
                                OptimizationTrial.job_id == job_id
                            )
                        )
                    ).scalars().all()
                self.assertEqual(job.status, "completed", job.error)
                self.assertEqual(job.completed_trials, 4)
                selection = job.split_config["selections"]["chronological"]
                self.assertEqual(
                    selection["source_segments"],
                    ["train", "validation"],
                )
                self.assertEqual(selection["total_variants_tried"], 4)
                self.assertTrue(job.split_config["test_touched"])
                self.assertTrue(
                    any(
                        trial.metrics_by_segment.get("candidate_assessments")
                        for trial in trials
                    )
                )
                archive_cache = job.split_config["archive_cache"]
                self.assertEqual(archive_cache["loads"], 2)
                self.assertEqual(archive_cache["verifications"], 2)
                self.assertGreater(archive_cache["hits"], 0)

                seed_recommendations = 0
                for trial in trials:
                    self.assertNotEqual(trial.cost_basis, "THEORETICAL")
                    self.assertEqual(
                        trial.provenance_summary["segments"]["validation"][
                            "price_provenance"
                        ],
                        "ACTUAL_HISTORICAL",
                    )
                    self.assertEqual(
                        trial.metrics_by_segment["validation"]["evidence"][
                            "session_count"
                        ],
                        4,
                    )
                    validation_trades = json.loads(
                        zlib.decompress(trial.compressed_trades)
                    ).get("validation", [])
                    self.assertTrue(validation_trades)
                    self.assertTrue(
                        all(float(trade["gross_profit"]) == 0 for trade in validation_trades)
                    )
                    self.assertLess(
                        trial.metrics_by_segment["validation"]["metrics"]["net_profit"],
                        0,
                    )
                    assessment = (
                        trial.metrics_by_segment
                        .get("candidate_assessments", {})
                        .get("chronological")
                    )
                    if assessment is not None:
                        self.assertFalse(assessment["test_segment_used"])
                        seed_recommendations += (
                            assessment["status"] == "RECOMMENDED"
                        )
                        self.assertEqual(
                            assessment["status"],
                            "INSUFFICIENT_EVIDENCE",
                        )
                recommendation_count += seed_recommendations

        self.assertGreater(len(entry_start_times), 1)
        self.assertEqual(recommendation_count, 0)
