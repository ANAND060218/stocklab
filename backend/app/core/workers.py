from __future__ import annotations

import asyncio
import contextvars
import itertools
import multiprocessing
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from enum import IntEnum
from functools import partial
from typing import Any, Callable

from backend.app.core.config import settings
from backend.app.core.performance import performance_metrics


class WorkPriority(IntEnum):
    CRITICAL = 0
    HIGH = 1
    NORMAL = 2
    LOW = 3
    LOWEST = 4


current_work_priority: contextvars.ContextVar[WorkPriority] = contextvars.ContextVar(
    "stocklab_work_priority", default=WorkPriority.LOW
)


class WorkQueueFull(RuntimeError):
    """Raised when a bounded worker queue cannot accept more work."""


class WorkloadManager:
    """Separate live CPU work from bounded analytics and blocking I/O pools."""

    def __init__(self) -> None:
        self._live_executor: ProcessPoolExecutor | None = None
        self._analytics_executor: ProcessPoolExecutor | None = None
        self._io_executor: ThreadPoolExecutor | None = None
        self._analytics_queue: asyncio.PriorityQueue | None = None
        self._analytics_workers: list[asyncio.Task] = []
        self._live_semaphore: asyncio.Semaphore | None = None
        self._io_semaphore: asyncio.Semaphore | None = None
        self._io_pending = 0
        self._io_queue_peak = 0
        self._analytics_active_by_priority: dict[int, int] = {}
        self._live_active = 0
        self._queue_sequence = itertools.count()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._started = False

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        if self._started and self._loop is loop:
            return
        if self._started:
            await self._stop_previous_loop()
        process_context = multiprocessing.get_context("spawn")
        live_workers = min(2, max(1, settings.CPU_WORKERS - 1))
        analytics_workers = max(1, settings.CPU_WORKERS - live_workers)
        self._live_executor = ProcessPoolExecutor(
            max_workers=live_workers, mp_context=process_context
        )
        self._analytics_executor = ProcessPoolExecutor(
            max_workers=analytics_workers, mp_context=process_context
        )
        self._io_executor = ThreadPoolExecutor(
            max_workers=settings.IO_WORKERS,
            thread_name_prefix="stocklab-io",
        )
        self._analytics_queue = asyncio.PriorityQueue(
            maxsize=settings.WORKER_QUEUE_CAPACITY
        )
        self._live_semaphore = asyncio.Semaphore(live_workers)
        self._io_semaphore = asyncio.Semaphore(settings.IO_WORKERS)
        self._analytics_workers = [
            asyncio.create_task(
                self._analytics_worker(index),
                name=f"stocklab-analytics-worker-{index}",
            )
            for index in range(analytics_workers)
        ]
        self._loop = loop
        self._started = True

    async def run_cpu(
        self,
        function: Callable[..., Any],
        *args: Any,
        priority: WorkPriority | None = None,
    ) -> Any:
        await self.start()
        selected_priority = (
            priority if priority is not None else current_work_priority.get()
        )
        if selected_priority <= WorkPriority.HIGH:
            if self._live_executor is None or self._live_semaphore is None:
                raise RuntimeError("The live CPU worker pool is not initialized.")
            async with self._live_semaphore:
                self._live_active += 1
                performance_metrics.set_gauge("workers.live.active", self._live_active)
                performance_metrics.increment("workers.live.submitted")
                started = asyncio.get_running_loop().time()
                try:
                    result = await asyncio.get_running_loop().run_in_executor(
                        self._live_executor, partial(function, *args)
                    )
                except Exception:
                    performance_metrics.increment("workers.live.failures")
                    raise
                else:
                    performance_metrics.increment("workers.live.completed")
                    performance_metrics.record_latency(
                        "workers.live.execution",
                        (asyncio.get_running_loop().time() - started) * 1000,
                    )
                    return result
                finally:
                    self._live_active -= 1
                    performance_metrics.set_gauge("workers.live.active", self._live_active)

        if self._analytics_queue is None:
            raise RuntimeError("The analytics worker queue is not initialized.")
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        item = (
            int(selected_priority),
            next(self._queue_sequence),
            function,
            args,
            future,
            loop.time(),
        )
        try:
            self._analytics_queue.put_nowait(item)
        except asyncio.QueueFull as exc:
            performance_metrics.increment("workers.analytics.rejected")
            raise WorkQueueFull(
                "Historical analytics workers are busy; retry when a slot is available."
            ) from exc
        performance_metrics.increment("workers.analytics.submitted")
        try:
            return await future
        except asyncio.CancelledError:
            future.cancel()
            raise

    async def _analytics_worker(self, _worker_id: int) -> None:
        assert self._analytics_queue is not None
        assert self._analytics_executor is not None
        loop = asyncio.get_running_loop()
        while True:
            priority, _, function, args, future, enqueued_at = (
                await self._analytics_queue.get()
            )
            self._analytics_active_by_priority[priority] = (
                self._analytics_active_by_priority.get(priority, 0) + 1
            )
            performance_metrics.set_gauge(
                "workers.analytics.active", sum(self._analytics_active_by_priority.values())
            )
            performance_metrics.increment("workers.analytics.started")
            performance_metrics.record_latency(
                "workers.analytics.queue_wait",
                (loop.time() - enqueued_at) * 1000,
            )
            try:
                result = await loop.run_in_executor(
                    self._analytics_executor, partial(function, *args)
                )
            except asyncio.CancelledError:
                if not future.done():
                    future.cancel()
                raise
            except Exception as exc:
                performance_metrics.increment("workers.analytics.failures")
                if not future.done():
                    future.set_exception(exc)
            else:
                performance_metrics.increment("workers.analytics.completed")
                if not future.done():
                    future.set_result(result)
            finally:
                self._analytics_active_by_priority[priority] -= 1
                if self._analytics_active_by_priority[priority] == 0:
                    self._analytics_active_by_priority.pop(priority)
                performance_metrics.set_gauge(
                    "workers.analytics.active", sum(self._analytics_active_by_priority.values())
                )
                self._analytics_queue.task_done()

    async def run_io(
        self, function: Callable[..., Any], *args: Any, **kwargs: Any
    ) -> Any:
        await self.start()
        if self._io_executor is None or self._io_semaphore is None:
            raise RuntimeError("The blocking I/O worker pool is not initialized.")
        if self._io_pending >= settings.IO_QUEUE_CAPACITY:
            performance_metrics.increment("workers.io.rejected")
            raise WorkQueueFull("Blocking I/O workers are busy; retry shortly.")
        self._io_pending += 1
        self._io_queue_peak = max(self._io_queue_peak, self._io_pending)
        performance_metrics.set_gauge("workers.io.queued", self._io_pending)
        started = asyncio.get_running_loop().time()
        try:
            async with self._io_semaphore:
                result = await asyncio.get_running_loop().run_in_executor(
                    self._io_executor, partial(function, *args, **kwargs)
                )
            performance_metrics.increment("workers.io.completed")
            performance_metrics.record_latency(
                "workers.io.execution",
                (asyncio.get_running_loop().time() - started) * 1000,
            )
            return result
        except Exception:
            performance_metrics.increment("workers.io.failures")
            raise
        finally:
            self._io_pending -= 1
            performance_metrics.set_gauge("workers.io.queued", self._io_pending)

    def status(self) -> dict[str, Any]:
        queue = self._analytics_queue
        queued_by_priority: dict[int, int] = {}
        if queue is not None:
            for item in queue._queue:
                priority = item[0]
                queued_by_priority[priority] = queued_by_priority.get(priority, 0) + 1
        return {
            "live_workers": min(2, max(1, settings.CPU_WORKERS - 1))
            if self._live_executor
            else 0,
            "live_active": self._live_active,
            "analytics_workers": max(1, settings.CPU_WORKERS - min(2, max(1, settings.CPU_WORKERS - 1))),
            "analytics_active": sum(self._analytics_active_by_priority.values()),
            "analytics_queue_depth": queue.qsize() if queue else 0,
            "analytics_queue_capacity": settings.WORKER_QUEUE_CAPACITY,
            "active_backtests": self._analytics_active_by_priority.get(int(WorkPriority.LOW), 0),
            "queued_backtests": queued_by_priority.get(int(WorkPriority.LOW), 0),
            "active_optimizations": self._analytics_active_by_priority.get(int(WorkPriority.LOWEST), 0),
            "queued_optimizations": queued_by_priority.get(int(WorkPriority.LOWEST), 0),
            "io_workers": settings.IO_WORKERS,
            "io_pending": self._io_pending,
            "io_queue_peak": self._io_queue_peak,
            "counters": performance_metrics.snapshot()["counters"],
        }

    async def stop(self) -> None:
        if not self._started:
            return
        current_loop = asyncio.get_running_loop()
        current_loop_workers = []
        for worker in self._analytics_workers:
            # Tasks created by asyncio.run belong to the loop that asyncio.run
            # closes. They cannot be gathered from a later loop.
            if worker.get_loop() is current_loop:
                worker.cancel()
                current_loop_workers.append(worker)
        if current_loop_workers:
            await asyncio.gather(*current_loop_workers, return_exceptions=True)
        self._analytics_workers.clear()
        executors = (
            self._live_executor,
            self._analytics_executor,
            self._io_executor,
        )
        self._live_executor = None
        self._analytics_executor = None
        self._io_executor = None
        self._analytics_queue = None
        self._live_semaphore = None
        self._io_semaphore = None
        self._loop = None
        self._started = False
        for executor in executors:
            if executor is not None:
                await asyncio.to_thread(
                    executor.shutdown, wait=True, cancel_futures=True
                )

    async def _stop_previous_loop(self) -> None:
        previous_loop = self._loop
        if previous_loop is not None and previous_loop.is_running():
            raise RuntimeError(
                "WorkloadManager cannot be shared by concurrently running event loops."
            )
        if any(not worker.done() for worker in self._analytics_workers):
            raise RuntimeError(
                "WorkloadManager has unfinished workers on a previous event loop."
            )
        executors = (
            self._live_executor,
            self._analytics_executor,
            self._io_executor,
        )
        self._live_executor = None
        self._analytics_executor = None
        self._io_executor = None
        self._analytics_workers.clear()
        self._analytics_queue = None
        self._live_semaphore = None
        self._io_semaphore = None
        self._loop = None
        self._started = False
        for executor in executors:
            if executor is not None:
                await asyncio.to_thread(
                    executor.shutdown, wait=True, cancel_futures=True
                )


workload_manager = WorkloadManager()


async def run_cpu_task(
    function: Callable[..., Any],
    *args: Any,
    priority: WorkPriority | None = None,
) -> Any:
    return await workload_manager.run_cpu(function, *args, priority=priority)


async def run_io_task(
    function: Callable[..., Any], *args: Any, **kwargs: Any
) -> Any:
    return await workload_manager.run_io(function, *args, **kwargs)
