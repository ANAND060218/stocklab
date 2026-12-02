from __future__ import annotations

import argparse
import asyncio
import copy
import json
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from algoverse_unified_engine import AlgoverseEngine
from backend.app.api.backtest import get_strategy_templates
from backend.app.core.config import settings
from backend.app.market_data.candle_archives import (
    inspect_candle_archive,
    load_candle_archive,
)
from backend.app.market_data.metadata_snapshots import load_market_data_snapshot
from backend.app.market_data.upstox_derivatives import UpstoxDerivativesData
from backend.app.optimization.profiling import profile_standard_backtest
from backend.app.strategies.canonical_schema import validate_canonical_strategy


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Profile one standard backtest using verified local archives only."
    )
    parser.add_argument("--from-date", default="2026-10-15")
    parser.add_argument("--to-date", default="2026-10-19")
    parser.add_argument("--timeframe", default="5m")
    parser.add_argument("--underlying-hash", action="append")
    parser.add_argument("--snapshot-hash")
    parser.add_argument("--snapshot-directory", type=Path)
    parser.add_argument("--strategy-json", type=Path)
    return parser.parse_args()


def _load_strategy(args: argparse.Namespace) -> dict[str, Any]:
    if args.strategy_json:
        config = json.loads(args.strategy_json.read_text(encoding="utf-8"))
    else:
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
    validation = validate_canonical_strategy(config)
    if not validation["execution_ready"]:
        raise ValueError(
            "The profiling strategy is not execution-ready: "
            + json.dumps(validation["issues"], default=str)
        )
    return validation["normalized_config"]


def _verified_underlying_hashes(
    directory: Path,
    instrument: str,
    timeframe: str,
    start: str,
    end: str,
    requested_hashes: list[str] | None,
) -> list[str]:
    archive_directory = directory / "candle_archives"
    if requested_hashes:
        candidates = [
            (
                archive_hash,
                inspect_candle_archive(
                    archive_hash,
                    directory=archive_directory,
                )[0],
            )
            for archive_hash in requested_hashes
        ]
    else:
        candidates = []
        for path in archive_directory.glob("*.json"):
            manifest, _ = inspect_candle_archive(
                path.stem,
                directory=archive_directory,
            )
            candidates.append((path.stem, manifest))
    matches = [
        (archive_hash, manifest)
        for archive_hash, manifest in candidates
        if (
            manifest.get("instrument_key") in {instrument, "NSE_INDEX|Nifty 50"}
            and manifest.get("timeframe") == timeframe
            and manifest.get("from_date", "") <= end
            and manifest.get("to_date", "") >= start
            and manifest.get("provider") == "upstox"
        )
    ]
    if not matches:
        raise ValueError(
            f"No verified {timeframe} underlying archive overlaps {start} through {end}."
        )
    exact_instrument_matches = [
        (archive_hash, manifest)
        for archive_hash, manifest in matches
        if manifest.get("instrument_key") == instrument
    ]
    if exact_instrument_matches:
        matches = exact_instrument_matches
    complete = [
        archive_hash
        for archive_hash, manifest in matches
        if manifest.get("from_date", "") <= start
        and manifest.get("to_date", "") >= end
    ]
    if complete:
        return complete
    return [
        archive_hash
        for archive_hash, _ in sorted(
            matches,
            key=lambda item: (
                item[1].get("from_date", ""),
                item[1].get("to_date", ""),
                item[0],
            ),
        )
    ]


def _verified_snapshot_hash(
    instrument: str,
    requested_hash: str | None,
    snapshot_directory: Path,
) -> str:
    if requested_hash:
        load_market_data_snapshot(requested_hash, snapshot_directory)
        return requested_hash
    for path in sorted(snapshot_directory.glob("*.json")):
        payload = load_market_data_snapshot(path.stem, snapshot_directory)
        if payload.get("symbol") == instrument:
            return path.stem
    raise ValueError(f"No verified market-data snapshot exists for {instrument}.")


