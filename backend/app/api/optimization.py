"""Backend-validated, archive-only bounded strategy-variant replay."""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
import zlib
from datetime import datetime, timezone
from typing import Any, Literal

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from algoverse_unified_engine import AlgoverseEngine
from backend.app.core.config import settings
from backend.app.core.db import get_db
from backend.app.market_data.candle_archives import (
    CandleArchiveError,
    CandleArchiveFrameCache,
    inspect_candle_archive,
    load_candle_archive,
)
from backend.app.market_data.live_candles import keep_completed_candles
from backend.app.market_data.metadata_snapshots import (
    MarketDataSnapshotError,
    load_market_data_snapshot,
)
from backend.app.market_data.upstox_derivatives import (
    UNDERLYING_KEYS,
    UPSTOX_CANDLE_INTERVALS,
    HistoricalMarketDataError,
    UpstoxDerivativesData,
)
from backend.app.models import (
    OptimizationBatch,
    OptimizationJob,
    OptimizationTrial,
    OptimizationVariantResult,
    AIApproval,
    StrategyConfig,
    StrategyVersion,
)
from backend.app.optimization.runner import replay_variants
from backend.app.optimization.splits import normalize_split_config
from backend.app.optimization.selection import normalize_objectives
from backend.app.optimization.variant_space import (
    VariantSpace,
    VariantSpaceError,
    capability_catalog,
    count_variants,
    generate_variants,
    generate_one_at_a_time_variants,
    generate_condition_ablation_variants,
    generate_sampled_variants,
)
from backend.app.strategies.canonical_schema import validate_canonical_strategy
from backend.app.strategies.canonical_schema import SUPPORTED_TIMEFRAMES

router = APIRouter()


class DerivativeArchiveReference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    archive_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    instrument_key: str = Field(min_length=1)
    timeframe: str
    from_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    to_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    columns: list[str]


class CandleArchiveReferences(BaseModel):
    model_config = ConfigDict(extra="forbid")

    underlying: str = Field(pattern=r"^[a-f0-9]{64}$")
    derivatives: list[DerivativeArchiveReference] = Field(
        default_factory=list,
        max_length=5000,
    )
    underlying_by_timeframe: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_timeframe_archives(self) -> "CandleArchiveReferences":
        for timeframe, archive_hash in self.underlying_by_timeframe.items():
            if timeframe not in SUPPORTED_TIMEFRAMES:
                raise ValueError(f"Unsupported underlying archive timeframe '{timeframe}'.")
            if not isinstance(archive_hash, str) or not re.fullmatch(
                r"[a-f0-9]{64}", archive_hash
            ):
                raise ValueError("Underlying archive references must be SHA-256 digests.")
        return self


class VariantSpaceValidationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    space: VariantSpace


class OptimizationBatchRequest(VariantSpaceValidationRequest):
    candle_archives: CandleArchiveReferences
    market_data_snapshot_hash: str | None = Field(
        default=None,
        pattern=r"^[a-f0-9]{64}$",
    )
    execution_mode: Literal[
        "full",
        "one_at_a_time",
        "seeded_sample",
        "condition_ablation",
    ] = "full"
    sample_count: int = Field(default=32, ge=1)
    sample_seed: int = 0


class OptimizationJobRequest(OptimizationBatchRequest):
    strategy_id: str | None = Field(default=None, min_length=1, max_length=100)
    objectives: dict[str, Any] = Field(default_factory=dict)
    split_config: dict[str, Any] = Field(default_factory=dict)
    max_trials: int | None = Field(default=None, ge=1)
    max_runtime_seconds: float | None = Field(default=None, gt=0)
    max_memory_mib: int | None = Field(default=None, ge=1)


class SaveOptimizationCandidateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=100)
    window_name: str | None = Field(default=None, min_length=1, max_length=100)


class SnapshotSavedStrategyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strategy_config_id: int = Field(ge=1)


def _http_error(status_code: int, detail: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail=detail)


def _canonical_date(config: dict[str, Any], key: str) -> str:
    value = config.get(key)
    if not isinstance(value, str) or len(value) != 10:
        raise _http_error(
            422,
            f"Archive replay requires an explicit canonical {key} in YYYY-MM-DD format.",
        )
    try:
        return pd.Timestamp(value).date().isoformat()
    except (TypeError, ValueError) as exc:
        raise _http_error(422, f"Canonical {key} is invalid.") from exc


def _has_derivative_legs(config: dict[str, Any]) -> bool:
    return any(
        str(leg.get("segment", "Option")).lower() in {"option", "futures", "future"}
        for case in config.get("cases", [])
        for leg in case.get("legs", [])
    )


