from __future__ import annotations

import inspect
import json
import time
from collections import defaultdict
from typing import Any, Callable

import pandas as pd

import algoverse_unified_engine as engine_module
from algoverse_unified_engine import AlgoverseEngine


def _wrap_timed(
    owner: Any,
    method_name: str,
    stage: str,
    timings: dict[str, float],
) -> Callable[[], None] | None:
    original = getattr(owner, method_name, None)
    if not callable(original):
        return None

    if inspect.iscoroutinefunction(original):
        async def timed(*args: Any, **kwargs: Any) -> Any:
            started = time.perf_counter()
            try:
                return await original(*args, **kwargs)
            finally:
                timings[stage] += time.perf_counter() - started
    else:
        def timed(*args: Any, **kwargs: Any) -> Any:
            started = time.perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                timings[stage] += time.perf_counter() - started

    setattr(owner, method_name, timed)
    return lambda: setattr(owner, method_name, original)


async def profile_standard_backtest(
    engine: AlgoverseEngine,
    candles: pd.DataFrame,
    *,
    derivative_data: Any = None,
    archive_setup_seconds: float = 0.0,
) -> dict[str, Any]:
    """Measure non-overlapping stages around one authoritative engine run."""
    if archive_setup_seconds < 0:
        raise ValueError("archive_setup_seconds must not be negative.")

    timings: dict[str, float] = defaultdict(float)
    resolver_depth = 0
    resolver_price_seconds = 0.0
    restorers: list[Callable[[], None]] = []

    for method, stage in (
        ("_prepare_indicators", "indicator_calculation"),
        ("_condition_matches", "signal_evaluation"),
        ("_calculate_fill_charges", "charges"),
        ("_compile_analytics", "metrics"),
    ):
        restore = _wrap_timed(engine, method, stage, timings)
        if restore is not None:
            restorers.append(restore)

    if derivative_data is not None:
        for method in ("resolve_option_contracts", "resolve_contract"):
            original = getattr(derivative_data, method, None)
            if not callable(original) or not inspect.iscoroutinefunction(original):
                continue

            async def timed_resolver(
                *args: Any,
                _original: Any = original,
                **kwargs: Any,
            ) -> Any:
                nonlocal resolver_depth
                started = time.perf_counter()
                resolver_depth += 1
                try:
                    return await _original(*args, **kwargs)
                finally:
                    elapsed = time.perf_counter() - started
                    resolver_depth -= 1
                    if resolver_depth == 0:
                        timings["contract_resolution_inclusive"] += elapsed

            setattr(derivative_data, method, timed_resolver)
            restorers.append(
                lambda method=method, original=original: setattr(
                    derivative_data, method, original
                )
            )

        price_method = (
            "_price_at"
            if callable(getattr(derivative_data, "_price_at", None))
            else "price_at"
        )
        original_price = getattr(derivative_data, price_method, None)
        if callable(original_price) and inspect.iscoroutinefunction(original_price):
            async def timed_price(*args: Any, **kwargs: Any) -> Any:
                nonlocal resolver_price_seconds
                started = time.perf_counter()
                try:
                    return await original_price(*args, **kwargs)
                finally:
                    elapsed = time.perf_counter() - started
                    timings["price_lookup_inclusive"] += elapsed
                    if resolver_depth:
                        resolver_price_seconds += elapsed

            setattr(derivative_data, price_method, timed_price)
            restorers.append(
                lambda: setattr(derivative_data, price_method, original_price)
            )

        restore = _wrap_timed(
            derivative_data,
            "_load_raw_candles",
            "contract_archive_loading",
            timings,
        )
        if restore is not None:
            restorers.append(restore)

    original_performance_metrics = engine_module.performance_metrics

    def timed_performance_metrics(*args: Any, **kwargs: Any) -> Any:
        started = time.perf_counter()
        try:
            return original_performance_metrics(*args, **kwargs)
        finally:
            timings["metrics"] += time.perf_counter() - started

    engine_module.performance_metrics = timed_performance_metrics

    run_started = time.perf_counter()
    try:
        result = await engine.run(candles, derivative_data=derivative_data)
        run_seconds = time.perf_counter() - run_started
        serialization_started = time.perf_counter()
        serialized = json.dumps(
            result,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
        serialization_seconds = time.perf_counter() - serialization_started
    finally:
        engine_module.performance_metrics = original_performance_metrics
        for restore in reversed(restorers):
            restore()

    contract_archive_seconds = timings["contract_archive_loading"]
    contract_resolution_seconds = max(
        0.0,
        timings["contract_resolution_inclusive"] - resolver_price_seconds,
    )
    price_lookup_seconds = max(
        0.0,
        timings["price_lookup_inclusive"] - contract_archive_seconds,
    )
    measured_inside_run = (
        timings["indicator_calculation"]
        + timings["signal_evaluation"]
        + contract_resolution_seconds
        + price_lookup_seconds
        + contract_archive_seconds
        + timings["charges"]
        + timings["metrics"]
    )
    components = {
        "archive_loading": archive_setup_seconds + contract_archive_seconds,
        "indicator_calculation": timings["indicator_calculation"],
        "signal_evaluation": timings["signal_evaluation"],
        "contract_resolution": contract_resolution_seconds,
        "price_lookup": price_lookup_seconds,
        "trade_simulation": max(0.0, run_seconds - measured_inside_run),
        "charges": timings["charges"],
        "metrics": timings["metrics"],
        "serialization": serialization_seconds,
    }
    total_seconds = archive_setup_seconds + run_seconds + serialization_seconds
    return {
        "total_seconds": total_seconds,
        "engine_seconds": run_seconds,
        "components": {
            name: {
                "seconds": seconds,
                "percent_total": (
                    100.0 * seconds / total_seconds if total_seconds else 0.0
                ),
            }
            for name, seconds in components.items()
        },
        "serialized_bytes": len(serialized),
        "trade_count": result.get("total_trades"),
        "net_profit": result.get("net_profit"),
        "result": result,
    }
