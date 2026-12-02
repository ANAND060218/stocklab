"""In-process cancellation tracking and restart reconciliation for AI jobs."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from sqlalchemy import select

from backend.app.core.db import AsyncSessionLocal
from backend.app.models import AIResearchJob

_active_jobs: dict[str, asyncio.Task] = {}


def track_job(job_id: str, task: asyncio.Task, status: str) -> None:
    if status == "running":
        _active_jobs[job_id] = task
    elif status in {"completed", "failed", "cancelled", "interrupted"}:
        _active_jobs.pop(job_id, None)


def cancel_job(job_id: str) -> bool:
    task = _active_jobs.get(job_id)
    if task is None or task.done():
        return False
    task.cancel()
    return True


async def reconcile_interrupted_jobs() -> None:
    async with AsyncSessionLocal() as db:
        jobs = (
            await db.execute(
                select(AIResearchJob).where(AIResearchJob.status == "running")
            )
        ).scalars().all()
        for job in jobs:
            job.status = "interrupted"
            job.error = "The application restarted before this research job completed."
            job.completed_at = datetime.now(timezone.utc)
        if jobs:
            await db.commit()
