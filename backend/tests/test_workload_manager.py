import asyncio
import os

from backend.app.core.workers import WorkPriority, WorkloadManager


def _process_id():
    return os.getpid()


def test_analytics_cpu_tasks_run_in_a_separate_bounded_process():
    async def verify():
        manager = WorkloadManager()
        try:
            worker_pid = await manager.run_cpu(
                _process_id,
                priority=WorkPriority.LOW,
            )
            assert worker_pid != os.getpid()
            assert manager.status()["analytics_queue_capacity"] > 0
        finally:
            await manager.stop()

    asyncio.run(verify())


def test_workload_manager_restarts_after_its_event_loop_closes():
    manager = WorkloadManager()
    try:
        first_result = asyncio.run(manager.run_io(lambda: 1))
        second_result = asyncio.run(manager.run_io(lambda: 2))
        assert (first_result, second_result) == (1, 2)
    finally:
        asyncio.run(manager.stop())
