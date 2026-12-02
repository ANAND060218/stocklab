"""Sequential bounded replay through the authoritative Algoverse engine."""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Awaitable, Callable

import pandas as pd

from algoverse_unified_engine import AlgoverseEngine
from backend.app.core.config import settings
from backend.app.market_data.upstox_derivatives import HistoricalMarketDataError
from backend.app.optimization.caches import IndicatorSeriesCache, SignalMaskCache
from backend.app.optimization.variant_space import VariantSpace, generate_variants


class OptimizationRuntimeLimitError(TimeoutError):
    """Raised when a replay batch reaches its configured runtime limit."""


def _signal_configuration_key(strategy: dict[str, Any]) -> str:
    direction = str(
        (strategy.get("position_sizing") or {}).get("direction", "BOTH")
    ).upper()
    signal_configuration = {
        "instrument": strategy.get("instrument"),
        "timeframe": strategy.get("timeframe"),
        "strategy_type": strategy.get("strategy_type"),
        "trading_window": strategy.get("trading_window"),
        "direction": direction,
        "indicator_config": strategy.get("indicator_config"),
        "features": strategy.get("features"),
        "live_start_time": strategy.get("_live_start_time"),
        "live_windows": strategy.get("_live_windows"),
        "cases": [
            {
                "case_id": case.get("case_id"),
                "name": case.get("name"),
                "priority": case.get("priority"),
                "entry_when": case.get("entry_when", []),
                "exit_when": case.get("exit_when", []),
                "actions": (
                    [leg.get("action") for leg in case.get("legs", [])]
                    if direction != "BOTH"
                    else None
                ),
            }
            for case in strategy.get("cases", [])
        ],
    }
    encoded = json.dumps(
        signal_configuration,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


async def replay_variants(
    space: VariantSpace,
    candles: pd.DataFrame | None = None,
    *,
    derivative_data: Any = None,
    variant_records: list[dict[str, Any]] | None = None,
    candles_by_timeframe: dict[str, pd.DataFrame] | None = None,
    derivative_data_by_timeframe: dict[str, Any] | None = None,
    result_callback: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    retain_results: bool = True,
    continue_on_variant_error: bool = False,
    runtime_cap_seconds: float | None = None,
    memory_cap_mib: int | None = None,
) -> dict[str, Any]:
    """Run variants sequentially with shared bounded caches and contract data."""
    if not retain_results and result_callback is None:
        raise ValueError("A result callback is required when results are not retained.")
    if runtime_cap_seconds is not None and runtime_cap_seconds <= 0:
        raise ValueError("The replay runtime cap must be greater than zero.")
    if memory_cap_mib is not None and memory_cap_mib <= 0:
        raise ValueError("The replay memory cap must be greater than zero.")
    effective_memory_cap_bytes = (
        min(memory_cap_mib, settings.OPTIMIZATION_MEMORY_CAP_MB)
        if memory_cap_mib is not None
        else settings.OPTIMIZATION_MEMORY_CAP_MB
    ) * 1024 * 1024
    variants = (
        variant_records
        if variant_records is not None
        else generate_variants(space)
    )
    indicator_cache = IndicatorSeriesCache(
        max_bytes=settings.OPTIMIZATION_INDICATOR_CACHE_MB * 1024 * 1024
    )
    signal_cache = SignalMaskCache(
        max_bytes=settings.OPTIMIZATION_SIGNAL_CACHE_MB * 1024 * 1024
    )
    grouped_variants: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for index, variant in enumerate(variants):
        key = _signal_configuration_key(variant["strategy_config"])
        grouped_variants.setdefault(key, []).append((index, variant))

    indexed_results = []
    completed_variant_count = 0
    started = time.perf_counter()
    prepared_signal_memory_bytes = 0
    providers_by_id: dict[int, Any] = {}
    if derivative_data is not None:
        providers_by_id[id(derivative_data)] = derivative_data
    if derivative_data_by_timeframe is not None:
        providers_by_id.update({
            id(provider): provider
            for provider in derivative_data_by_timeframe.values()
            if provider is not None
        })

    def archive_cache_stats() -> dict[str, int]:
        caches = {
            id(cache): cache.stats
            for provider in providers_by_id.values()
            if (cache := getattr(provider, "archive_frame_cache", None)) is not None
        }
        return {
            key: sum(int(stats.get(key, 0)) for stats in caches.values())
            for key in (
                "loads",
                "verifications",
                "hits",
                "evictions",
                "memory_bytes",
                "max_memory_bytes",
            )
        }

    def price_lookup_cache_memory_bytes() -> int:
        return sum(
            int(
                (getattr(provider, "price_lookup_cache_stats", None) or {}).get(
                    "memory_bytes",
                    0,
                )
            )
            for provider in providers_by_id.values()
        )

    def provider_cache_memory_bytes() -> int:
        return (
            price_lookup_cache_memory_bytes()
            + archive_cache_stats()["memory_bytes"]
        )

    for signal_variants in grouped_variants.values():
        signal_config = signal_variants[0][1]["strategy_config"]
        timeframe = str(signal_config["timeframe"])
        frame = (
            candles_by_timeframe.get(timeframe)
            if candles_by_timeframe is not None
            else candles
        )
        if frame is None:
            raise ValueError(
                f"No archived candle frame was supplied for timeframe '{timeframe}'."
            )
        provider = (
            derivative_data_by_timeframe.get(timeframe)
            if derivative_data_by_timeframe is not None
            else derivative_data
        )
        if (
            derivative_data_by_timeframe is not None
            and signal_config.get("cases")
            and any(
                str(leg.get("segment", "Option")).lower()
                in {"option", "futures", "future"}
                for case in signal_config["cases"]
                for leg in case.get("legs", [])
            )
            and provider is None
        ):
            raise ValueError(
                f"No archived contract provider was supplied for timeframe '{timeframe}'."
            )
        signal_engine = AlgoverseEngine(
            signal_config,
            indicator_cache=indicator_cache,
            signal_cache=signal_cache,
        )
        prepared_signals = signal_engine.prepare_signal_replay(frame)
        group_memory = int(
            prepared_signals.frame.memory_usage(index=True, deep=True).sum()
            + sum(mask.nbytes for mask in prepared_signals.condition_masks.values())
        )
        prepared_signal_memory_bytes = max(prepared_signal_memory_bytes, group_memory)
        if (
            group_memory
            + indicator_cache.memory_bytes
            + signal_cache.memory_bytes
            + provider_cache_memory_bytes()
            > effective_memory_cap_bytes
        ):
            raise MemoryError(
                "Prepared signal data and bounded caches exceed the configured "
                f"{effective_memory_cap_bytes // (1024 * 1024)} MiB optimization memory cap."
            )

        for index, variant in signal_variants:
            if (
                runtime_cap_seconds is not None
                and time.perf_counter() - started >= runtime_cap_seconds
            ):
                raise OptimizationRuntimeLimitError(
                    "The optimization job reached its configured runtime limit."
                )
            engine = AlgoverseEngine(
                variant["strategy_config"],
                indicator_cache=indicator_cache,
                signal_cache=signal_cache,
            )
            variant_started = time.perf_counter()
            try:
                result = await engine.run(
                    frame,
                    derivative_data=provider,
                    prepared_signals=prepared_signals,
                )
            except (HistoricalMarketDataError, ValueError) as exc:
                if not continue_on_variant_error:
                    raise
                variant_result = {
                    **variant,
                    "status": "rejected",
                    "result": None,
                    "rejection_reason": str(exc),
                    "duration_seconds": time.perf_counter() - variant_started,
                }
                if result_callback is not None:
                    await result_callback(variant_result)
                if retain_results:
                    indexed_results.append((index, variant_result))
                completed_variant_count += 1
                continue
            duration_seconds = time.perf_counter() - variant_started
            if result.get("price_provenance") == "THEORETICAL":
                raise RuntimeError(
                    "Optimization replay produced theoretical prices; the batch was stopped."
                )
            if (
                group_memory
                + indicator_cache.memory_bytes
                + signal_cache.memory_bytes
                + provider_cache_memory_bytes()
                > effective_memory_cap_bytes
            ):
                raise MemoryError(
                    "Prepared signal data and replay caches exceed the configured "
                    f"{effective_memory_cap_bytes // (1024 * 1024)} MiB optimization memory cap."
                )
            variant_result = {
                **variant,
                "status": "completed",
                "result": result,
                "duration_seconds": duration_seconds,
            }
            if result_callback is not None:
                await result_callback(variant_result)
            if retain_results:
                indexed_results.append((index, variant_result))
            completed_variant_count += 1
            if (
                runtime_cap_seconds is not None
                and time.perf_counter() - started >= runtime_cap_seconds
            ):
                raise OptimizationRuntimeLimitError(
                    "The optimization job reached its configured runtime limit."
                )
        del prepared_signals
        del signal_engine

    results = [item for _, item in sorted(indexed_results, key=lambda pair: pair[0])]
    elapsed = time.perf_counter() - started
    return {
        "results": results,
        "runtime_seconds": elapsed,
        "variants_per_second": (
            completed_variant_count / elapsed if elapsed else 0.0
        ),
        "completed_variant_count": completed_variant_count,
        "cache": {
            "indicator_hits": indicator_cache.hits,
            "indicator_misses": indicator_cache.misses,
            "indicator_memory_bytes": indicator_cache.memory_bytes,
            "signal_hits": signal_cache.hits,
            "signal_misses": signal_cache.misses,
            "signal_memory_bytes": signal_cache.memory_bytes,
            "configured_memory_bytes": (
                indicator_cache.max_bytes + signal_cache.max_bytes
            ),
            "peak_prepared_signal_memory_bytes": prepared_signal_memory_bytes,
            "price_lookup": {
                "hits": sum(
                    int(
                        (getattr(provider, "price_lookup_cache_stats", None) or {}).get(
                            "hits",
                            0,
                        )
                    )
                    for provider in providers_by_id.values()
                ),
                "misses": sum(
                    int(
                        (getattr(provider, "price_lookup_cache_stats", None) or {}).get(
                            "misses",
                            0,
                        )
                    )
                    for provider in providers_by_id.values()
                ),
                "memory_bytes": price_lookup_cache_memory_bytes(),
                "configured_memory_bytes": sum(
                    int(
                        (getattr(provider, "price_lookup_cache_stats", None) or {}).get(
                            "max_memory_bytes",
                            0,
                        )
                    )
                    for provider in providers_by_id.values()
                ),
            },
            "candle_archives": archive_cache_stats(),
        },
        "signal_configuration_count": len(grouped_variants),
        "execution_mode": "STANDARD_ENGINE_WITH_PRECOMPUTED_SIGNAL_GROUPS",
    }
