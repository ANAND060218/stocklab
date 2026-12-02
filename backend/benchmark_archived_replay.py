from __future__ import annotations

import argparse
import asyncio
import copy
import gc
import json
import time
import tracemalloc
from pathlib import Path
from typing import Any
from datetime import date
from zoneinfo import ZoneInfo

from algoverse_unified_engine import AlgoverseEngine
from backend.app.api.backtest import get_strategy_templates
from backend.app.core.config import settings
from backend.app.market_data.candle_archives import (
    inspect_candle_archive,
    load_candle_archive,
)
from backend.app.market_data.metadata_snapshots import load_market_data_snapshot
from backend.app.market_data.upstox_derivatives import UpstoxDerivativesData
from backend.app.optimization.runner import replay_variants
from backend.app.optimization.variant_space import (
    VariantDimension,
    VariantSpace,
    generate_variants,
)
from backend.app.strategies.canonical_schema import validate_canonical_strategy


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Compare standard and grouped replay on a verified local archive."
    )
    parser.add_argument("--from-date", default="2026-10-15")
    parser.add_argument("--to-date", default="2026-10-19")
    parser.add_argument("--timeframe", default="5m")
    return parser.parse_args()


def _strategy(args: argparse.Namespace) -> dict[str, Any]:
    template = next(
        item
        for item in get_strategy_templates()
        if item.get("id") == "iron_condor"
    )
    config = {
        key: copy.deepcopy(template[key])
        for key in (
            "name",
            "instrument",
            "timeframe",
            "capital",
            "trading_window",
            "risk_management",
            "cases",
        )
    }
    config["from_date"] = args.from_date
    config["to_date"] = args.to_date
    config["timeframe"] = args.timeframe
    config.setdefault("risk_management", {})["transaction_sl_pct"] = 25
    validation = validate_canonical_strategy(config)
    if not validation["execution_ready"]:
        raise ValueError(f"Benchmark strategy is not execution-ready: {validation['issues']}")
    return validation["normalized_config"]


def _load_archives(
    config: dict[str, Any],
    args: argparse.Namespace,
) -> tuple[Any, dict[str, Any], list[dict[str, Any]], list[str]]:
    data_directory = Path(settings.PARQUET_DATA_DIR).expanduser().resolve()
    archive_directory = data_directory / "candle_archives"
    underlying_hash = None
    derivative_references = []
    derivative_hashes = []
    for path in archive_directory.glob("*.json"):
        manifest, _ = inspect_candle_archive(path.stem)
        if (
            manifest.get("provider") != "upstox"
            or manifest.get("timeframe") != args.timeframe
        ):
            continue
        if (
            manifest.get("instrument_key") == config["instrument"]
            and manifest.get("from_date", "") <= args.from_date
            and manifest.get("to_date", "") >= args.to_date
        ):
            underlying_hash = path.stem
        elif (
            manifest.get("instrument_key", "").startswith("NSE_FO|")
            and manifest.get("from_date", "") <= args.to_date
            and manifest.get("to_date", "") >= args.from_date
        ):
            derivative_references.append({
                key: manifest[key]
                for key in (
                    "archive_hash",
                    "instrument_key",
                    "timeframe",
                    "from_date",
                    "to_date",
                    "columns",
                )
            })
            derivative_hashes.append(path.stem)
    if underlying_hash is None:
        raise ValueError(
            f"No verified {args.timeframe} underlying archive covers "
            f"{args.from_date} through {args.to_date}."
        )
    snapshot_hash = None
    for path in sorted((data_directory / "market_data_snapshots").glob("*.json")):
        payload = load_market_data_snapshot(path.stem)
        if payload.get("symbol") == config["instrument"]:
            snapshot_hash = path.stem
            break
    if snapshot_hash is None:
        raise ValueError(f"No verified market metadata snapshot for {config['instrument']}.")
    candles, _ = load_candle_archive(
        underlying_hash,
        expected_timeframe=args.timeframe,
        directory=archive_directory,
    )
    index_dates = candles.index.tz_convert(ZoneInfo("Asia/Kolkata")).date
    candles = candles[
        (index_dates >= date.fromisoformat(args.from_date))
        & (index_dates <= date.fromisoformat(args.to_date))
    ]
    snapshot = load_market_data_snapshot(snapshot_hash)
    return candles, snapshot, derivative_references, [
        underlying_hash,
        snapshot_hash,
        *derivative_hashes,
    ]


