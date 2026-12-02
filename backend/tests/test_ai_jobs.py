import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from backend.app.ai.jobs import cancel_job, reconcile_interrupted_jobs, track_job
from backend.app.ai.tools import run_strategy_backtest_tool
from backend.app.models import AIResearchJob, Base, StrategyVersion


class AIJobTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_job_cancels_tracked_task(self):
        async def wait_forever():
            await asyncio.Event().wait()

        task = asyncio.create_task(wait_forever())
        await asyncio.sleep(0)
        track_job("cancel-test", task, "running")

        self.assertTrue(cancel_job("cancel-test"))
        await asyncio.gather(task, return_exceptions=True)
        self.assertTrue(task.cancelled())
        self.assertFalse(cancel_job("cancel-test"))
        track_job("cancel-test", task, "cancelled")

    async def test_reconcile_marks_running_jobs_interrupted(self):
        engine = create_async_engine(
            "sqlite+aiosqlite:///:memory:",
            poolclass=StaticPool,
        )
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            session_factory = async_sessionmaker(engine, expire_on_commit=False)
            async with session_factory() as session:
                session.add(AIResearchJob(
                    id="interrupted-job",
                    conversation_id="conversation",
                    job_type="optimization",
                    status="running",
                    request={"seed": 7},
                ))
                await session.commit()

            with patch("backend.app.ai.jobs.AsyncSessionLocal", session_factory):
                await reconcile_interrupted_jobs()

            async with session_factory() as session:
                job = (await session.execute(
                    select(AIResearchJob).where(AIResearchJob.id == "interrupted-job")
                )).scalar_one()
                self.assertEqual(job.status, "interrupted")
                self.assertEqual(
                    job.error,
                    "The application restarted before this research job completed.",
                )
                self.assertIsNotNone(job.completed_at)
        finally:
            await engine.dispose()


class AIBacktestJobTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///:memory:",
            poolclass=StaticPool,
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def test_backtest_job_persists_actual_engine_summary(self):
        engine_result = {
            "instrument": "NIFTY 50",
            "timeframe": "5m",
            "total_trades": 2,
            "net_pnl": 1250,
            "trades": [{"pnl": 750}, {"pnl": 500}],
            "equity_curve": [{"equity": 101250}],
            "actual_first_candle": "2026-01-01",
            "actual_last_candle": "2026-01-10",
            "requested_from_date": "2026-01-01",
            "requested_to_date": "2026-01-10",
            "candle_archives": {
                "underlying": "a" * 64,
                "derivatives": [{
                    "archive_hash": "b" * 64,
                    "instrument_key": "NSE_FO|contract",
                    "timeframe": "5m",
                    "from_date": "2026-01-01",
                    "to_date": "2026-01-10",
                    "columns": ["timestamp", "open", "high", "low", "close", "volume"],
                }],
            },
            "market_data_snapshot_hash": "c" * 64,
        }
        updates = []

        async def report(update):
            updates.append(update)

        async with self.session_factory() as session:
            with patch(
                "backend.app.ai.tools._run_backtest",
                new=AsyncMock(return_value=engine_result),
            ) as backtest:
                result = await run_strategy_backtest_tool(
                    {"config": {"instrument": "NIFTY 50"}},
                    session,
                    "conversation",
                    report,
                )
            backtest.assert_awaited_once_with({"instrument": "NIFTY 50"})
            self.assertEqual(result["net_pnl"], 1250)
            job = await session.get(AIResearchJob, result["job_id"])
            self.assertEqual(job.status, "completed")
            self.assertEqual(job.result["net_pnl"], 1250)
            self.assertEqual(
                job.result["candle_archives"]["underlying"],
                "a" * 64,
            )
            self.assertEqual(
                job.result["market_data_snapshot_hash"],
                "c" * 64,
            )
            self.assertEqual(result["derivative_archive_count"], 1)
            self.assertNotIn("candle_archives", result)
            self.assertEqual([update["status"] for update in updates], ["running", "completed"])

    async def test_optimizer_baseline_tool_runs_exact_immutable_version(self):
        from backend.app.ai.tools import run_optimizer_baseline_backtest_tool

        config = {
            "instrument": "NIFTY 50",
            "timeframe": "5m",
            "from_date": "2026-01-01",
            "to_date": "2026-01-10",
        }
        engine_result = {
            "instrument": "NIFTY 50",
            "timeframe": "5m",
            "requested_from_date": "2026-01-01",
            "requested_to_date": "2026-01-10",
            "total_trades": 0,
            "net_pnl": 0,
            "candle_archives": {"underlying": "a" * 64, "derivatives": []},
        }

        async with self.session_factory() as session:
            session.add(StrategyVersion(
                id="version-baseline",
                strategy_id="strategy-1",
                version_number=1,
                parent_version="ROOT",
                fingerprint="d" * 64,
                name="Baseline version",
                strategy_config=config,
                original_request={},
            ))
            await session.commit()
            with patch(
                "backend.app.ai.tools._run_backtest",
                new=AsyncMock(return_value=engine_result),
            ) as backtest:
                result = await run_optimizer_baseline_backtest_tool(
                    {"strategy_version_id": "version-baseline"},
                    session,
                    "conversation",
                )
            backtest.assert_awaited_once_with(config)
            job = await session.get(AIResearchJob, result["job_id"])

        self.assertEqual(result["strategy_version_id"], "version-baseline")
        self.assertTrue(result["archive_references_persisted"])
        self.assertEqual(job.request["purpose"], "optimizer_baseline")
        self.assertEqual(
            job.request["strategy_version_fingerprint"],
            "d" * 64,
        )
        self.assertEqual(
            job.result["candle_archives"]["underlying"],
            "a" * 64,
        )

    async def test_cancelled_backtest_persists_status_and_progress(self):
        started = asyncio.Event()
        updates = []

        async def report(update):
            updates.append(update)
            if update["status"] == "running":
                started.set()

        async def wait_for_cancel(_config):
            await asyncio.Event().wait()

        async with self.session_factory() as session:
            with patch("backend.app.ai.tools._run_backtest", side_effect=wait_for_cancel):
                task = asyncio.create_task(run_strategy_backtest_tool(
                    {"config": {"instrument": "NIFTY 50"}},
                    session,
                    "conversation",
                    report,
                ))
                await started.wait()
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

            job = (await session.execute(
                select(AIResearchJob).where(AIResearchJob.conversation_id == "conversation")
            )).scalar_one()
            self.assertEqual(job.status, "cancelled")
            self.assertEqual([update["status"] for update in updates], ["running", "cancelled"])

    async def test_failed_backtest_persists_error_status(self):
        async with self.session_factory() as session:
            with patch(
                "backend.app.ai.tools._run_backtest",
                new=AsyncMock(side_effect=RuntimeError("historical data unavailable")),
            ):
                with self.assertRaisesRegex(RuntimeError, "historical data unavailable"):
                    await run_strategy_backtest_tool(
                        {"config": {"instrument": "NIFTY 50"}},
                        session,
                        "conversation",
                    )
            await session.commit()
            job = (await session.execute(
                select(AIResearchJob).where(AIResearchJob.conversation_id == "conversation")
            )).scalar_one()
            self.assertEqual(job.status, "failed")
            self.assertEqual(job.error, "historical data unavailable")


if __name__ == "__main__":
    unittest.main()
