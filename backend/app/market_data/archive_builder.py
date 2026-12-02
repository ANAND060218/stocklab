"""Resumable, provenance-preserving Upstox candle archive construction."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import tempfile
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote
from zoneinfo import ZoneInfo

import pandas as pd

from algoverse_unified_engine import AlgoverseEngine
from backend.app.market_data.candle_archives import (
    CandleArchiveError,
    load_candle_archive,
    save_candle_archive,
)
from backend.app.market_data.metadata_snapshots import (
    MarketDataSnapshotError,
    save_market_data_snapshot,
)
from backend.app.market_data.upstox_derivatives import (
    HistoricalMarketDataError,
    UPSTOX_CANDLE_INTERVALS,
    UpstoxDerivativesData,
)
from backend.app.strategies.canonical_schema import validate_canonical_strategy

IST = ZoneInfo("Asia/Kolkata")
CHECKPOINT_SCHEMA_VERSION = 1


class ArchiveBuildError(RuntimeError):
    """Raised when an archive job cannot safely continue or resume."""


class ResumableArchiveBuilder:
    def __init__(
        self,
        *,
        strategy: dict[str, Any],
        start_date: str,
        end_date: str,
        timeframe: str,
        provider: UpstoxDerivativesData,
        data_directory: str | Path,
        retry_attempts: int = 5,
        retry_backoff_seconds: float = 1.0,
        retry_max_seconds: float = 30.0,
        strike_window: int = 0,
    ) -> None:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
        if start > end:
            raise ArchiveBuildError("Archive start date must not follow end date.")
        if timeframe != provider.timeframe:
            raise ArchiveBuildError("Archive timeframe must match the provider timeframe.")
        if retry_attempts < 0 or retry_backoff_seconds < 0 or retry_max_seconds < 0:
            raise ArchiveBuildError("Archive retry settings must not be negative.")
        if type(strike_window) is not int or not 0 <= strike_window <= 20:
            raise ArchiveBuildError(
                "Archive strike window must be between 0 and 20 strike levels."
            )

        validation = validate_canonical_strategy(strategy)
        if not validation["execution_ready"]:
            raise ArchiveBuildError(
                "The archive strategy is not execution-ready: "
                + json.dumps(validation["issues"], default=str)
            )
        self.strategy = validation["normalized_config"]
        self.start_date = start
        self.end_date = end
        self.timeframe = timeframe
        self.provider = provider
        self.strike_window = strike_window
        self.provider.enable_current_margin_quote = False
        self.data_directory = Path(data_directory).expanduser().resolve()
        self.archive_directory = self.data_directory / "candle_archives"
        self.checkpoint_directory = self.data_directory / "archive_jobs"
        self.provider._request_retry_attempts = retry_attempts
        self.provider._request_retry_backoff_seconds = retry_backoff_seconds
        self.provider._request_retry_max_seconds = retry_max_seconds

        strategy_digest = hashlib.sha256(
            json.dumps(self.strategy, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()
        job_identity = {
            "schema_version": CHECKPOINT_SCHEMA_VERSION,
            "instrument": self.strategy["instrument"],
            "timeframe": timeframe,
            "from_date": start.isoformat(),
            "to_date": end.isoformat(),
            "strategy_sha256": strategy_digest,
        }
        if strike_window:
            job_identity["strike_window"] = strike_window
        self.job_id = hashlib.sha256(
            json.dumps(job_identity, sort_keys=True).encode("utf-8")
        ).hexdigest()
        self.checkpoint_path = self.checkpoint_directory / f"{self.job_id}.json"
        self._job_identity = job_identity
        self._checkpoint = self._load_checkpoint()
        self.provider._candle_chunk_loader = self._load_chunk
        self.provider._candle_chunk_saver = self._save_chunk
        self._strike_window_contract_count = 0
        self._strike_window_failures: list[dict[str, str]] = []

    def _load_checkpoint(self) -> dict[str, Any]:
        if not self.checkpoint_path.exists():
            return {
                **self._job_identity,
                "chunks": {},
                "status": "in_progress",
            }
        try:
            checkpoint = json.loads(self.checkpoint_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ArchiveBuildError(
                f"Archive checkpoint {self.checkpoint_path.name} is unreadable."
            ) from exc
        if any(checkpoint.get(key) != value for key, value in self._job_identity.items()):
            raise ArchiveBuildError("Archive checkpoint identity does not match this job.")
        if not isinstance(checkpoint.get("chunks"), dict):
            raise ArchiveBuildError("Archive checkpoint has an invalid chunk ledger.")
        return checkpoint

    def _write_checkpoint(self) -> None:
        self.checkpoint_directory.mkdir(parents=True, exist_ok=True)
        temporary_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.checkpoint_directory,
                prefix=f".{self.job_id}.",
                suffix=".tmp",
                delete=False,
            ) as temporary:
                temporary_path = temporary.name
                json.dump(self._checkpoint, temporary, sort_keys=True, indent=2)
                temporary.flush()
                os.fsync(temporary.fileno())
            os.replace(temporary_path, self.checkpoint_path)
        except OSError as exc:
            if temporary_path and os.path.exists(temporary_path):
                os.unlink(temporary_path)
            raise ArchiveBuildError("Could not persist the archive job checkpoint.") from exc

    @staticmethod
    def _chunk_key(
        instrument_key: str,
        interval: str,
        chunk_start: date,
        chunk_end: date,
    ) -> str:
        identity = "|".join((
            instrument_key,
            interval,
            chunk_start.isoformat(),
            chunk_end.isoformat(),
        ))
        return hashlib.sha256(identity.encode("utf-8")).hexdigest()

    @staticmethod
    def _frame_from_candles(candles: list[list[Any]]) -> pd.DataFrame:
        if not candles:
            return pd.DataFrame(
                columns=["open", "high", "low", "close", "volume"],
                index=pd.DatetimeIndex([], tz=IST, name="timestamp"),
            )
        has_oi = all(len(candle) >= 7 for candle in candles)
        columns = ["timestamp", "open", "high", "low", "close", "volume"]
        if has_oi:
            columns.append("oi")
        rows = [candle[:len(columns)] for candle in candles if len(candle) >= len(columns)]
        if not rows:
            return pd.DataFrame(
                columns=columns[1:],
                index=pd.DatetimeIndex([], tz=IST, name="timestamp"),
            )
        frame = pd.DataFrame(rows, columns=columns)
        timestamps = pd.to_datetime(frame.pop("timestamp"), utc=True, errors="coerce")
        frame.index = timestamps.dt.tz_convert(IST)
        frame = frame.loc[~frame.index.isna()]
        frame = frame.apply(pd.to_numeric, errors="coerce")
        frame = frame.dropna(subset=["open", "high", "low", "close"])
        frame = frame.loc[frame.index.dayofweek < 5]
        frame = frame.loc[~frame.index.duplicated(keep="last")].sort_index()
        frame.index.name = "timestamp"
        return frame

    @staticmethod
    def _candles_from_frame(frame: pd.DataFrame) -> list[list[Any]]:
        columns = ["open", "high", "low", "close", "volume"]
        if "oi" in frame.columns:
            columns.append("oi")
        rows = []
        for timestamp, values in frame[columns].iterrows():
            rows.append([
                timestamp.tz_convert("UTC").isoformat(),
                *[None if pd.isna(value) else value.item() if hasattr(value, "item") else value
                  for value in values.tolist()],
            ])
        return rows

    async def _load_chunk(
        self,
        encoded_key: str,
        interval: str,
        chunk_start: date,
        chunk_end: date,
    ) -> list[list[Any]] | None:
        instrument_key = unquote(encoded_key)
        key = self._chunk_key(instrument_key, interval, chunk_start, chunk_end)
        record = self._checkpoint["chunks"].get(key)
        if not isinstance(record, dict):
            return None
        if record.get("status") == "empty":
            return []
        if record.get("status") != "available":
            return None
        try:
            frame, manifest = load_candle_archive(
                str(record["archive_hash"]),
                expected_instrument_key=instrument_key,
                expected_timeframe=self.timeframe,
                expected_from_date=chunk_start.isoformat(),
                expected_to_date=chunk_end.isoformat(),
                directory=self.archive_directory,
            )
        except (KeyError, CandleArchiveError) as exc:
            raise ArchiveBuildError(
                f"Stored chunk for {instrument_key} failed verification."
            ) from exc
        if manifest.get("provider") != "upstox":
            raise ArchiveBuildError("A resumed candle chunk is not from Upstox.")
        return self._candles_from_frame(frame)

    async def _save_chunk(
        self,
        encoded_key: str,
        interval: str,
        chunk_start: date,
        chunk_end: date,
        candles: list[list[Any]],
        error: str | None,
    ) -> None:
        instrument_key = unquote(encoded_key)
        key = self._chunk_key(instrument_key, interval, chunk_start, chunk_end)
        record: dict[str, Any] = {
            "instrument_key": instrument_key,
            "interval": interval,
            "from_date": chunk_start.isoformat(),
            "to_date": chunk_end.isoformat(),
        }
        if error is not None:
            record.update({"status": "failed", "error": error, "row_count": 0})
        else:
            frame = self._frame_from_candles(candles)
            if frame.empty:
                record.update({"status": "empty", "row_count": 0})
            else:
                archive_hash = save_candle_archive(
                    frame,
                    instrument_key=instrument_key,
                    timeframe=self.timeframe,
                    from_date=chunk_start.isoformat(),
                    to_date=chunk_end.isoformat(),
                    provider="upstox",
                    directory=self.archive_directory,
                )
                record.update({
                    "status": "available",
                    "archive_hash": archive_hash,
                    "row_count": len(frame),
                })
        self._checkpoint["chunks"][key] = record
        self._write_checkpoint()

    async def _fetch_underlying(self) -> tuple[pd.DataFrame, str]:
        raw_candles = await self.provider._get_candles(
            quote(self.provider.underlying_key, safe=""),
            UPSTOX_CANDLE_INTERVALS[self.timeframe],
            self.start_date,
            self.end_date,
        )
        raw = self._frame_from_candles(raw_candles)
        raw = raw.loc[
            (raw.index.date >= self.start_date)
            & (raw.index.date <= self.end_date)
        ]
        if raw.empty:
            raise ArchiveBuildError(
                "Upstox returned no underlying candles in the requested date range."
            )
        if self.timeframe == "1m":
            raw.index = raw.index + timedelta(minutes=1)
            candles = raw
        elif self.timeframe == "1d":
            candles = raw
        else:
            rule = self.provider.rule
            aggregation: dict[str, str] = {
                "open": "first",
                "high": "max",
                "low": "min",
                "close": "last",
                "volume": "sum",
            }
            if "oi" in raw.columns:
                aggregation["oi"] = "last"
            candles = raw.resample(
                rule,
                origin="start_day",
                offset="9h15min",
                label="right",
                closed="left",
            ).agg(aggregation).dropna(subset=["close"])
        candles = candles.loc[
            (candles.index.date >= self.start_date)
            & (candles.index.date <= self.end_date)
        ]
        archive_hash = save_candle_archive(
            candles,
            instrument_key=str(self.strategy["instrument"]),
            timeframe=self.timeframe,
            from_date=self.start_date.isoformat(),
            to_date=self.end_date.isoformat(),
            provider="upstox",
            directory=self.archive_directory,
        )
        return candles, archive_hash

    async def _fetch_strike_window(self, underlying: pd.DataFrame) -> None:
        if not self.strike_window:
            return
        option_legs = [
            leg
            for case in self.strategy.get("cases", [])
            for leg in case.get("legs", [])
            if str(leg.get("segment", "Option")).lower() == "option"
        ]
        if not option_legs:
            raise ArchiveBuildError(
                "A non-zero strike window requires at least one option leg."
            )
        selections = sorted({
            str(leg.get("expiry", "Current Week"))
            for leg in option_legs
        })
        contracts_by_key: dict[str, dict[str, Any]] = {}
        first_needed_dates: dict[str, date] = {}
        for trade_date, session in underlying.groupby(underlying.index.date, sort=True):
            timestamp = pd.Timestamp(session.index[0])
            spot = float(session.iloc[0]["open"])
            for selection in selections:
                try:
                    contracts = await self.provider.option_contracts_in_strike_window(
                        timestamp,
                        spot,
                        selection,
                        self.strike_window,
                    )
                except (HistoricalMarketDataError, ValueError) as exc:
                    self._strike_window_failures.append({
                        "trade_date": trade_date.isoformat(),
                        "expiry_selection": selection,
                        "reason": str(exc),
                    })
                    continue
                for contract in contracts:
                    instrument_key = str(contract.get("instrument_key") or "")
                    try:
                        expiry = date.fromisoformat(str(contract["expiry"]))
                        strike = float(contract["strike"])
                        option_type = str(contract["instrument_type"]).upper()
                    except (KeyError, TypeError, ValueError) as exc:
                        raise ArchiveBuildError(
                            "The provider returned an incomplete strike-window contract."
                        ) from exc
                    if not instrument_key or option_type not in {"CE", "PE"} or strike <= 0:
                        raise ArchiveBuildError(
                            "The provider returned invalid strike-window contract metadata."
                        )
                    existing = contracts_by_key.get(instrument_key)
                    if existing is not None and (
                        existing["expiry"] != expiry
                        or existing["strike"] != strike
                        or existing["option_type"] != option_type
                    ):
                        raise ArchiveBuildError(
                            f"Conflicting strike-window metadata for {instrument_key}."
                        )
                    contracts_by_key[instrument_key] = {
                        "instrument_key": instrument_key,
                        "expiry": expiry,
                        "strike": strike,
                        "option_type": option_type,
                    }
                    first_needed_dates[instrument_key] = min(
                        trade_date,
                        first_needed_dates.get(instrument_key, trade_date),
                    )

        self._strike_window_contract_count = len(contracts_by_key)
        for instrument_key, contract in sorted(contracts_by_key.items()):
            self.provider._contract_expiries[instrument_key] = contract["expiry"]
            self.provider._first_needed_dates[instrument_key] = min(
                first_needed_dates[instrument_key],
                self.provider._first_needed_dates.get(
                    instrument_key,
                    first_needed_dates[instrument_key],
                ),
            )
            try:
                await self.provider._load_prices(
                    instrument_key,
                    contract["expiry"],
                    self.provider._first_needed_dates[instrument_key],
                )
            except HistoricalMarketDataError as exc:
                self._strike_window_failures.append({
                    "trade_date": first_needed_dates[instrument_key].isoformat(),
                    "expiry_selection": "selected strike window",
                    "instrument_key": instrument_key,
                    "reason": str(exc),
                })

    def _chunk_summary(self, instrument_key: str) -> dict[str, Any]:
        matching = [
            item
            for item in self._checkpoint["chunks"].values()
            if item.get("instrument_key") == instrument_key
        ]
        matching.sort(key=lambda item: item["from_date"])
        available = [item for item in matching if item.get("status") == "available"]
        missing = [
            {
                "from_date": item["from_date"],
                "to_date": item["to_date"],
                "status": item["status"],
                "error": item.get("error"),
            }
            for item in matching
            if item.get("status") != "available"
        ]
        timestamps: list[pd.Timestamp] = []
        row_count = 0
        for item in available:
            frame, _ = load_candle_archive(
                item["archive_hash"],
                directory=self.archive_directory,
            )
            timestamps.extend(frame.index.tolist())
            row_count += len(frame)
        gaps = []
        if timestamps and self.timeframe != "1d":
            ordered = sorted(set(timestamps))
            intervals = {
                item.get("interval")
                for item in matching
                if item.get("interval") is not None
            }
            expected_minutes_by_interval = {
                "1minute": 1,
                "30minute": 30,
            }
            expected_minutes = (
                expected_minutes_by_interval.get(next(iter(intervals)))
                if len(intervals) == 1
                else None
            )
            if expected_minutes:
                for before, after in zip(ordered, ordered[1:]):
                    if before.date() == after.date():
                        missing_periods = int(
                            (after - before).total_seconds() // (expected_minutes * 60)
                        ) - 1
                        if missing_periods > 0:
                            gaps.append({
                                "after": before.isoformat(),
                                "before": after.isoformat(),
                                "unobserved_intervals": missing_periods,
                            })
        return {
            "instrument_key": instrument_key,
            "status": (
                "missing"
                if not available
                else "partial"
                if missing
                else "available"
            ),
            "from_date": min(timestamps).date().isoformat() if timestamps else None,
            "to_date": max(timestamps).date().isoformat() if timestamps else None,
            "row_count": row_count,
            "missing_chunks": missing,
            "timestamp_gaps": gaps,
        }

    async def run(self) -> dict[str, Any]:
        report: dict[str, Any] = {
            "job_id": self.job_id,
            "status": "in_progress",
            "requested": {
                "instrument": self.strategy["instrument"],
                "timeframe": self.timeframe,
                "from_date": self.start_date.isoformat(),
                "to_date": self.end_date.isoformat(),
                "strike_window": self.strike_window,
            },
        }
        underlying = pd.DataFrame()
        underlying_archive_hash = None
        engine_error = None
        try:
            underlying, underlying_archive_hash = await self._fetch_underlying()
        except (ArchiveBuildError, CandleArchiveError, HistoricalMarketDataError) as exc:
            engine_error = str(exc)
        if not underlying.empty:
            try:
                await self._fetch_strike_window(underlying)
                result = await AlgoverseEngine(deepcopy(self.strategy)).run(
                    underlying,
                    derivative_data=self.provider,
                )
                report["backtest_summary"] = {
                    "trade_count": result.get("total_trades"),
                    "net_profit": result.get("net_profit"),
                }
            except Exception as exc:
                engine_error = str(exc)

        derivative_references = []
        for record in self.provider.candle_archive_records():
            try:
                archive_hash = save_candle_archive(
                    record["frame"],
                    instrument_key=record["instrument_key"],
                    timeframe=self.timeframe,
                    from_date=record["from_date"].isoformat(),
                    to_date=record["to_date"].isoformat(),
                    provider="upstox",
                    directory=self.archive_directory,
                )
            except CandleArchiveError as exc:
                engine_error = engine_error or str(exc)
                continue
            derivative_references.append({
                "archive_hash": archive_hash,
                "instrument_key": record["instrument_key"],
                "timeframe": self.timeframe,
                "from_date": record["from_date"].isoformat(),
                "to_date": record["to_date"].isoformat(),
                "columns": ["timestamp", *record["frame"].columns.tolist()],
            })

        try:
            snapshot_hash = save_market_data_snapshot(
                self.provider.metadata_snapshot_payload(),
                self.data_directory,
            )
        except MarketDataSnapshotError as exc:
            snapshot_hash = None
            engine_error = engine_error or str(exc)

        contracts = sorted(set(self.provider._contract_expiries))
        contract_reports = [self._chunk_summary(key) for key in contracts]
        underlying_chunks = self._chunk_summary(self.provider.underlying_key)
        contract_status_counts = {
            status: sum(item["status"] == status for item in contract_reports)
            for status in ("available", "partial", "missing")
        }
        self._checkpoint["status"] = (
            "partial"
            if engine_error
            or self._strike_window_failures
            or underlying.empty
            or underlying_chunks["status"] != "available"
            or any(item["status"] != "available" for item in contract_reports)
            else "complete"
        )
        self._checkpoint["underlying_archive_hash"] = underlying_archive_hash
        self._checkpoint["derivative_archives"] = derivative_references
        self._checkpoint["contract_reports"] = contract_reports
        self._write_checkpoint()

        requested_days = (self.end_date - self.start_date).days + 1
        actual_days = (
            sorted({timestamp.date().isoformat() for timestamp in underlying.index})
            if not underlying.empty
            else []
        )
        report.update({
            "status": self._checkpoint["status"],
            "underlying": {
                "status": underlying_chunks["status"],
                "archive_hash": underlying_archive_hash,
                "row_count": len(underlying),
                "first_timestamp": (
                    underlying.index.min().isoformat() if not underlying.empty else None
                ),
                "last_timestamp": (
                    underlying.index.max().isoformat() if not underlying.empty else None
                ),
                "observed_trading_dates": actual_days,
                "requested_calendar_days": requested_days,
                "missing_chunks": underlying_chunks["missing_chunks"],
                "timestamp_gaps": underlying_chunks["timestamp_gaps"],
            },
            "derivative_archives": derivative_references,
            "contracts": contract_reports,
            "strike_window": {
                "strike_levels_per_expiry_per_session": self.strike_window,
                "selected_contract_count": self._strike_window_contract_count,
                "failures": self._strike_window_failures,
            },
            "coverage": {
                "schema_version": 1,
                "requested_from_date": self.start_date.isoformat(),
                "requested_to_date": self.end_date.isoformat(),
                "actual_from_date": (
                    underlying.index.min().date().isoformat()
                    if not underlying.empty else None
                ),
                "actual_to_date": (
                    underlying.index.max().date().isoformat()
                    if not underlying.empty else None
                ),
                "observed_session_count": len(actual_days),
                "observed_sessions": actual_days,
                "underlying_status": underlying_chunks["status"],
                "underlying_timestamp_gaps": underlying_chunks["timestamp_gaps"],
                "contract_status_counts": contract_status_counts,
                "contracts": contract_reports,
            },
            "market_data_snapshot_hash": snapshot_hash,
            "provider_error": engine_error,
            "checkpoint_path": str(self.checkpoint_path),
            "network_access": "enabled for provider requests",
        })
        return report