def _preflight(
    request: OptimizationBatchRequest,
) -> tuple[list[dict[str, Any]], dict[str, pd.DataFrame], dict[str, Any], str, float, float]:
    try:
        counts = count_variants(request.space)
        if request.execution_mode == "full":
            if counts["cap_exceeded"]:
                raise VariantSpaceError(
                    f"Variant count {counts['variant_count']} exceeds the configured cap "
                    f"of {counts['max_variants']}; select one_at_a_time or seeded_sample."
                )
            variants = generate_variants(request.space)
        elif request.execution_mode == "one_at_a_time":
            variants = generate_one_at_a_time_variants(request.space)
        elif request.execution_mode == "condition_ablation":
            variants = generate_condition_ablation_variants(request.space)
        else:
            variants = generate_sampled_variants(
                request.space,
                sample_count=request.sample_count,
                seed=request.sample_seed,
            )
    except VariantSpaceError as exc:
        raise _http_error(422, str(exc)) from exc

    base_validation = validate_canonical_strategy(request.space.base_strategy)
    if not base_validation["execution_ready"]:
        raise _http_error(422, f"Base strategy is not execution-ready: {base_validation['issues']}")
    base = base_validation["normalized_config"]
    start_date = _canonical_date(base, "from_date")
    end_date = _canonical_date(base, "to_date")
    if start_date > end_date:
        raise _http_error(422, "Archive replay start date must not follow end date.")
    symbol = str(base.get("instrument", "")).upper()
    underlying_key = UNDERLYING_KEYS.get(symbol)
    if underlying_key is None:
        raise _http_error(
            422,
            f"Archive-only optimization is not configured for instrument '{symbol}'.",
        )
    base_timeframe = str(base.get("timeframe", ""))
    variant_timeframes = {
        str(item["strategy_config"]["timeframe"])
        for item in variants
    }
    variant_timeframes.add(base_timeframe)
    underlying_hashes: dict[str, str] = {}
    candles_by_timeframe: dict[str, pd.DataFrame] = {}
    archive_cache = CandleArchiveFrameCache(
        max_memory_bytes=settings.OPTIMIZATION_MEMORY_CAP_MB * 1024 * 1024
    )
    underlying_bytes = 0
    for timeframe in sorted(variant_timeframes):
        archive_hash = request.candle_archives.underlying_by_timeframe.get(
            timeframe
        )
        if archive_hash is None and timeframe == base_timeframe:
            archive_hash = request.candle_archives.underlying
        if archive_hash is None:
            raise _http_error(
                422,
                f"Base-timeframe variant '{timeframe}' requires a matching "
                "underlying archive in underlying_by_timeframe.",
            )
        try:
            candles, manifest = archive_cache.load(
                archive_hash,
                expected_timeframe=timeframe,
            )
            _, archive_bytes = inspect_candle_archive(archive_hash)
        except CandleArchiveError as exc:
            raise _http_error(
                422,
                f"Stored underlying replay failed for {timeframe}: {exc}",
            ) from exc
        if manifest.get("instrument_key") not in {underlying_key, symbol}:
            raise _http_error(
                422,
                "The verified underlying archive instrument does not match the "
                "canonical strategy instrument.",
            )
        if (
            str(manifest.get("from_date", "")) > start_date
            or str(manifest.get("to_date", "")) < end_date
        ):
            raise _http_error(
                422,
                f"The verified {timeframe} archive does not cover the requested "
                "backtest date range.",
            )
        if manifest.get("provider") != "upstox":
            raise _http_error(
                422,
                "Optimization replay requires Upstox candles; another provider's "
                "archive cannot be mixed with Upstox contract data.",
            )
        try:
            local_dates = candles.index.tz_convert("Asia/Kolkata").date
            candles = candles[
                (local_dates >= pd.Timestamp(start_date).date())
                & (local_dates <= pd.Timestamp(end_date).date())
            ]
            candles = keep_completed_candles(candles, timeframe)
        except ValueError as exc:
            raise _http_error(422, str(exc)) from exc
        if candles.empty:
            raise _http_error(
                422,
                f"The verified {timeframe} archive has no completed candles.",
            )
        candles_by_timeframe[timeframe] = candles
        underlying_hashes[timeframe] = archive_hash
        underlying_bytes += archive_bytes

    derivative_references = [
        item.model_dump(mode="json")
        for item in request.candle_archives.derivatives
    ]
    metadata_snapshot = None
    has_derivatives = any(
        _has_derivative_legs(item["strategy_config"])
        for item in variants
    )
    if has_derivatives:
        if not request.market_data_snapshot_hash:
            raise _http_error(
                422,
                "Option/futures replay requires the matching market-data snapshot; "
                "provider access is disabled.",
            )
        try:
            metadata_snapshot = load_market_data_snapshot(
                request.market_data_snapshot_hash
            )
        except MarketDataSnapshotError as exc:
            raise _http_error(422, str(exc)) from exc
        if not derivative_references:
            raise _http_error(
                422,
                "Option/futures replay requires archived contract candles.",
            )
        for reference in derivative_references:
            try:
                manifest, _ = inspect_candle_archive(reference["archive_hash"])
            except CandleArchiveError as exc:
                raise _http_error(422, str(exc)) from exc
            for key in ("instrument_key", "timeframe", "from_date", "to_date", "columns"):
                if manifest.get(key) != reference.get(key):
                    raise _http_error(
                        422,
                        f"Derivative archive reference does not match its stored manifest ({key}).",
                    )
            if manifest.get("provider") != "upstox":
                raise _http_error(
                    422,
                    "Derivative replay requires Upstox contract candle archives.",
                )
            if reference["timeframe"] not in SUPPORTED_TIMEFRAMES:
                raise _http_error(
                    422,
                    "Derivative archive timeframe is not a supported candle interval.",
                )
    elif request.market_data_snapshot_hash or derivative_references:
        raise _http_error(
            422,
            "Market metadata and derivative archives are only accepted for strategies "
            "with option or futures legs.",
        )

    data_descriptor = {
        "underlying": underlying_hashes,
        "derivatives": sorted(
            item["archive_hash"] for item in derivative_references
        ),
        "metadata_snapshot": request.market_data_snapshot_hash,
    }
    data_fingerprint = hashlib.sha256(
        json.dumps(data_descriptor, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    estimated_runtime = (
        settings.OPTIMIZATION_BASELINE_SECONDS_PER_VARIANT
        * max(
            1.0,
            max(len(frame) for frame in candles_by_timeframe.values()) / 225.0,
        )
        * len(variants)
    )
    try:
        derivative_bytes = sum(
            inspect_candle_archive(item["archive_hash"])[1]
            for item in derivative_references
        )
    except CandleArchiveError as exc:
        raise _http_error(422, str(exc)) from exc
    archive_cache_budget_bytes = min(
        (underlying_bytes + derivative_bytes) * 8,
        settings.OPTIMIZATION_MEMORY_CAP_MB * 1024 * 1024 // 4,
    )
    archive_cache.set_max_memory_bytes(archive_cache_budget_bytes)
    loaded_underlying_bytes = sum(
        int(frame.memory_usage(index=True, deep=True).sum())
        for frame in candles_by_timeframe.values()
    )
    derivative_timeframes = {
        str(item["strategy_config"]["timeframe"])
        for item in variants
        if _has_derivative_legs(item["strategy_config"])
    }
    estimated_memory = (
        loaded_underlying_bytes * 4
        + underlying_bytes * 2
        + archive_cache_budget_bytes
        + settings.OPTIMIZATION_INDICATOR_CACHE_MB * 1024 * 1024
        + settings.OPTIMIZATION_SIGNAL_CACHE_MB * 1024 * 1024
        + (
            settings.OPTIMIZATION_PRICE_LOOKUP_CACHE_MB
            * 1024
            * 1024
            * len(derivative_timeframes)
        )
    ) / (1024 * 1024)
    if estimated_runtime > settings.OPTIMIZATION_RUNTIME_CAP_SECONDS:
        raise _http_error(
            413,
            f"Estimated runtime {estimated_runtime:.2f}s exceeds the configured "
            f"{settings.OPTIMIZATION_RUNTIME_CAP_SECONDS:.2f}s cap.",
        )
    if estimated_memory > settings.OPTIMIZATION_MEMORY_CAP_MB:
        raise _http_error(
            413,
            f"Estimated memory {estimated_memory:.1f} MiB exceeds the configured "
            f"{settings.OPTIMIZATION_MEMORY_CAP_MB} MiB cap.",
        )
    archive_context = {
        "metadata_snapshot": metadata_snapshot,
        "derivative_references": derivative_references,
        "data_descriptor": data_descriptor,
        "archive_cache": archive_cache,
        "base_strategy": validate_canonical_strategy(
            request.space.base_strategy
        )["normalized_config"],
        "underlying_hashes": underlying_hashes,
    }
    return (
        variants,
        candles_by_timeframe,
        archive_context,
        data_fingerprint,
        estimated_runtime,
        estimated_memory,
    )


def _session_gaps(
    index: pd.DatetimeIndex,
    expected_minutes: int | None,
) -> list[dict[str, Any]]:
    if expected_minutes is None or len(index) < 2:
        return []
    expected = pd.Timedelta(minutes=expected_minutes)
    gaps = []
    ordered = index.sort_values()
    for before, after in zip(ordered[:-1], ordered[1:]):
        if before.date() != after.date() or after - before <= expected:
            continue
        missing_intervals = max(
            0,
            int((after - before) // expected) - 1,
        )
        gaps.append({
            "after": before.isoformat(),
            "before": after.isoformat(),
            "gap_seconds": int((after - before).total_seconds()),
            "unobserved_intervals": missing_intervals,
        })
    return gaps


def _frame_coverage(
    frame: pd.DataFrame,
    timeframe: str,
    expected_minutes: int | None = None,
) -> dict[str, Any]:
    if expected_minutes is None:
        expected_minutes = {
            "1m": 1,
            "3m": 3,
            "5m": 5,
            "10m": 10,
            "15m": 15,
            "30m": 30,
            "1h": 60,
        }.get(timeframe)
    local_index = frame.index.tz_convert("Asia/Kolkata")
    sessions = sorted({item.isoformat() for item in local_index.date})
    return {
        "timeframe": timeframe,
        "candle_count": len(frame),
        "first_candle": local_index.min().isoformat(),
        "last_candle": local_index.max().isoformat(),
        "observed_session_count": len(sessions),
        "observed_sessions": sessions,
        "timestamp_gaps": _session_gaps(local_index, expected_minutes),
    }


async def _variant_coverage(
    variant: dict[str, Any],
    candles_by_timeframe: dict[str, pd.DataFrame],
    archive_context: dict[str, Any],
) -> dict[str, Any]:
    config = variant["strategy_config"]
    timeframe = str(config["timeframe"])
    provider = None
    try:
        if _has_derivative_legs(config):
            provider = UpstoxDerivativesData(
                access_token="",
                symbol=str(config["instrument"]),
                from_date=_canonical_date(config, "from_date"),
                to_date=_canonical_date(config, "to_date"),
                timeframe=timeframe,
                metadata_snapshot=archive_context["metadata_snapshot"],
                strategy_schema_version=int(config["schema_version"]),
                candle_archives=[
                    item
                    for item in archive_context["derivative_references"]
                    if item["timeframe"] == timeframe
                ],
                archive_cache=archive_context.get("archive_cache"),
            )
        result = await AlgoverseEngine(config).run(
            candles_by_timeframe[timeframe],
            derivative_data=provider,
        )
        if result.get("price_provenance") == "THEORETICAL":
            return {
                "variant_id": variant["variant_id"],
                "runnable": False,
                "reason": (
                    "The standard engine returned theoretical prices; archive-only "
                    "optimization requires actual historical prices."
                ),
            }
        return {
            "variant_id": variant["variant_id"],
            "runnable": True,
            "trade_count": int(result.get("total_trades", 0)),
        }
    except MemoryError as exc:
        raise _http_error(413, str(exc)) from exc
    except (HistoricalMarketDataError, ValueError, RuntimeError) as exc:
        return {
            "variant_id": variant["variant_id"],
            "runnable": False,
            "reason": str(exc),
        }
    finally:
        if provider is not None:
            await provider.close()


async def _archive_coverage_inventory(
    candles_by_timeframe: dict[str, pd.DataFrame],
    archive_context: dict[str, Any],
) -> dict[str, Any]:
    underlying = {
        timeframe: {
            "archive_hash": archive_context["underlying_hashes"][timeframe],
            **_frame_coverage(frame, timeframe),
        }
        for timeframe, frame in sorted(candles_by_timeframe.items())
    }
    derivatives = []
    for reference in archive_context["derivative_references"]:
        item = {
            key: reference[key]
            for key in (
                "archive_hash",
                "instrument_key",
                "timeframe",
                "from_date",
                "to_date",
            )
        }
        try:
            archive_cache = archive_context.get("archive_cache")
            loader = (
                archive_cache.load
                if archive_cache is not None
                else load_candle_archive
            )
            frame, manifest = loader(
                reference["archive_hash"],
                expected_instrument_key=reference["instrument_key"],
                expected_timeframe=reference["timeframe"],
                expected_from_date=reference["from_date"],
                expected_to_date=reference["to_date"],
            )
        except CandleArchiveError as exc:
            item.update({"status": "invalid", "reason": str(exc)})
        else:
            if manifest.get("provider") != "upstox":
                item.update({
                    "status": "invalid",
                    "reason": "Derivative archive is not from Upstox.",
                })
            else:
                candle_interval = UPSTOX_CANDLE_INTERVALS.get(
                    reference["timeframe"]
                )
                expected_minutes = {
                    "1minute": 1,
                    "30minute": 30,
                }.get(candle_interval)
                item.update({"status": "available", **_frame_coverage(
                    frame,
                    reference["timeframe"],
                    expected_minutes,
                )})
        derivatives.append(item)
    return {
        "schema_version": 1,
        "underlying_by_timeframe": underlying,
        "derivative_contracts": derivatives,
        "archive_cache": (
            archive_context["archive_cache"].stats
            if archive_context.get("archive_cache") is not None
            else None
        ),
    }


@router.get("/dimensions")
async def list_optimization_dimensions() -> dict[str, Any]:
    return {"dimensions": capability_catalog()}


@router.post("/coverage/preflight")
async def preflight_variant_coverage(
    request: OptimizationBatchRequest,
) -> dict[str, Any]:
    (
        variants,
        candles_by_timeframe,
        archive_context,
        data_fingerprint,
        estimated_runtime,
        estimated_memory,
    ) = _preflight(request)
    coverage = []
    for variant in variants:
        coverage.append(await _variant_coverage(
            variant,
            candles_by_timeframe,
            archive_context,
        ))
    runnable = [item for item in coverage if item["runnable"]]
    rejected = [item for item in coverage if not item["runnable"]]
    return {
        "valid": True,
        "data_fingerprint": data_fingerprint,
        "variant_count": len(variants),
        "runnable_count": len(runnable),
        "rejected_count": len(rejected),
        "runnable_variants": runnable,
        "rejected_variants": rejected,
        "estimated_runtime_seconds": round(estimated_runtime, 3),
        "estimated_memory_mib": round(estimated_memory, 2),
        "archive_coverage": await _archive_coverage_inventory(
            candles_by_timeframe,
            archive_context,
        ),
    }


@router.post("/variant-space/validate")
async def validate_variant_space(
    request: VariantSpaceValidationRequest,
) -> dict[str, Any]:
    try:
        counts = count_variants(request.space)
        if counts["cap_exceeded"]:
            base_validation = validate_canonical_strategy(
                request.space.base_strategy
            )
            if not base_validation["execution_ready"]:
                raise VariantSpaceError(
                    f"Base strategy is not execution-ready: {base_validation['issues']}"
                )
            return {
                "valid": True,
                "runnable": False,
                "spec_version": request.space.spec_version,
                "counts": counts,
                "generated_variant_count": 0,
                "dimensions": capability_catalog(),
                "message": (
                    "The Cartesian variant count exceeds the configured cap. "
                    "Use one_at_a_time or seeded_sample for a bounded run."
                ),
            }
        variants = generate_variants(request.space)
    except VariantSpaceError as exc:
        raise _http_error(422, str(exc)) from exc
    return {
        "valid": True,
        "runnable": True,
        "spec_version": request.space.spec_version,
        "counts": counts,
        "generated_variant_count": len(variants),
        "variant_ids": [item["variant_id"] for item in variants],
        "dimensions": capability_catalog(),
    }


@router.post("/variant-space/estimate")
async def estimate_variant_space(
    request: OptimizationBatchRequest,
) -> dict[str, Any]:
    (
        variants,
        candles_by_timeframe,
        _,
        data_fingerprint,
        runtime_estimate,
        memory_estimate,
    ) = _preflight(request)
    counts = count_variants(request.space)
    if request.execution_mode == "condition_ablation":
        counts = {
            **counts,
            "variant_count": len(variants),
            "signal_configuration_count": len(variants),
            "execution_variants_per_signal_configuration": 1,
            "cap_exceeded": False,
        }
    return {
        "valid": True,
        "counts": counts,
        "variant_count": len(variants),
        "execution_mode": request.execution_mode,
        "candle_count": sum(len(frame) for frame in candles_by_timeframe.values()),
        "estimated_runtime_seconds": round(runtime_estimate, 3),
        "estimated_memory_mib": round(memory_estimate, 2),
        "estimate_method": (
            "conservative linear scaling from the documented standard-engine "
            "225-bar archived baseline"
        ),
        "data_fingerprint": data_fingerprint,
    }


@router.post("/batches")
async def run_optimization_batch(
    request: OptimizationBatchRequest,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    started = time.perf_counter()
    (
        variants,
        candles_by_timeframe,
        archive_context,
        data_fingerprint,
        runtime_estimate,
        memory_estimate,
    ) = _preflight(request)
    base_config = archive_context["base_strategy"]
    derivative_data_by_timeframe: dict[str, UpstoxDerivativesData] = {}
    try:
        for timeframe in {
            str(item["strategy_config"]["timeframe"])
            for item in variants
            if _has_derivative_legs(item["strategy_config"])
        }:
            timeframe_references = [
                item
                for item in archive_context["derivative_references"]
                if item["timeframe"] == timeframe
            ]
            if not timeframe_references:
                raise _http_error(
                    422,
                    f"No archived contract candles were supplied for timeframe '{timeframe}'.",
                )
            derivative_data_by_timeframe[timeframe] = UpstoxDerivativesData(
                access_token="",
                symbol=str(base_config["instrument"]),
                from_date=_canonical_date(base_config, "from_date"),
                to_date=_canonical_date(base_config, "to_date"),
                timeframe=timeframe,
                metadata_snapshot=archive_context["metadata_snapshot"],
                strategy_schema_version=int(base_config["schema_version"]),
                candle_archives=timeframe_references,
                archive_cache=archive_context.get("archive_cache"),
            )
        replay = await replay_variants(
            request.space,
            candles_by_timeframe=candles_by_timeframe,
            derivative_data_by_timeframe=derivative_data_by_timeframe,
            variant_records=variants,
        )
    except (HistoricalMarketDataError, ValueError, RuntimeError) as exc:
        raise _http_error(422, f"Archive-only variant replay failed: {exc}") from exc
    finally:
        for derivative_data in derivative_data_by_timeframe.values():
            await derivative_data.close()

    batch_id = str(uuid.uuid4())
    base_strategy = archive_context["base_strategy"]
    batch = OptimizationBatch(
        id=batch_id,
        spec_version=request.space.spec_version,
        base_strategy=base_strategy,
        variant_space=request.space.model_dump(mode="json"),
        execution_mode=request.execution_mode,
        sample_seed=(
            request.sample_seed
            if request.execution_mode == "seeded_sample"
            else None
        ),
        sample_count=(
            len(variants)
            if request.execution_mode in {
                "one_at_a_time",
                "seeded_sample",
                "condition_ablation",
            }
            else None
        ),
        from_date=_canonical_date(base_strategy, "from_date"),
        to_date=_canonical_date(base_strategy, "to_date"),
        underlying_archive_hash=archive_context["underlying_hashes"][
            str(base_strategy["timeframe"])
        ],
        metadata_snapshot_hash=request.market_data_snapshot_hash,
        data_fingerprint=data_fingerprint,
        variant_count=len(replay["results"]),
        runtime_seconds=0,
    )
    stored_results = []
    for item in replay["results"]:
        result = item["result"]
        metrics = {
            key: value
            for key, value in result.items()
            if isinstance(value, (int, float)) and not isinstance(value, bool)
        }
        provenance_summary = {
            "price_provenance": result.get("price_provenance"),
            "fill_price_provenance": result.get("fill_price_provenance"),
            "transaction_costs_provenance": result.get("transaction_costs_provenance"),
            "slippage_provenance": result.get("slippage_provenance"),
            "transaction_cost_profile": result.get("transaction_cost_profile"),
            "data_fingerprint": data_fingerprint,
            "underlying_archive_hash": archive_context["underlying_hashes"][
                str(item["strategy_config"]["timeframe"])
            ],
            "derivative_archive_hashes": archive_context["data_descriptor"]["derivatives"],
            "metadata_snapshot_hash": request.market_data_snapshot_hash,
        }
        cost_basis = str(result.get("cost_basis", "UNCONFIGURED"))
        variant_id = item["variant_id"]
        trade_reference = f"db://{batch_id}/{variant_id}"
        stored_results.append(OptimizationVariantResult(
            batch_id=batch_id,
            variant_id=variant_id,
            fingerprint=item["fingerprint"],
            overrides=item["overrides"],
            metrics=metrics,
            cost_basis=cost_basis,
            provenance_summary=provenance_summary,
            trade_list_ref=trade_reference,
            compressed_strategy_config=zlib.compress(
                json.dumps(
                    item["strategy_config"],
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ),
            compressed_trades=zlib.compress(
                json.dumps(
                    result.get("trades", []),
                    sort_keys=True,
                    separators=(",", ":"),
                    default=str,
                ).encode("utf-8")
            ),
        ))
    db.add(batch)
    db.add_all(stored_results)
    await db.flush()
    elapsed = time.perf_counter() - started
    batch.runtime_seconds = elapsed
    await db.flush()
    return {
        "batch_id": batch_id,
        "variant_count": len(stored_results),
        "execution_mode": request.execution_mode,
        "runtime_seconds": round(elapsed, 3),
        "execution_seconds": round(replay["runtime_seconds"], 3),
        "variants_per_second": round(
            len(stored_results) / elapsed if elapsed else 0.0,
            4,
        ),
        "estimated_runtime_seconds": round(runtime_estimate, 3),
        "estimated_memory_mib": round(memory_estimate, 2),
        "cache": replay["cache"],
        "engine_mode": replay["execution_mode"],
        "data_fingerprint": data_fingerprint,
    }


async def _create_optimization_job(
    request: OptimizationJobRequest,
    db: AsyncSession,
    approval_record: AIApproval | None = None,
) -> dict[str, Any]:
    try:
        counts = count_variants(request.space)
        if request.execution_mode == "full":
            if counts["cap_exceeded"]:
                raise VariantSpaceError(
                    f"Variant count {counts['variant_count']} exceeds the configured "
                    f"cap of {counts['max_variants']}."
                )
            variants = generate_variants(request.space)
            search_method = "grid"
        elif request.execution_mode == "one_at_a_time":
            variants = generate_one_at_a_time_variants(request.space)
            search_method = "one_at_a_time"
        elif request.execution_mode == "condition_ablation":
            variants = generate_condition_ablation_variants(request.space)
            search_method = "condition_ablation"
        else:
            variants = generate_sampled_variants(
                request.space,
                sample_count=request.sample_count,
                seed=request.sample_seed,
            )
            search_method = "seeded_random"
    except VariantSpaceError as exc:
        raise _http_error(422, str(exc)) from exc

    max_trials = request.max_trials or settings.OPTIMIZATION_MAX_VARIANTS
    max_runtime_seconds = (
        request.max_runtime_seconds or settings.OPTIMIZATION_RUNTIME_CAP_SECONDS
    )
    max_memory_mib = request.max_memory_mib or settings.OPTIMIZATION_MEMORY_CAP_MB
    if max_trials > settings.OPTIMIZATION_MAX_VARIANTS:
        raise _http_error(
            413,
            f"Job max_trials {max_trials} exceeds the configured "
            f"{settings.OPTIMIZATION_MAX_VARIANTS} trial cap.",
        )
    if max_runtime_seconds > settings.OPTIMIZATION_RUNTIME_CAP_SECONDS:
        raise _http_error(
            413,
            "Job max_runtime_seconds exceeds the configured runtime cap.",
        )
    if max_memory_mib > settings.OPTIMIZATION_MEMORY_CAP_MB:
        raise _http_error(413, "Job max_memory_mib exceeds the configured memory cap.")
    if len(variants) > max_trials:
        raise _http_error(
            413,
            f"Job has {len(variants)} trials, exceeding its {max_trials} trial limit.",
        )
    try:
        split_config = normalize_split_config(request.split_config)
        objectives = normalize_objectives(request.objectives)
    except ValueError as exc:
        raise _http_error(422, str(exc)) from exc

    validation = validate_canonical_strategy(request.space.base_strategy)
    if not validation["execution_ready"]:
        raise _http_error(
            422,
            f"Base strategy is not execution-ready: {validation['issues']}",
        )
    base_strategy = validation["normalized_config"]
    start = pd.Timestamp(_canonical_date(base_strategy, "from_date")).date()
    end = pd.Timestamp(_canonical_date(base_strategy, "to_date")).date()
    if start > end:
        raise _http_error(422, "Archive replay start date must not follow end date.")
    data_range_days = (end - start).days + 1
    if data_range_days > settings.OPTIMIZATION_MAX_DATA_RANGE_DAYS:
        raise _http_error(
            413,
            f"Job data range is {data_range_days} days, exceeding the configured "
            f"{settings.OPTIMIZATION_MAX_DATA_RANGE_DAYS}-day cap.",
        )

    strategy_version = hashlib.sha256(
        json.dumps(
            base_strategy,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()
    job_id = str(uuid.uuid4())
    request_payload = request.model_dump(mode="json")
    request_payload["split_config"] = split_config
    request_payload["objectives"] = objectives
    job = OptimizationJob(
        id=job_id,
        strategy_id=request.strategy_id,
        strategy_version=strategy_version,
        request=request_payload,
        search_method=search_method,
        seed=request.sample_seed if search_method == "seeded_random" else None,
        objectives=objectives,
        split_config=split_config,
        limits={
            "max_trials": max_trials,
            "max_runtime_seconds": max_runtime_seconds,
            "max_memory_mib": max_memory_mib,
            "max_concurrent_jobs": settings.OPTIMIZATION_MAX_CONCURRENT_JOBS,
            "max_data_range_days": settings.OPTIMIZATION_MAX_DATA_RANGE_DAYS,
        },
        status="queued",
        total_trials=len(variants),
        completed_trials=0,
    )
    db.add(job)
    if approval_record is not None:
        approval_record.status = "approved"
        approval_record.resolved_at = datetime.now(timezone.utc)
        approval_record.payload = {
            **dict(approval_record.payload or {}),
            "submitted_job_id": job_id,
        }
    await db.commit()

    from backend.app.optimization.jobs import enqueue_optimization_job

    enqueue_optimization_job(job_id)
    return {
        "job_id": job_id,
        "strategy_id": job.strategy_id,
        "strategy_version": job.strategy_version,
        "search_method": job.search_method,
        "status": job.status,
        "total_trials": job.total_trials,
        "completed_trials": 0,
        "created_at": job.created_at,
    }


@router.post("/jobs", status_code=202)
async def submit_optimization_job(
    request: OptimizationJobRequest,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await _create_optimization_job(request, db)


@router.get("/jobs/{job_id}")
async def get_optimization_job(
    job_id: str,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    job = await db.get(OptimizationJob, job_id)
    if job is None:
        raise _http_error(404, "Optimization job was not found.")
    trial_count = int(
        await db.scalar(
            select(func.count())
            .select_from(OptimizationTrial)
            .where(
                OptimizationTrial.job_id == job_id,
                OptimizationTrial.status.in_(("completed", "rejected")),
            )
        )
        or 0
    )
    status_counts = (
        await db.execute(
            select(OptimizationTrial.status, func.count())
            .where(OptimizationTrial.job_id == job_id)
            .group_by(OptimizationTrial.status)
        )
    ).all()
    return {
        "job_id": job.id,
        "strategy_id": job.strategy_id,
        "strategy_version": job.strategy_version,
        "search_method": job.search_method,
        "seed": job.seed,
        "objectives": job.objectives,
        "split_config": job.split_config,
        "status": job.status,
        "total_trials": job.total_trials,
        "completed_trials": trial_count,
        "progress": {
            "completed": trial_count,
            "total": job.total_trials,
        },
        "trial_status_counts": {
            str(status): int(count) for status, count in status_counts
        },
        "limits": job.limits,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "updated_at": job.updated_at,
        "completed_at": job.completed_at,
        "error": job.error,
    }


@router.get("/jobs")
async def list_optimization_jobs(
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    bounded_limit = max(1, min(int(limit), 100))
    jobs = (
        await db.execute(
            select(OptimizationJob)
            .order_by(OptimizationJob.created_at.desc())
            .limit(bounded_limit)
        )
    ).scalars().all()
    records = []
    for job in jobs:
        completed = int(
            await db.scalar(
                select(func.count())
                .select_from(OptimizationTrial)
                .where(
                    OptimizationTrial.job_id == job.id,
                    OptimizationTrial.status.in_(("completed", "rejected")),
                )
            )
            or 0
        )
        records.append(
            {
                "job_id": job.id,
                "strategy_id": job.strategy_id,
                "strategy_version": job.strategy_version,
                "search_method": job.search_method,
                "status": job.status,
                "total_trials": job.total_trials,
                "completed_trials": completed,
                "created_at": job.created_at,
                "completed_at": job.completed_at,
                "error": job.error,
            }
        )
    return {"jobs": records}


@router.get("/jobs/{job_id}/trials")
async def list_optimization_job_trials(
    job_id: str,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    if await db.get(OptimizationJob, job_id) is None:
        raise _http_error(404, "Optimization job was not found.")
    rows = (
        await db.execute(
            select(OptimizationTrial)
            .where(OptimizationTrial.job_id == job_id)
            .order_by(OptimizationTrial.variant_id)
        )
    ).scalars().all()
    return {
        "job_id": job_id,
        "trials": [
            {
                "variant_id": row.variant_id,
                "fingerprint": row.fingerprint,
                "status": row.status,
                "overrides": row.overrides,
                "metrics_by_segment": row.metrics_by_segment,
                "cost_basis": row.cost_basis,
                "provenance_summary": row.provenance_summary,
                "data_fingerprint": row.data_fingerprint,
                "snapshot_fingerprint": row.snapshot_fingerprint,
                "duration_seconds": row.duration_seconds,
                "rejection_reason": row.rejection_reason,
            }
            for row in rows
        ],
    }


@router.get("/jobs/{job_id}/trials/{variant_id}")
async def get_optimization_job_trial(
    job_id: str,
    variant_id: str,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    row = await db.get(OptimizationTrial, (job_id, variant_id))
    if row is None:
        raise _http_error(404, "Optimization trial was not found.")
    try:
        strategy_config = json.loads(zlib.decompress(row.compressed_strategy_config))
        trades = json.loads(zlib.decompress(row.compressed_trades))
    except (zlib.error, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _http_error(500, "Stored optimization trial is unreadable.") from exc
    return {
        "job_id": job_id,
        "variant_id": variant_id,
        "fingerprint": row.fingerprint,
        "status": row.status,
        "overrides": row.overrides,
        "strategy_config": strategy_config,
        "metrics_by_segment": row.metrics_by_segment,
        "cost_basis": row.cost_basis,
        "provenance_summary": row.provenance_summary,
        "data_fingerprint": row.data_fingerprint,
        "snapshot_fingerprint": row.snapshot_fingerprint,
        "duration_seconds": row.duration_seconds,
        "rejection_reason": row.rejection_reason,
        "trades": trades,
    }


@router.post(
    "/jobs/{job_id}/trials/{variant_id}/save-candidate",
    status_code=201,
)
async def save_optimization_candidate(
    job_id: str,
    variant_id: str,
    request: SaveOptimizationCandidateRequest,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    job = await db.get(OptimizationJob, job_id)
    if job is None:
        raise _http_error(404, "Optimization job was not found.")
    if job.status != "completed":
        raise _http_error(409, "Only completed optimization jobs can save candidates.")
    trial = await db.get(OptimizationTrial, (job_id, variant_id))
    if trial is None:
        raise _http_error(404, "Optimization trial was not found.")
    if trial.status != "completed":
        raise _http_error(409, "Only completed trials can be saved as strategy versions.")

    assessment_windows = dict(
        (trial.metrics_by_segment or {}).get("candidate_assessments", {})
    )
    if request.window_name is not None:
        assessment = assessment_windows.get(request.window_name)
        if assessment is None:
            raise _http_error(404, "Candidate assessment window was not found.")
        selected_window = request.window_name
    else:
        recommended_windows = [
            window
            for window, item in assessment_windows.items()
            if item.get("status") == "RECOMMENDED"
        ]
        if len(recommended_windows) != 1:
            raise _http_error(
                409,
                "Specify a window_name when there is not exactly one recommended assessment.",
            )
        selected_window = recommended_windows[0]
        assessment = assessment_windows[selected_window]
    if assessment.get("status") != "RECOMMENDED":
        reasons = assessment.get("reasons") or []
        raise _http_error(
            409,
            "Candidate cannot be saved: "
            + str(assessment.get("status", "UNASSESSED"))
            + (f". {'; '.join(str(reason) for reason in reasons)}" if reasons else "."),
        )

    existing = await db.scalar(
        select(StrategyVersion).where(
            StrategyVersion.source_job_id == job_id,
            StrategyVersion.source_trial_id == variant_id,
        )
    )
    if existing is not None:
        return {
            "version_id": existing.id,
            "strategy_id": existing.strategy_id,
            "version_number": existing.version_number,
            "parent_version": existing.parent_version,
            "fingerprint": existing.fingerprint,
            "name": existing.name,
            "strategy_config": existing.strategy_config,
            "created_at": existing.created_at,
            "already_saved": True,
        }

    try:
        strategy_config = json.loads(
            zlib.decompress(trial.compressed_strategy_config)
        )
    except (zlib.error, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _http_error(500, "Stored candidate strategy is unreadable.") from exc
    validation = validate_canonical_strategy(strategy_config)
    if not validation["execution_ready"]:
        raise _http_error(
            409,
            "The stored candidate no longer passes canonical strategy validation.",
        )
    normalized_config = dict(validation["normalized_config"])
    strategy_id = job.strategy_id or job.id
    latest_version_number = int(
        await db.scalar(
            select(func.max(StrategyVersion.version_number)).where(
                StrategyVersion.strategy_id == strategy_id
            )
        )
        or 0
    )
    version_number = latest_version_number + 1
    fingerprint = hashlib.sha256(
        f"{job_id}:{variant_id}:{trial.fingerprint}".encode("utf-8")
    ).hexdigest()
    version = StrategyVersion(
        id=str(uuid.uuid4()),
        strategy_id=strategy_id,
        version_number=version_number,
        parent_version=job.strategy_version,
        fingerprint=fingerprint,
        name=(
            request.name
            or str(normalized_config.get("run_name") or normalized_config.get("name") or f"Strategy {strategy_id}")
        )[:100],
        strategy_config=normalized_config,
        original_request=dict(job.request),
        source_job_id=job_id,
        source_trial_id=variant_id,
        source_kind="optimization_candidate",
    )
    db.add(version)
    await db.commit()
    await db.refresh(version)
    return {
        "version_id": version.id,
        "strategy_id": version.strategy_id,
        "version_number": version.version_number,
        "parent_version": version.parent_version,
        "fingerprint": version.fingerprint,
        "name": version.name,
        "strategy_config": version.strategy_config,
        "created_at": version.created_at,
        "already_saved": False,
    }


async def _snapshot_saved_strategy_version(
    strategy_config_id: int,
    db: AsyncSession,
) -> dict[str, Any]:
    saved_strategy = await db.get(StrategyConfig, strategy_config_id)
    if saved_strategy is None:
        raise _http_error(404, "Saved strategy configuration was not found.")
    raw_config = dict(saved_strategy.config_json or {})
    if raw_config.get("runtime") or raw_config.get("deployed"):
        raise _http_error(
            409,
            "Deployed strategies cannot be used as optimizer baselines; snapshot a saved definition instead.",
        )
    validation = validate_canonical_strategy(raw_config)
    if not validation["execution_ready"]:
        raise _http_error(
            422,
            "Saved strategy configuration is not execution-ready for an immutable optimizer snapshot.",
        )
    normalized_config = dict(validation["normalized_config"])
    config_fingerprint = hashlib.sha256(
        json.dumps(
            normalized_config,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()
    existing = await db.scalar(
        select(StrategyVersion).where(
            StrategyVersion.source_strategy_config_id
            == str(saved_strategy.id),
            StrategyVersion.fingerprint == config_fingerprint,
        )
    )
    if existing is not None:
        version = existing
        already_saved = True
    else:
        previous = (
            await db.execute(
                select(StrategyVersion)
                .where(StrategyVersion.strategy_id == str(saved_strategy.id))
                .order_by(StrategyVersion.version_number.desc())
                .limit(1)
            )
        ).scalars().first()
        version = StrategyVersion(
            id=str(uuid.uuid4()),
            strategy_id=str(saved_strategy.id),
            version_number=(previous.version_number + 1) if previous else 1,
            parent_version=previous.fingerprint if previous else "ROOT",
            fingerprint=config_fingerprint,
            name=saved_strategy.name[:100],
            strategy_config=normalized_config,
            original_request={
                "source": "saved_strategy_snapshot",
                "strategy_config_id": saved_strategy.id,
                "name": saved_strategy.name,
            },
            source_job_id=None,
            source_trial_id=None,
            source_kind="saved_strategy_snapshot",
            source_strategy_config_id=str(saved_strategy.id),
        )
        db.add(version)
        await db.commit()
        await db.refresh(version)
        already_saved = False
    return {
        "version_id": version.id,
        "strategy_id": version.strategy_id,
        "version_number": version.version_number,
        "parent_version": version.parent_version,
        "fingerprint": version.fingerprint,
        "name": version.name,
        "strategy_config": version.strategy_config,
        "already_saved": already_saved,
    }


@router.post("/strategy-versions/from-saved-strategy", status_code=201)
async def snapshot_saved_strategy_version(
    request: SnapshotSavedStrategyRequest,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await _snapshot_saved_strategy_version(request.strategy_config_id, db)


@router.get("/strategy-versions/{strategy_id}")
async def list_strategy_versions(
    strategy_id: str,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    versions = (
        await db.execute(
            select(StrategyVersion)
            .where(StrategyVersion.strategy_id == strategy_id)
            .order_by(StrategyVersion.version_number.desc())
            .limit(100)
        )
    ).scalars().all()
    return {
        "strategy_id": strategy_id,
        "versions": [
            {
                "version_id": version.id,
                "version_number": version.version_number,
                "parent_version": version.parent_version,
                "fingerprint": version.fingerprint,
                "name": version.name,
                "source_kind": version.source_kind,
                "created_at": version.created_at,
            }
            for version in versions
        ],
    }


@router.get("/jobs/{job_id}/versions")
async def list_optimization_strategy_versions(
    job_id: str,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    if await db.get(OptimizationJob, job_id) is None:
        raise _http_error(404, "Optimization job was not found.")
    versions = (
        await db.execute(
            select(StrategyVersion)
            .where(StrategyVersion.source_job_id == job_id)
            .order_by(StrategyVersion.version_number)
        )
    ).scalars().all()
    return {
        "job_id": job_id,
        "versions": [
            {
                "version_id": item.id,
                "strategy_id": item.strategy_id,
                "version_number": item.version_number,
                "parent_version": item.parent_version,
                "fingerprint": item.fingerprint,
                "source_trial_id": item.source_trial_id,
                "name": item.name,
                "strategy_config": item.strategy_config,
                "created_at": item.created_at,
            }
            for item in versions
        ],
    }


@router.post("/jobs/{job_id}/cancel")
async def cancel_optimization_job(
    job_id: str,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    job = await db.get(OptimizationJob, job_id)
    if job is None:
        raise _http_error(404, "Optimization job was not found.")
    if job.status not in {"queued", "running"}:
        raise _http_error(409, f"Optimization job cannot be cancelled from {job.status}.")
    job.status = "cancelled"
    job.error = "The optimization job was cancelled by the user."
    job.completed_at = datetime.now(timezone.utc)
    job.updated_at = job.completed_at
    await db.commit()

    from backend.app.optimization.jobs import cancel_optimization_job

    cancel_optimization_job(job_id)
    return {
        "job_id": job.id,
        "status": job.status,
        "completed_trials": job.completed_trials,
        "total_trials": job.total_trials,
    }


@router.get("/batches/{batch_id}")
async def get_optimization_batch(
    batch_id: str,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    batch = await db.get(OptimizationBatch, batch_id)
    if batch is None:
        raise _http_error(404, "Optimization batch was not found.")
    return {
        "batch_id": batch.id,
        "spec_version": batch.spec_version,
        "execution_mode": batch.execution_mode,
        "sample_seed": batch.sample_seed,
        "sample_count": batch.sample_count,
        "variant_count": batch.variant_count,
        "runtime_seconds": batch.runtime_seconds,
        "from_date": batch.from_date,
        "to_date": batch.to_date,
        "data_fingerprint": batch.data_fingerprint,
        "metadata_snapshot_hash": batch.metadata_snapshot_hash,
        "created_at": batch.created_at,
    }


@router.get("/batches/{batch_id}/variants")
async def list_optimization_variants(
    batch_id: str,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    if await db.get(OptimizationBatch, batch_id) is None:
        raise _http_error(404, "Optimization batch was not found.")
    rows = (
        await db.execute(
            select(OptimizationVariantResult)
            .where(OptimizationVariantResult.batch_id == batch_id)
            .order_by(OptimizationVariantResult.variant_id)
        )
    ).scalars().all()
    return {
        "batch_id": batch_id,
        "variants": [
            {
                "variant_id": row.variant_id,
                "fingerprint": row.fingerprint,
                "overrides": row.overrides,
                "metrics": row.metrics,
                "cost_basis": row.cost_basis,
                "provenance_summary": row.provenance_summary,
                "trade_list_ref": row.trade_list_ref,
            }
            for row in rows
        ],
    }


@router.get("/batches/{batch_id}/variants/{variant_id}")
async def get_optimization_variant(
    batch_id: str,
    variant_id: str,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    row = await db.get(OptimizationVariantResult, (batch_id, variant_id))
    if row is None:
        raise _http_error(404, "Optimization variant was not found.")
    try:
        strategy_config = json.loads(zlib.decompress(row.compressed_strategy_config))
        trades = json.loads(zlib.decompress(row.compressed_trades))
    except (zlib.error, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _http_error(500, "Stored optimization result is unreadable.") from exc
    return {
        "batch_id": batch_id,
        "variant_id": variant_id,
        "fingerprint": row.fingerprint,
        "overrides": row.overrides,
        "strategy_config": strategy_config,
        "metrics": row.metrics,
        "cost_basis": row.cost_basis,
        "provenance_summary": row.provenance_summary,
        "trade_list_ref": row.trade_list_ref,
        "trades": trades,
    }