def _prepare_underlying_candles(
    candles: Any,
    *,
    timeframe: str,
) -> tuple[Any, dict[str, Any]]:
    try:
        target_minutes = int(timeframe[:-1]) if timeframe.endswith("m") else None
    except ValueError as exc:
        raise ValueError(
            f"Cannot determine the source interval for timeframe '{timeframe}'."
        ) from exc
    if target_minutes is None or target_minutes < 1:
        raise ValueError(
            f"Cannot determine the source interval for timeframe '{timeframe}'."
        )

    local_index = candles.index.tz_convert("Asia/Kolkata")
    session_groups = candles.groupby(local_index.date, sort=True)
    observed_intervals = set()
    for _, session in session_groups:
        deltas = (
            session.index.to_series()
            .diff()
            .dropna()
            .dt.total_seconds()
            .div(60)
        )
        observed_intervals.update(
            int(value)
            for value in deltas
            if value > 0 and value <= 30
        )
    if not observed_intervals:
        raise ValueError("The underlying archive has too few candles to infer its interval.")
    source_minutes = min(observed_intervals)
    if source_minutes not in {1, target_minutes}:
        raise ValueError(
            f"The underlying source interval is {source_minutes} minutes, not "
            f"the requested {timeframe} interval."
        )
    if source_minutes == target_minutes:
        return candles, {
            "source_interval_minutes": source_minutes,
            "aggregation": None,
            "dropped_incomplete_buckets": 0,
            "dropped_empty_buckets": 0,
        }

    aggregations = {
        column: operation
        for column, operation in {
            "open": "first",
            "high": "max",
            "low": "min",
            "close": "last",
            "volume": "sum",
            "oi": "last",
        }.items()
        if column in candles.columns
    }
    if not {"open", "high", "low", "close"}.issubset(aggregations):
        raise ValueError("The minute underlying archive lacks OHLC columns.")

    completed_sessions = []
    dropped_incomplete = 0
    dropped_empty = 0
    for _, session in session_groups:
        resampler = session.resample(
            f"{target_minutes}min",
            origin="start_day",
            offset="9h15min",
            closed="left",
            label="right",
        )
        aggregated = resampler.agg(aggregations)
        counts = resampler["close"].count()
        complete = counts == target_minutes
        dropped_incomplete += int(((counts > 0) & ~complete).sum())
        dropped_empty += int((counts == 0).sum())
        completed_sessions.append(aggregated.loc[complete])
    result = pd.concat(completed_sessions).sort_index()
    if result.empty:
        raise ValueError("The minute underlying archive yielded no complete strategy bars.")
    return result, {
        "source_interval_minutes": source_minutes,
        "aggregation": f"{source_minutes}m_to_{timeframe}",
        "dropped_incomplete_buckets": dropped_incomplete,
        "dropped_empty_buckets": dropped_empty,
    }


async def _run(args: argparse.Namespace) -> dict[str, Any]:
    start_date = date.fromisoformat(args.from_date)
    end_date = date.fromisoformat(args.to_date)
    if start_date > end_date:
        raise ValueError("--from-date must not follow --to-date.")

    data_directory = Path(settings.PARQUET_DATA_DIR).expanduser().resolve()
    archive_directory = data_directory / "candle_archives"
    snapshot_directory = (
        args.snapshot_directory.expanduser().resolve()
        if args.snapshot_directory
        else data_directory / "market_data_snapshots"
    )
    strategy = _load_strategy(args)
    symbol = str(strategy["instrument"])
    setup_started = asyncio.get_running_loop().time()
    underlying_hashes = _verified_underlying_hashes(
        data_directory,
        symbol,
        args.timeframe,
        args.from_date,
        args.to_date,
        args.underlying_hash,
    )
    underlying_frames = [
        load_candle_archive(
            archive_hash,
            expected_timeframe=args.timeframe,
            directory=archive_directory,
        )[0]
        for archive_hash in underlying_hashes
    ]
    candles = pd.concat(underlying_frames).sort_index()
    if candles.index.has_duplicates:
        raise ValueError("Overlapping underlying archives contain duplicate candles.")
    dates = candles.index.tz_convert("Asia/Kolkata").date
    candles = candles[(dates >= start_date) & (dates <= end_date)]
    if candles.empty:
        raise ValueError("The verified underlying archive has no candles in the requested range.")
    candles, interval_report = _prepare_underlying_candles(
        candles,
        timeframe=args.timeframe,
    )

    snapshot_hash = _verified_snapshot_hash(
        symbol,
        args.snapshot_hash,
        snapshot_directory,
    )
    snapshot = load_market_data_snapshot(snapshot_hash, snapshot_directory)
    derivative_references = []
    for path in archive_directory.glob("*.json"):
        manifest, _ = inspect_candle_archive(
            path.stem,
            directory=archive_directory,
        )
        if (
            manifest.get("instrument_key", "").startswith("NSE_FO|")
            and manifest.get("timeframe") == args.timeframe
            and manifest.get("from_date", "") <= args.to_date
            and manifest.get("to_date", "") >= args.from_date
            and manifest.get("provider") == "upstox"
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
    if not derivative_references:
        raise ValueError("No verified derivative archives overlap the requested range.")
    setup_seconds = asyncio.get_running_loop().time() - setup_started

    provider = UpstoxDerivativesData(
        access_token="",
        symbol=symbol,
        from_date=args.from_date,
        to_date=args.to_date,
        timeframe=args.timeframe,
        metadata_snapshot=snapshot,
        strategy_schema_version=int(strategy["schema_version"]),
        candle_archives=derivative_references,
    )
    provider.enable_current_margin_quote = False
    try:
        profile = await profile_standard_backtest(
            AlgoverseEngine(strategy),
            candles,
            derivative_data=provider,
            archive_setup_seconds=setup_seconds,
        )
    finally:
        await provider.close()

    return {
        "workload": {
            "instrument": symbol,
            "timeframe": args.timeframe,
            "from_date": args.from_date,
            "to_date": args.to_date,
            "underlying_bars": len(candles),
            "underlying_archive_hashes": underlying_hashes,
            "underlying_interval": interval_report,
            "derivative_archive_count": len(derivative_references),
            "derivative_archive_hashes": sorted(
                item["archive_hash"] for item in derivative_references
            ),
            "market_data_snapshot_hash": snapshot_hash,
            "network_access": "disabled",
        },
        **{key: value for key, value in profile.items() if key != "result"},
    }


def main() -> None:
    report = asyncio.run(_run(_arguments()))
    print(json.dumps(report, indent=2, sort_keys=True, default=str))


if __name__ == "__main__":
    main()
