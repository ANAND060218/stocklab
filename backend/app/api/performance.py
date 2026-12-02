from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from sqlalchemy import func, select

from backend.app.core.db import AsyncSessionLocal, engine
from backend.app.core.performance import performance_metrics
from backend.app.core.websocket import ws_manager
from backend.app.core.workers import workload_manager
from backend.app.execution.strategy_runtime import strategy_runtime
from backend.app.market_data.upstox_feed import upstox_market_feed
from backend.app.models import StrategyConfig, StrategyStatusEnum

router = APIRouter()


def _database_pool_status() -> dict[str, Any]:
    pool = engine.sync_engine.pool
    result: dict[str, Any] = {"type": type(pool).__name__}
    for name in ("size", "checkedout", "overflow"):
        getter = getattr(pool, name, None)
        if callable(getter):
            try:
                result[name] = getter()
            except (NotImplementedError, AttributeError):
                result[name] = None
    result["lock_wait_ms"] = None
    result["lock_wait_note"] = (
        "SQLite does not expose lock-wait duration through SQLAlchemy; "
        "lock waits are included in measured query latency."
    )
    return result


@router.get("")
async def performance_dashboard() -> dict[str, Any]:
    async with AsyncSessionLocal() as db:
        active_strategies = await db.scalar(
            select(func.count())
            .select_from(StrategyConfig)
            .where(StrategyConfig.status == StrategyStatusEnum.RUNNING)
        )

    metrics = performance_metrics.snapshot()
    worker_status = workload_manager.status()
    websocket_metrics = ws_manager.get_metrics()
    return {
        "process": {
            "cpu_percent": metrics["gauges"].get("process_cpu_percent"),
            "memory_bytes": metrics["gauges"].get("process_memory_bytes"),
        },
        "event_loop_lag_ms": metrics["latencies_ms"].get("event_loop_lag"),
        "active_strategies": int(active_strategies or 0),
        "strategy_evaluation_latency_ms": metrics["latencies_ms"].get(
            "strategy.evaluation"
        ),
        "tick_ingestion_latency_ms": metrics["latencies_ms"].get(
            "market.tick_processing"
        ),
        "websocket_delivery_latency_ms": metrics["latencies_ms"].get(
            "websocket.queue_wait"
        ),
        "websocket": websocket_metrics,
        "queue_depths": {
            "websocket_total": websocket_metrics["total_queue_depth"],
            "analytics": worker_status["analytics_queue_depth"],
            "io_pending": worker_status["io_pending"],
        },
        "backtests": {
            "active": worker_status["active_backtests"],
            "queued": worker_status["queued_backtests"],
        },
        "optimizations": {
            "active": worker_status["active_optimizations"],
            "queued": worker_status["queued_optimizations"],
        },
        "workers": worker_status,
        "database": {
            "query_latency_ms": metrics["latencies_ms"].get("database.query"),
            "pool": _database_pool_status(),
        },
        "market_feed": upstox_market_feed.get_status(),
        "runtime": strategy_runtime.get_status(),
        "counters": metrics["counters"],
    }
