from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from backend.app.core.config import settings
from backend.app.market_data.archive_builder import (
    ArchiveBuildError,
    ResumableArchiveBuilder,
)
from backend.app.market_data.upstox_derivatives import (
    HistoricalMarketDataError,
    UpstoxDerivativesData,
)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build and resume verified Upstox candle archives for one strategy."
    )
    parser.add_argument("--strategy-json", required=True, type=Path)
    parser.add_argument("--from-date", required=True)
    parser.add_argument("--to-date", required=True)
    parser.add_argument("--timeframe", default="5m")
    parser.add_argument("--retry-attempts", type=int, default=5)
    parser.add_argument("--retry-backoff-seconds", type=float, default=1.0)
    parser.add_argument("--retry-max-seconds", type=float, default=30.0)
    parser.add_argument(
        "--strike-window",
        type=int,
        default=0,
        help=(
            "Archive the nearest N listed strike levels to each session's first "
            "observed spot for every configured option expiry; 0 disables it."
        ),
    )
    return parser.parse_args()


async def _run(args: argparse.Namespace) -> dict[str, Any]:
    if not settings.UPSTOX_ACCESS_TOKEN:
        raise HistoricalMarketDataError(
            "UPSTOX_ACCESS_TOKEN is not configured. Add it to the backend .env file "
            "locally, then rerun this command; never put the token in strategy JSON."
        )
    strategy = json.loads(args.strategy_json.read_text(encoding="utf-8"))
    strategy["from_date"] = args.from_date
    strategy["to_date"] = args.to_date
    strategy["timeframe"] = args.timeframe
    provider = UpstoxDerivativesData(
        access_token=settings.UPSTOX_ACCESS_TOKEN,
        symbol=strategy["instrument"],
        from_date=args.from_date,
        to_date=args.to_date,
        timeframe=args.timeframe,
        strategy_schema_version=int(strategy.get("schema_version", 1)),
    )
    builder = ResumableArchiveBuilder(
        strategy=strategy,
        start_date=args.from_date,
        end_date=args.to_date,
        timeframe=args.timeframe,
        provider=provider,
        data_directory=settings.PARQUET_DATA_DIR,
        retry_attempts=args.retry_attempts,
        retry_backoff_seconds=args.retry_backoff_seconds,
        retry_max_seconds=args.retry_max_seconds,
        strike_window=args.strike_window,
    )
    try:
        return await builder.run()
    finally:
        await provider.close()


def main() -> None:
    try:
        report = asyncio.run(_run(_arguments()))
    except (ArchiveBuildError, OSError, ValueError, HistoricalMarketDataError) as exc:
        print(json.dumps({"status": "failed", "error": str(exc)}, indent=2))
        raise SystemExit(1) from exc
    print(json.dumps(report, indent=2, sort_keys=True, default=str))
    if report["status"] != "complete":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