def _new_provider(
    config: dict[str, Any],
    args: argparse.Namespace,
    snapshot: dict[str, Any],
    derivative_references: list[dict[str, Any]],
) -> UpstoxDerivativesData:
    provider = UpstoxDerivativesData(
        access_token="",
        symbol=str(config["instrument"]),
        from_date=args.from_date,
        to_date=args.to_date,
        timeframe=args.timeframe,
        metadata_snapshot=snapshot,
        strategy_schema_version=int(config["schema_version"]),
        candle_archives=derivative_references,
    )
    provider.enable_current_margin_quote = False
    return provider


async def _measure_standard(
    variants: list[dict[str, Any]],
    candles,
    config: dict[str, Any],
    args: argparse.Namespace,
    snapshot: dict[str, Any],
    derivative_references: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], float, int]:
    async def run_once():
        provider = _new_provider(config, args, snapshot, derivative_references)
        try:
            return [
                await AlgoverseEngine(variant["strategy_config"]).run(
                    candles,
                    derivative_data=provider,
                )
                for variant in variants
            ]
        finally:
            await provider.close()

    gc.collect()
    await run_once()
    gc.collect()
    started = time.perf_counter()
    results = await run_once()
    elapsed = time.perf_counter() - started
    gc.collect()
    tracemalloc.start()
    try:
        await run_once()
        _, peak_memory = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return results, elapsed, peak_memory


async def _measure_grouped(
    space: VariantSpace,
    variants: list[dict[str, Any]],
    candles,
    config: dict[str, Any],
    args: argparse.Namespace,
    snapshot: dict[str, Any],
    derivative_references: list[dict[str, Any]],
) -> tuple[dict[str, Any], int]:
    async def run_once():
        provider = _new_provider(config, args, snapshot, derivative_references)
        try:
            return await replay_variants(
                space,
                candles,
                derivative_data=provider,
                variant_records=variants,
            )
        finally:
            await provider.close()

    gc.collect()
    await run_once()
    gc.collect()
    result = await run_once()
    gc.collect()
    tracemalloc.start()
    try:
        await run_once()
        _, peak_memory = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return result, peak_memory


async def _run(args: argparse.Namespace) -> dict[str, Any]:
    config = _strategy(args)
    candles, snapshot, derivative_references, fingerprints = _load_archives(
        config,
        args,
    )
    space = VariantSpace(
        spec_version=1,
        base_strategy=config,
        dimensions=[
            VariantDimension(
                name="stop_loss_percent",
                path="/risk_management/transaction_sl_pct",
                values=[25, 30],
            ),
            VariantDimension(
                name="fixed_lots",
                path="/cases/0/legs/0/lots",
                values=[1, 2],
            ),
        ],
    )
    variants = generate_variants(space)
    standard, standard_seconds, standard_peak = await _measure_standard(
        variants,
        candles,
        config,
        args,
        snapshot,
        derivative_references,
    )
    grouped, grouped_peak = await _measure_grouped(
        space,
        variants,
        candles,
        config,
        args,
        snapshot,
        derivative_references,
    )
    grouped_results = [item["result"] for item in grouped["results"]]
    equivalent = standard == grouped_results
    if not equivalent:
        raise RuntimeError(
            "Standard and grouped replay results differ for the archived workload."
        )
    return {
        "workload": {
            "instrument": config["instrument"],
            "timeframe": args.timeframe,
            "from_date": args.from_date,
            "to_date": args.to_date,
            "underlying_bars": len(candles),
            "derivative_archive_count": len(derivative_references),
            "archive_fingerprints": fingerprints,
            "variants": len(variants),
            "signal_configurations": grouped["signal_configuration_count"],
            "network_access": "disabled",
            "warmup_runs_per_path": 1,
        },
        "standard_engine": {
            "seconds": standard_seconds,
            "variants_per_second": len(variants) / standard_seconds,
            "peak_traced_python_bytes": standard_peak,
        },
        "grouped_replay": {
            "seconds": grouped["runtime_seconds"],
            "variants_per_second": grouped["variants_per_second"],
            "peak_traced_python_bytes": grouped_peak,
            "cache": grouped["cache"],
        },
        "speedup": (
            standard_seconds / grouped["runtime_seconds"]
            if grouped["runtime_seconds"]
            else None
        ),
        "equivalent": equivalent,
        "memory_measurement": (
            "tracemalloc peak Python allocations; excludes native extension and OS page-cache memory"
        ),
    }


def main() -> None:
    report = asyncio.run(_run(_arguments()))
    print(json.dumps(report, indent=2, sort_keys=True, default=str))


if __name__ == "__main__":
    main()
