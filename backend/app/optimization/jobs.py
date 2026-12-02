"""Durable optimization-job execution and restart recovery."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import zlib
from collections import deque
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select

from backend.app.core.config import settings
from backend.app.core.db import AsyncSessionLocal
from backend.app.models import OptimizationJob, OptimizationTrial
from backend.app.optimization.runner import replay_variants

logger = logging.getLogger(__name__)

_active_jobs: dict[str, asyncio.Task] = {}
_pending_jobs: deque[str] = deque()
_shutting_down = False


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def enqueue_optimization_job(job_id: str) -> None:
    if _shutting_down or job_id in _active_jobs or job_id in _pending_jobs:
        return
    if len(_active_jobs) >= settings.OPTIMIZATION_MAX_CONCURRENT_JOBS:
        _pending_jobs.append(job_id)
        return
    _start_job(job_id)


def _start_job(job_id: str) -> None:
    task = asyncio.create_task(
        _execute_and_schedule(job_id),
        name=f"stocklab-optimization-{job_id}",
    )
    _active_jobs[job_id] = task


def _start_pending_jobs() -> None:
    while (
        _pending_jobs
        and len(_active_jobs) < settings.OPTIMIZATION_MAX_CONCURRENT_JOBS
        and not _shutting_down
    ):
        _start_job(_pending_jobs.popleft())


async def _execute_and_schedule(job_id: str) -> None:
    try:
        await process_optimization_job(job_id)
    finally:
        _active_jobs.pop(job_id, None)
        _start_pending_jobs()


def cancel_optimization_job(job_id: str) -> None:
    try:
        _pending_jobs.remove(job_id)
    except ValueError:
        pass
    task = _active_jobs.get(job_id)
    if task is not None and not task.done():
        task.cancel()


async def resume_queued_optimization_jobs() -> None:
    global _shutting_down
    _shutting_down = False
    async with AsyncSessionLocal() as db:
        jobs = (
            await db.execute(
                select(OptimizationJob).where(
                    OptimizationJob.status.in_(("queued", "running"))
                )
            )
        ).scalars().all()
        for job in jobs:
            if job.status == "running":
                job.status = "queued"
                job.error = None
                job.updated_at = _utc_now()
        if jobs:
            await db.commit()
        job_ids = [job.id for job in jobs]
    for job_id in job_ids:
        enqueue_optimization_job(job_id)


async def stop_optimization_jobs() -> None:
    global _shutting_down
    _shutting_down = True
    tasks = list(_active_jobs.values())
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    _active_jobs.clear()
    _pending_jobs.clear()


async def _set_job_error(job_id: str, error: str) -> None:
    async with AsyncSessionLocal() as db:
        job = await db.get(OptimizationJob, job_id)
        if job is None or job.status == "cancelled":
            return
        job.status = "failed"
        job.error = error
        job.completed_at = _utc_now()
        job.updated_at = job.completed_at
        await db.commit()


async def process_optimization_job(job_id: str) -> None:
    from backend.app.api.optimization import (
        OptimizationJobRequest,
        _has_derivative_legs,
        _preflight,
        _archive_coverage_inventory,
    )
    from backend.app.market_data.upstox_derivatives import (
        HistoricalMarketDataError,
        UpstoxDerivativesData,
    )
    from backend.app.optimization.runner import OptimizationRuntimeLimitError
    from backend.app.optimization.splits import (
        build_session_split_plan,
        normalize_split_config,
        observed_sessions,
        segment_evidence,
        select_session_frame,
    )
    from backend.app.optimization.selection import (
        assess_candidates,
        normalize_objectives,
        select_finalists,
    )
    from backend.app.optimization.robustness import evaluate_window_finalists

    job_started_at = time.perf_counter()
    async with AsyncSessionLocal() as db:
        job = await db.get(OptimizationJob, job_id)
        if job is None or job.status not in {"queued", "running"}:
            return
        job.status = "running"
        job.started_at = job.started_at or _utc_now()
        job.updated_at = _utc_now()
        job.error = None
        request_payload = dict(job.request)
        limits = dict(job.limits)
        await db.commit()

    providers: dict[str, Any] = {}
    try:
        request = OptimizationJobRequest.model_validate(request_payload)
        (
            variants,
            candles_by_timeframe,
            archive_context,
            data_fingerprint,
            _runtime_estimate,
            memory_estimate,
        ) = await asyncio.to_thread(_preflight, request)
        remaining_runtime = (
            float(limits["max_runtime_seconds"])
            - (time.perf_counter() - job_started_at)
        )
        if remaining_runtime <= 0:
            raise OptimizationRuntimeLimitError(
                "The optimization job reached its configured runtime limit during preflight."
            )
        if memory_estimate > float(limits["max_memory_mib"]):
            raise MemoryError(
                f"Estimated memory {memory_estimate:.1f} MiB exceeds the job limit "
                f"of {limits['max_memory_mib']} MiB."
            )
        archive_cache = archive_context.get("archive_cache")
        if archive_cache is not None:
            archive_cache.set_max_memory_bytes(
                min(
                    archive_cache.max_memory_bytes,
                    int(limits["max_memory_mib"]) * 1024 * 1024 // 4,
                )
            )
        coverage_inventory = await _archive_coverage_inventory(
            candles_by_timeframe,
            archive_context,
        )

        split_config = normalize_split_config(request.split_config)
        base_config = archive_context["base_strategy"]
        base_timeframe = str(base_config["timeframe"])
        split_plan = build_session_split_plan(
            candles_by_timeframe[base_timeframe],
            split_config,
        )
        segment_definitions = split_plan["segments"]
        segment_names = [segment["name"] for segment in segment_definitions]
        segment_frames = {
            segment["name"]: {
                timeframe: select_session_frame(frame, segment["sessions"])
                for timeframe, frame in candles_by_timeframe.items()
            }
            for segment in segment_definitions
        }
        async with AsyncSessionLocal() as db:
            job = await db.get(OptimizationJob, job_id)
            if job is not None:
                previous_split_config = dict(job.split_config)
                previous_segments = previous_split_config.get("segments")
                if (
                    previous_segments is not None
                    and previous_segments != segment_definitions
                ):
                    raise ValueError(
                        "The stored trading-session split plan changed; "
                        "the persisted optimization job cannot be resumed safely."
                    )
                job.split_config = {
                    **previous_split_config,
                    **split_config,
                    "observed_sessions": split_plan["observed_sessions"],
                    "segments": segment_definitions,
                    "archive_coverage": coverage_inventory,
                    "data_fingerprint": data_fingerprint,
                }
                await db.commit()
            existing_trials = (
                await db.execute(
                    select(OptimizationTrial).where(
                        OptimizationTrial.job_id == job_id
                    )
                )
            ).scalars().all()
        completed_ids = {
            trial.variant_id
            for trial in existing_trials
            if trial.status in {"completed", "rejected"}
        }
        pending_variants = [
            item for item in variants if item["variant_id"] not in completed_ids
        ]

        for timeframe in {
            str(item["strategy_config"]["timeframe"])
            for item in pending_variants
            if _has_derivative_legs(item["strategy_config"])
        }:
            timeframe_references = [
                item
                for item in archive_context["derivative_references"]
                if item["timeframe"] == timeframe
            ]
            if not timeframe_references:
                raise HistoricalMarketDataError(
                    f"No archived contract candles were supplied for timeframe '{timeframe}'."
                )
            providers[timeframe] = UpstoxDerivativesData(
                access_token="",
                symbol=str(base_config["instrument"]),
                from_date=str(base_config["from_date"]),
                to_date=str(base_config["to_date"]),
                timeframe=timeframe,
                metadata_snapshot=archive_context["metadata_snapshot"],
                strategy_schema_version=int(base_config["schema_version"]),
                candle_archives=timeframe_references,
                archive_cache=archive_cache,
            )

        if not pending_variants:
            async with AsyncSessionLocal() as db:
                job = await db.get(OptimizationJob, job_id)
                if job is not None and job.status == "running":
                    job.status = "completed"
                    job.completed_trials = job.total_trials
                    job.completed_at = _utc_now()
                    job.updated_at = job.completed_at
                    await db.commit()
            return

        async def persist_segment(
            item: dict[str, Any],
            segment: dict[str, Any],
            *,
            result: dict[str, Any] | None,
            executed: bool,
            rejection_reason: str | None = None,
            not_run_reason: str | None = None,
        ) -> None:
            result = result or {}
            metrics = {
                key: value
                for key, value in result.items()
                if isinstance(value, (int, float)) and not isinstance(value, bool)
            }
            segment_name = str(segment["name"])
            status = str(item.get("status", "completed"))
            timeframe = str(item["strategy_config"]["timeframe"])
            frame = segment_frames[segment_name][timeframe]
            session_count = len(observed_sessions(frame))
            trade_count = len(result.get("trades", []))
            segment_record = {
                "status": (
                    "REJECTED"
                    if status == "rejected"
                    else "COMPLETED"
                    if executed
                    else "NOT_RUN"
                ),
                "metrics": metrics if executed else None,
                "evidence": segment_evidence(
                    session_count,
                    trade_count,
                    split_config,
                    executed=executed,
                    not_run_reason=(
                        rejection_reason
                        or item.get("rejection_reason")
                        or not_run_reason
                    ),
                ),
                "reason": (
                    rejection_reason
                    or item.get("rejection_reason")
                    or not_run_reason
                ),
            }
            segment_provenance = {
                "price_provenance": result.get("price_provenance"),
                "fill_price_provenance": result.get("fill_price_provenance"),
                "transaction_costs_provenance": result.get(
                    "transaction_costs_provenance"
                ),
                "slippage_provenance": result.get("slippage_provenance"),
                "transaction_cost_profile": result.get("transaction_cost_profile"),
            }
            config_json = json.dumps(
                item["strategy_config"],
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
            async with AsyncSessionLocal() as db:
                trial = await db.get(
                    OptimizationTrial,
                    (job_id, str(item["variant_id"])),
                )
                metrics_by_segment = (
                    dict(trial.metrics_by_segment) if trial is not None else {}
                )
                if segment_name in metrics_by_segment:
                    return
                metrics_by_segment[segment_name] = segment_record
                trade_segments: dict[str, Any] = {}
                previous_provenance: dict[str, Any] = {}
                if trial is not None:
                    trade_segments = json.loads(
                        zlib.decompress(trial.compressed_trades)
                    )
                    previous_provenance = dict(trial.provenance_summary)
                if executed:
                    trade_segments[segment_name] = result.get("trades", [])
                provenance_segments = dict(
                    previous_provenance.get("segments", {})
                )
                provenance_segments[segment_name] = segment_provenance
                trial_status = (
                    "rejected"
                    if status == "rejected"
                    or (trial is not None and trial.status == "rejected")
                    else "running"
                )
                if (
                    trial_status == "running"
                    and all(name in metrics_by_segment for name in segment_names)
                ):
                    trial_status = "completed"
                trial_rejection_reason = (
                    rejection_reason
                    or item.get("rejection_reason")
                    or (trial.rejection_reason if trial is not None else None)
                )
                provenance_summary = {
                    **previous_provenance,
                    **(segment_provenance if executed else {}),
                    "segments": provenance_segments,
                    "data_fingerprint": data_fingerprint,
                    "metadata_snapshot_hash": request.market_data_snapshot_hash,
                    "rejection_reason": trial_rejection_reason,
                }
                trades_json = json.dumps(
                    trade_segments,
                    sort_keys=True,
                    separators=(",", ":"),
                    default=str,
                ).encode("utf-8")
                if trial is None:
                    trial = OptimizationTrial(
                        job_id=job_id,
                        variant_id=str(item["variant_id"]),
                        fingerprint=str(item["fingerprint"]),
                        status=trial_status,
                        overrides=item["overrides"],
                        metrics_by_segment=metrics_by_segment,
                        cost_basis=str(result.get("cost_basis", "UNCONFIGURED")),
                        provenance_summary=provenance_summary,
                        data_fingerprint=data_fingerprint,
                        snapshot_fingerprint=request.market_data_snapshot_hash,
                        duration_seconds=float(item.get("duration_seconds", 0.0)),
                        rejection_reason=trial_rejection_reason,
                        compressed_strategy_config=zlib.compress(config_json),
                        compressed_trades=zlib.compress(trades_json),
                        completed_at=(
                            _utc_now()
                            if trial_status in {"completed", "rejected"}
                            else None
                        ),
                    )
                    db.add(trial)
                else:
                    trial.status = trial_status
                    trial.metrics_by_segment = metrics_by_segment
                    trial.provenance_summary = provenance_summary
                    trial.cost_basis = str(
                        result.get("cost_basis", trial.cost_basis)
                    )
                    trial.data_fingerprint = data_fingerprint
                    trial.snapshot_fingerprint = request.market_data_snapshot_hash
                    trial.duration_seconds += float(
                        item.get("duration_seconds", 0.0)
                    )
                    trial.rejection_reason = trial_rejection_reason
                    trial.compressed_trades = zlib.compress(trades_json)
                    trial.completed_at = (
                        _utc_now()
                        if trial_status in {"completed", "rejected"}
                        else None
                    )
                await db.flush()
                job = await db.get(OptimizationJob, job_id)
                if job is not None and job.status == "running":
                    count = await db.scalar(
                        select(func.count())
                        .select_from(OptimizationTrial)
                        .where(
                            OptimizationTrial.job_id == job_id,
                            OptimizationTrial.status.in_(("completed", "rejected")),
                        )
                    )
                    job.completed_trials = int(count or 0)
                    job.updated_at = _utc_now()
                await db.commit()

        objectives = normalize_objectives(request.objectives)

        async def run_segment(
            segment: dict[str, Any],
            *,
            finalist_ids: set[str] | None = None,
        ) -> None:
            segment_name = str(segment["name"])
            async with AsyncSessionLocal() as db:
                rows = (
                    await db.execute(
                        select(OptimizationTrial).where(
                            OptimizationTrial.job_id == job_id
                        )
                    )
                ).scalars().all()
            rows_by_id = {row.variant_id: row for row in rows}
            segment_variants = [
                item
                for item in pending_variants
                if (
                    item["variant_id"] not in rows_by_id
                    or (
                        rows_by_id[item["variant_id"]].status == "running"
                        and segment_name
                        not in rows_by_id[item["variant_id"]].metrics_by_segment
                    )
                )
            ]
            runnable_variants = []
            segment_candles = segment_frames[segment_name]
            for item in segment_variants:
                variant_id = str(item["variant_id"])
                if finalist_ids is not None and variant_id not in finalist_ids:
                    await persist_segment(
                        item,
                        segment,
                        result=None,
                        executed=False,
                        not_run_reason=(
                            "Test data was withheld because this variant was not "
                            "selected as a finalist using train/validation only."
                        ),
                    )
                    continue
                timeframe = str(item["strategy_config"]["timeframe"])
                frame = segment_candles.get(timeframe)
                if frame is None or frame.empty:
                    await persist_segment(
                        item,
                        segment,
                        result=None,
                        executed=False,
                        not_run_reason=(
                            f"No archived {timeframe} candles exist in this segment."
                        ),
                    )
                else:
                    runnable_variants.append(item)
            if not runnable_variants:
                return
            remaining_runtime = (
                float(limits["max_runtime_seconds"])
                - (time.perf_counter() - job_started_at)
            )
            if remaining_runtime <= 0:
                raise OptimizationRuntimeLimitError(
                    "The optimization job reached its configured runtime limit."
                )

            async def persist_segment_result(item: dict[str, Any]) -> None:
                await persist_segment(
                    item,
                    segment,
                    result=item.get("result"),
                    executed=item.get("status") != "rejected",
                    rejection_reason=item.get("rejection_reason"),
                )

            await replay_variants(
                request.space,
                candles_by_timeframe=segment_candles,
                derivative_data_by_timeframe=providers,
                variant_records=runnable_variants,
                result_callback=persist_segment_result,
                retain_results=False,
                continue_on_variant_error=True,
                runtime_cap_seconds=remaining_runtime,
                memory_cap_mib=int(limits["max_memory_mib"]),
            )

        if split_plan["mode"] == "chronological":
            window_groups = [("chronological", segment_definitions)]
        else:
            grouped_segments: dict[str, list[dict[str, Any]]] = {}
            for segment in segment_definitions:
                window_name = str(segment["name"]).rsplit("_", 1)[0]
                grouped_segments.setdefault(window_name, []).append(segment)
            window_groups = list(grouped_segments.items())

        for window_name, window_segments in window_groups:
            train_validation_segments = [
                segment
                for segment in window_segments
                if not str(segment["name"]).endswith("_test")
                and str(segment["name"]) != "test"
            ]
            test_segments = [
                segment
                for segment in window_segments
                if str(segment["name"]).endswith("_test")
                or str(segment["name"]) == "test"
            ]
            for segment in train_validation_segments:
                await run_segment(segment)

            selection_key = (
                "selection"
                if window_name == "chronological"
                else f"selection_{window_name}"
            )
            async with AsyncSessionLocal() as db:
                job = await db.get(OptimizationJob, job_id)
                stored_selections = dict(
                    (job.split_config or {}).get("selections", {})
                ) if job is not None else {}
                selection_record = stored_selections.get(window_name)
                rows = (
                    await db.execute(
                        select(OptimizationTrial).where(
                            OptimizationTrial.job_id == job_id
                        )
                    )
                ).scalars().all()
            source_segment_names = [
                str(segment["name"]) for segment in train_validation_segments
            ]
            if selection_record is None:
                trial_inputs = [
                    {
                        "variant_id": row.variant_id,
                        "metrics_by_segment": row.metrics_by_segment,
                    }
                    for row in rows
                    if row.status != "rejected"
                ]
                selection = select_finalists(
                    trial_inputs,
                    objectives=objectives,
                    finalist_count=int(split_config["finalist_count"]),
                    training_validation_segments=source_segment_names,
                )
                selection_record = {
                    **selection,
                    "objectives": objectives,
                    "source_segments": source_segment_names,
                    "total_variants_tried": len(variants),
                    "frozen_at": _utc_now().isoformat(),
                }
                ranked_by_id = {
                    item["variant_id"]: (rank, item)
                    for rank, item in enumerate(
                        selection["ranked_trials"],
                        start=1,
                    )
                }
                selected_ids = set(selection["selected_ids"])
                async with AsyncSessionLocal() as db:
                    for row in rows:
                        metrics_by_segment = dict(row.metrics_by_segment)
                        rank_and_score = ranked_by_id.get(row.variant_id)
                        metrics_by_segment[selection_key] = {
                            "selected_finalist": row.variant_id in selected_ids,
                            "rank": (
                                rank_and_score[0]
                                if rank_and_score is not None
                                else None
                            ),
                            "score": (
                                rank_and_score[1]["score"]
                                if rank_and_score is not None
                                else None
                            ),
                            "objective_values": (
                                rank_and_score[1]["objective_values"]
                                if rank_and_score is not None
                                else {}
                            ),
                            "source_segments": source_segment_names,
                            "total_variants_tried": len(variants),
                        }
                        row.metrics_by_segment = metrics_by_segment
                    job = await db.get(OptimizationJob, job_id)
                    if job is not None:
                        current_split_config = dict(job.split_config or {})
                        current_selections = dict(
                            current_split_config.get("selections", {})
                        )
                        current_selections[window_name] = selection_record
                        current_split_config["selections"] = current_selections
                        current_split_config["selection_frozen"] = True
                        job.split_config = current_split_config
                        await db.commit()
            selected_ids = set(selection_record["selected_ids"])

            for segment in test_segments:
                segment_name = str(segment["name"])
                has_finalist_data = any(
                    not segment_frames[segment_name][
                        str(item["strategy_config"]["timeframe"])
                    ].empty
                    for item in pending_variants
                    if str(item["variant_id"]) in selected_ids
                )
                if selected_ids and has_finalist_data:
                    async with AsyncSessionLocal() as db:
                        job = await db.get(OptimizationJob, job_id)
                        if job is not None:
                            current_split_config = dict(job.split_config or {})
                            evaluations = list(
                                current_split_config.get("test_evaluations", [])
                            )
                            if not any(
                                item.get("segment") == segment_name
                                for item in evaluations
                            ):
                                evaluations.append({
                                    "window": window_name,
                                    "segment": segment_name,
                                    "candidate_ids": sorted(selected_ids),
                                    "status": "started",
                                    "touched": True,
                                    "started_at": _utc_now().isoformat(),
                                })
                            current_split_config["test_evaluations"] = evaluations
                            current_split_config["test_touched"] = True
                            job.split_config = current_split_config
                            await db.commit()
                await run_segment(segment, finalist_ids=selected_ids)
                if selected_ids and has_finalist_data:
                    async with AsyncSessionLocal() as db:
                        job = await db.get(OptimizationJob, job_id)
                        if job is not None:
                            current_split_config = dict(job.split_config or {})
                            evaluations = list(
                                current_split_config.get("test_evaluations", [])
                            )
                            for evaluation in evaluations:
                                if evaluation.get("segment") == segment_name:
                                    evaluation["status"] = "completed"
                                    evaluation["completed_at"] = _utc_now().isoformat()
                            current_split_config["test_evaluations"] = evaluations
                            job.split_config = current_split_config
                            await db.commit()
            await evaluate_window_finalists(
                session_factory=AsyncSessionLocal,
                job_id=job_id,
                window_name=window_name,
                selected_ids=selected_ids,
                variants=variants,
                dimensions=list(request.space.dimensions),
                validation_segments=[
                    segment
                    for segment in train_validation_segments
                    if "validation" in str(segment["name"])
                ],
                segment_frames=segment_frames,
                derivative_data_by_timeframe=providers,
                available_timeframes=set(candles_by_timeframe),
                min_trade_count=int(split_config["min_trades_per_segment"]),
                total_variants_tried=len(variants),
                job_started_at=job_started_at,
                max_runtime_seconds=float(limits["max_runtime_seconds"]),
                max_memory_mib=int(limits["max_memory_mib"]),
            )
            async with AsyncSessionLocal() as db:
                finalist_rows = (
                    await db.execute(
                        select(OptimizationTrial).where(
                            OptimizationTrial.job_id == job_id,
                            OptimizationTrial.variant_id.in_(
                                sorted(selected_ids) or [""]
                            ),
                        )
                    )
                ).scalars().all()
                assessments = assess_candidates(
                    [
                        {
                            "variant_id": row.variant_id,
                            "metrics_by_segment": row.metrics_by_segment,
                            "strategy_config": json.loads(
                                zlib.decompress(row.compressed_strategy_config)
                            ),
                        }
                        for row in finalist_rows
                    ],
                    finalist_ids=selected_ids,
                    train_validation_segments=[
                        str(segment["name"])
                        for segment in train_validation_segments
                    ],
                    minimum_sessions=int(
                        split_config["min_sessions_per_segment"]
                    ),
                    minimum_trades=int(
                        split_config["min_trades_per_segment"]
                    ),
                )
                for row in finalist_rows:
                    metrics_by_segment = dict(row.metrics_by_segment)
                    candidate_assessments = dict(
                        metrics_by_segment.get("candidate_assessments", {})
                    )
                    candidate_assessments[window_name] = assessments["candidates"].get(
                        row.variant_id,
                        {
                            "status": "INSUFFICIENT_EVIDENCE",
                            "reasons": ["Candidate assessment was unavailable."],
                            "test_segment_used": False,
                        },
                    )
                    metrics_by_segment["candidate_assessments"] = (
                        candidate_assessments
                    )
                    row.metrics_by_segment = metrics_by_segment
                job = await db.get(OptimizationJob, job_id)
                if job is not None:
                    current_split_config = dict(job.split_config or {})
                    pareto_frontiers = dict(
                        current_split_config.get("pareto_frontiers", {})
                    )
                    pareto_frontiers[window_name] = {
                        "metrics": assessments["pareto_metrics"],
                        "frontier": assessments["pareto_frontier"],
                        "source_segments": [
                            str(segment["name"])
                            for segment in train_validation_segments
                        ],
                        "test_segment_used": False,
                    }
                    current_split_config["pareto_frontiers"] = pareto_frontiers
                    if archive_cache is not None:
                        current_split_config["archive_cache"] = archive_cache.stats
                    job.split_config = current_split_config
                await db.commit()
        async with AsyncSessionLocal() as db:
            job = await db.get(OptimizationJob, job_id)
            if job is not None and job.status == "running":
                count = await db.scalar(
                    select(func.count())
                    .select_from(OptimizationTrial)
                    .where(
                        OptimizationTrial.job_id == job_id,
                        OptimizationTrial.status.in_(("completed", "rejected")),
                    )
                )
                job.completed_trials = int(count or 0)
                job.status = (
                    "completed"
                    if job.completed_trials >= job.total_trials
                    else "failed"
                )
                job.error = (
                    None
                    if job.status == "completed"
                    else "The worker ended before every trial was persisted."
                )
                job.completed_at = _utc_now()
                job.updated_at = job.completed_at
                await db.commit()
    except asyncio.CancelledError:
        async with AsyncSessionLocal() as db:
            job = await db.get(OptimizationJob, job_id)
            if job is not None and job.status != "cancelled":
                job.status = "queued" if _shutting_down else "cancelled"
                job.error = (
                    None
                    if _shutting_down
                    else "The optimization job was cancelled."
                )
                job.updated_at = _utc_now()
                if not _shutting_down:
                    job.completed_at = job.updated_at
                await db.commit()
        raise
    except (MemoryError, OptimizationRuntimeLimitError, HistoricalMarketDataError) as exc:
        await _set_job_error(job_id, str(exc))
    except Exception as exc:
        logger.exception("Optimization job %s failed.", job_id)
        await _set_job_error(job_id, f"{type(exc).__name__}: {exc}")
    finally:
        for provider in providers.values():
            await provider.close()
