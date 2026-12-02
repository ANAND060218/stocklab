"""Probe read-only Upstox historical-data coverage for representative contracts."""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from backend.app.core.config import settings
from backend.app.market_data.upstox_derivatives import (
    HistoricalMarketDataError,
    UpstoxDerivativesData,
)
from backend.app.market_data.upstox_paginated import fetch_upstox_paginated


IST = ZoneInfo("Asia/Kolkata")
SUPPORTED_TIMEFRAMES = {"1m", "3m", "5m", "10m", "15m", "30m", "1h", "1d"}


def _status_for_dates(
    first_date: date | None,
    last_date: date | None,
    expected_start: date,
    expected_end: date,
) -> str:
    if first_date is None or last_date is None:
        return "unavailable"
    if first_date > expected_start or last_date < expected_end:
        return "partial"
    return "available"


def _coverage_row(
    *,
    symbol: str,
    dataset: str,
    timeframe: str,
    requested_from: date,
    requested_to: date,
    observed: pd.Series | pd.DataFrame,
    expiry: date | None = None,
    contract: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if observed.empty:
        first_date = None
        last_date = None
        count = 0
    else:
        first_date = pd.Timestamp(observed.index[0]).date()
        last_date = pd.Timestamp(observed.index[-1]).date()
        count = len(observed)
    expected_end = min(requested_to, expiry) if expiry else requested_to
    return {
        "instrument": symbol,
        "dataset": dataset,
        "timeframe": timeframe,
        "requested_from": requested_from.isoformat(),
        "requested_to": requested_to.isoformat(),
        "expected_contract_end": expected_end.isoformat(),
        "observed_from": first_date.isoformat() if first_date else None,
        "observed_to": last_date.isoformat() if last_date else None,
        "bars": count,
        "expiry": expiry.isoformat() if expiry else None,
        "instrument_key": (contract or {}).get("instrument_key"),
        "strike": (contract or {}).get("strike_price"),
        "option_type": (contract or {}).get("instrument_type"),
        "lot_size": (contract or {}).get("lot_size"),
        "status": _status_for_dates(
            first_date,
            last_date,
            requested_from,
            expected_end,
        ),
        "evidence": "Read-only Upstox historical endpoint response",
    }


def _underlying_frame(
    symbol: str,
    timeframe: str,
    from_date: date,
    to_date: date,
) -> pd.DataFrame:
    try:
        frame = fetch_upstox_paginated(
            symbol,
            from_date.isoformat(),
            to_date.isoformat(),
            interval=timeframe,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise HistoricalMarketDataError(
            f"Underlying {timeframe} history request failed: {exc}"
        ) from exc
    return frame


async def _probe_symbol(
    symbol: str,
    timeframes: list[str],
    from_date: date,
    to_date: date,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    underlying: dict[str, pd.DataFrame] = {}
    for timeframe in timeframes:
        try:
            frame = _underlying_frame(symbol, timeframe, from_date, to_date)
            underlying[timeframe] = frame
            rows.append(_coverage_row(
                symbol=symbol,
                dataset="underlying",
                timeframe=timeframe,
                requested_from=from_date,
                requested_to=to_date,
                observed=frame,
            ))
        except HistoricalMarketDataError as exc:
            rows.append({
                "instrument": symbol,
                "dataset": "underlying",
                "timeframe": timeframe,
                "requested_from": from_date.isoformat(),
                "requested_to": to_date.isoformat(),
                "bars": 0,
                "status": "unavailable",
                "error": str(exc),
                "evidence": "Read-only Upstox historical endpoint response",
            })

    reference_frame = next(
        (frame for frame in underlying.values() if not frame.empty),
        None,
    )
    if reference_frame is None:
        for dataset in ("futures", "expired_options"):
            for timeframe in timeframes:
                rows.append({
                    "instrument": symbol,
                    "dataset": dataset,
                    "timeframe": timeframe,
                    "requested_from": from_date.isoformat(),
                    "requested_to": to_date.isoformat(),
                    "bars": 0,
                    "status": "unavailable",
                    "error": "Underlying history is unavailable; no spot reference was available.",
                    "evidence": "Read-only Upstox historical endpoint response",
                })
        return rows

    metadata_provider = UpstoxDerivativesData(
        settings.UPSTOX_ACCESS_TOKEN,
        symbol,
        from_date.isoformat(),
        to_date.isoformat(),
        timeframes[0],
    )
    try:
        expiries = await metadata_provider._expiries()
        eligible_expiries = [expiry for expiry in expiries if expiry >= from_date]
        option_expiry = next(
            (expiry for expiry in eligible_expiries if expiry <= to_date),
            None,
        )
        if option_expiry is None:
            raise HistoricalMarketDataError(
                f"Upstox returned no option expiry between {from_date} and {to_date}."
            )
        option_contracts = await metadata_provider._contract_list(
            "option",
            option_expiry,
        )
        spot = float(reference_frame.iloc[0]["close"])
        selected_options = []
        for option_type in ("CE", "PE"):
            candidates = [
                contract
                for contract in option_contracts
                if str(contract.get("instrument_type") or "").upper() == option_type
            ]
            if not candidates:
                rows.extend({
                    "instrument": symbol,
                    "dataset": "expired_options",
                    "timeframe": timeframe,
                    "requested_from": from_date.isoformat(),
                    "requested_to": to_date.isoformat(),
                    "expiry": option_expiry.isoformat(),
                    "option_type": option_type,
                    "bars": 0,
                    "status": "unavailable",
                    "error": f"No {option_type} contracts returned for listed expiry.",
                    "evidence": "Read-only Upstox contract endpoint response",
                } for timeframe in timeframes)
                continue
            selected_options.append(min(
                candidates,
                key=lambda contract: abs(float(contract["strike_price"]) - spot),
            ))

        future_expiry = None
        future_contract = None
        future_error = None
        for expiry in eligible_expiries:
            try:
                futures = await metadata_provider._contract_list("future", expiry)
            except HistoricalMarketDataError as exc:
                future_error = str(exc)
                break
            futures = [
                contract
                for contract in futures
                if str(contract.get("instrument_type") or "").upper() == "FUT"
            ]
            if futures:
                future_expiry = expiry
                future_contract = futures[0]
                break

        for timeframe in timeframes:
            for contract in selected_options:
                provider = UpstoxDerivativesData(
                    settings.UPSTOX_ACCESS_TOKEN,
                    symbol,
                    from_date.isoformat(),
                    to_date.isoformat(),
                    timeframe,
                )
                try:
                    expiry = UpstoxDerivativesData._metadata_expiry(
                        contract["expiry"]
                    )
                    prices = await provider._load_prices(
                        str(contract["instrument_key"]),
                        expiry,
                        from_date,
                    )
                    rows.append(_coverage_row(
                        symbol=symbol,
                        dataset="expired_options",
                        timeframe=timeframe,
                        requested_from=from_date,
                        requested_to=to_date,
                        observed=prices,
                        expiry=expiry,
                        contract=contract,
                    ))
                except HistoricalMarketDataError as exc:
                    rows.append({
                        "instrument": symbol,
                        "dataset": "expired_options",
                        "timeframe": timeframe,
                        "requested_from": from_date.isoformat(),
                        "requested_to": to_date.isoformat(),
                        "expiry": contract.get("expiry"),
                        "instrument_key": contract.get("instrument_key"),
                        "strike": contract.get("strike_price"),
                        "option_type": contract.get("instrument_type"),
                        "lot_size": contract.get("lot_size"),
                        "bars": 0,
                        "status": "unavailable",
                        "error": str(exc),
                        "evidence": "Read-only Upstox historical endpoint response",
                    })
                finally:
                    await provider.close()

            if future_contract is None:
                rows.append({
                    "instrument": symbol,
                    "dataset": "futures",
                    "timeframe": timeframe,
                    "requested_from": from_date.isoformat(),
                    "requested_to": to_date.isoformat(),
                    "bars": 0,
                    "expiry": future_expiry.isoformat() if future_expiry else None,
                    "status": "unavailable",
                    "error": future_error or "No listed futures contract was returned.",
                    "evidence": "Read-only Upstox contract endpoint response",
                })
                continue
            provider = UpstoxDerivativesData(
                settings.UPSTOX_ACCESS_TOKEN,
                symbol,
                from_date.isoformat(),
                to_date.isoformat(),
                timeframe,
            )
            try:
                prices = await provider._load_prices(
                    str(future_contract["instrument_key"]),
                    future_expiry,
                    from_date,
                )
                rows.append(_coverage_row(
                    symbol=symbol,
                    dataset="futures",
                    timeframe=timeframe,
                    requested_from=from_date,
                    requested_to=to_date,
                    observed=prices,
                    expiry=future_expiry,
                    contract=future_contract,
                ))
            except HistoricalMarketDataError as exc:
                rows.append({
                    "instrument": symbol,
                    "dataset": "futures",
                    "timeframe": timeframe,
                    "requested_from": from_date.isoformat(),
                    "requested_to": to_date.isoformat(),
                    "expiry": future_expiry.isoformat(),
                    "instrument_key": future_contract.get("instrument_key"),
                    "bars": 0,
                    "status": "unavailable",
                    "error": str(exc),
                    "evidence": "Read-only Upstox historical endpoint response",
                })
            finally:
                await provider.close()
    except HistoricalMarketDataError as exc:
        for dataset in ("futures", "expired_options"):
            for timeframe in timeframes:
                rows.append({
                    "instrument": symbol,
                    "dataset": dataset,
                    "timeframe": timeframe,
                    "requested_from": from_date.isoformat(),
                    "requested_to": to_date.isoformat(),
                    "bars": 0,
                    "status": "unavailable",
                    "error": str(exc),
                    "evidence": "Read-only Upstox metadata endpoint response",
                })
    finally:
        await metadata_provider.close()
    return rows


async def _run(args: argparse.Namespace) -> dict[str, Any]:
    if not settings.UPSTOX_ACCESS_TOKEN:
        raise SystemExit("UPSTOX_ACCESS_TOKEN is not configured; no requests were sent.")
    from_date = date.fromisoformat(args.from_date)
    to_date = date.fromisoformat(args.to_date)
    if from_date > to_date:
        raise SystemExit("--from-date must not be after --to-date.")
    results = []
    for symbol in args.symbols:
        results.extend(await _probe_symbol(
            symbol,
            args.timeframes,
            from_date,
            to_date,
        ))
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "provider": "Upstox",
        "request_mode": "read_only_historical_metadata_and_candles",
        "requested_from": from_date.isoformat(),
        "requested_to": to_date.isoformat(),
        "symbols": args.symbols,
        "timeframes": args.timeframes,
        "limitations": [
            "Options coverage samples the nearest-to-spot CE and PE contracts for the first listed expiry in the requested period.",
            "Futures coverage samples the first listed futures contract found in the period.",
            "A provider-listed expiry is not independently checked against an exchange holiday calendar.",
            "Partial bars do not imply continuous intraday coverage; inspect observed dates and counts.",
        ],
        "matrix": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--from-date", default="2026-10-15")
    parser.add_argument("--to-date", default="2026-11-13")
    parser.add_argument(
        "--symbols",
        nargs="+",
        default=["NIFTY 50", "BANKNIFTY"],
    )
    parser.add_argument(
        "--timeframes",
        nargs="+",
        default=["1m", "5m"],
    )
    parser.add_argument(
        "--output",
        default="reports/upstox_availability_matrix.json",
    )
    args = parser.parse_args()
    unsupported = sorted(set(args.timeframes) - SUPPORTED_TIMEFRAMES)
    if unsupported:
        raise SystemExit(f"Unsupported timeframe(s): {', '.join(unsupported)}")
    result = asyncio.run(_run(args))
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"availability_matrix={output.resolve()} rows={len(result['matrix'])}")


if __name__ == "__main__":
    main()
