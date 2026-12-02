"""Content-addressed local Parquet archives for historical candle data."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
from collections import OrderedDict
from datetime import date
from pathlib import Path
from threading import RLock
from typing import Any

import numpy as np
import pandas as pd
import pyarrow as pa

from backend.app.core.config import settings


class CandleArchiveError(RuntimeError):
    """Raised when a candle archive is missing, malformed, or unverifiable."""


ARCHIVE_SCHEMA_VERSION = 1


def _archive_directory(directory: str | Path | None = None) -> Path:
    if directory is not None:
        return Path(directory)
    return Path(settings.PARQUET_DATA_DIR).expanduser().resolve() / "candle_archives"


def _archive_path(archive_hash: str, suffix: str, directory: str | Path | None = None) -> Path:
    if not re.fullmatch(r"[a-f0-9]{64}", archive_hash):
        raise CandleArchiveError("Candle archive hash must be a SHA-256 digest.")
    return _archive_directory(directory) / f"{archive_hash}.{suffix}"


def _normalize_frame(frame: pd.DataFrame) -> pd.DataFrame:
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise CandleArchiveError("Cannot archive an empty or invalid candle frame.")
    if isinstance(frame.index, pd.DatetimeIndex):
        normalized = frame.copy().reset_index()
        timestamp_column = frame.index.name or "index"
        if timestamp_column not in normalized.columns:
            timestamp_column = normalized.columns[0]
        normalized = normalized.rename(columns={timestamp_column: "timestamp"})
    elif "timestamp" in frame.columns:
        normalized = frame.copy()
    else:
        raise CandleArchiveError("Candle frame must have a DatetimeIndex or timestamp column.")
    if list(normalized.columns).count("timestamp") != 1:
        raise CandleArchiveError("Candle frame must contain exactly one timestamp column.")
    timestamps = pd.to_datetime(normalized["timestamp"], utc=True, errors="coerce")
    if timestamps.isna().any():
        raise CandleArchiveError("Candle frame contains an invalid timestamp.")
    normalized["timestamp"] = timestamps
    normalized = normalized.sort_values("timestamp", kind="stable").reset_index(drop=True)
    if normalized["timestamp"].duplicated().any():
        raise CandleArchiveError("Candle frame contains duplicate timestamps.")
    return normalized


def _json_value(value: Any) -> Any:
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float):
        if math.isnan(value):
            return None
        if not math.isfinite(value):
            raise CandleArchiveError("Candle frame contains a non-finite numeric value.")
        return value
    if isinstance(value, (str, int, bool)):
        return value
    if pd.isna(value):
        return None
    return str(value)


def _fingerprint_payload(
    frame: pd.DataFrame,
    *,
    instrument_key: str,
    timeframe: str,
    from_date: str,
    to_date: str,
    provider: str,
) -> dict[str, Any]:
    normalized = _normalize_frame(frame)
    records = [
        [_json_value(value) for value in row]
        for row in normalized.itertuples(index=False, name=None)
    ]
    return {
        "schema_version": ARCHIVE_SCHEMA_VERSION,
        "instrument_key": instrument_key,
        "timeframe": timeframe,
        "from_date": from_date,
        "to_date": to_date,
        "provider": provider,
        "columns": list(normalized.columns),
        "rows": records,
    }


def _hash_payload(payload: dict[str, Any]) -> str:
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.stem}.",
            suffix=f".{path.suffix.lstrip('.')}.tmp",
            delete=False,
        ) as temporary:
            temporary_path = temporary.name
            temporary.write(data)
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_path, path)
    except OSError as exc:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)
        raise CandleArchiveError(f"Could not persist candle archive file {path.name}.") from exc


def save_candle_archive(
    frame: pd.DataFrame,
    *,
    instrument_key: str,
    timeframe: str,
    from_date: str,
    to_date: str,
    provider: str,
    directory: str | Path | None = None,
) -> str:
    """Persist candle content under a hash that covers its identity and payload."""
    instrument_key = str(instrument_key).strip()
    timeframe = str(timeframe).strip()
    provider = str(provider).strip()
    try:
        start = date.fromisoformat(from_date)
        end = date.fromisoformat(to_date)
    except ValueError as exc:
        raise CandleArchiveError("Candle archive dates must use YYYY-MM-DD.") from exc
    if not instrument_key or not timeframe or not provider or start > end:
        raise CandleArchiveError("Candle archive identity or date range is invalid.")

    normalized = _normalize_frame(frame)
    trading_dates = normalized["timestamp"].dt.tz_convert("Asia/Kolkata").dt.date
    if ((trading_dates < start) | (trading_dates > end)).any():
        raise CandleArchiveError(
            "Candle frame contains timestamps outside the declared archive date range."
        )
    payload = _fingerprint_payload(
        normalized,
        instrument_key=instrument_key,
        timeframe=timeframe,
        from_date=start.isoformat(),
        to_date=end.isoformat(),
        provider=provider,
    )
    archive_hash = _hash_payload(payload)
    parquet_path = _archive_path(archive_hash, "parquet", directory)
    manifest_path = _archive_path(archive_hash, "json", directory)
    if parquet_path.exists() or manifest_path.exists():
        load_candle_archive(archive_hash, directory=directory)
        return archive_hash

    parquet_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=parquet_path.parent,
            prefix=f".{archive_hash}.",
            suffix=".parquet.tmp",
            delete=False,
        ) as temporary:
            temporary_path = temporary.name
        normalized.to_parquet(temporary_path, index=False)
        os.replace(temporary_path, parquet_path)
    except (OSError, ImportError, TypeError, ValueError, pa.ArrowException) as exc:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)
        raise CandleArchiveError(
            f"Could not write Parquet candle archive {archive_hash}."
        ) from exc

    manifest = {
        "archive_hash": archive_hash,
        "schema_version": ARCHIVE_SCHEMA_VERSION,
        "instrument_key": instrument_key,
        "timeframe": timeframe,
        "from_date": start.isoformat(),
        "to_date": end.isoformat(),
        "provider": provider,
        "columns": payload["columns"],
        "row_count": len(normalized),
        "parquet_file": parquet_path.name,
    }
    _write_atomic(
        manifest_path,
        json.dumps(manifest, sort_keys=True, indent=2).encode("utf-8"),
    )
    return archive_hash


def load_candle_archive(
    archive_hash: str,
    *,
    expected_instrument_key: str | None = None,
    expected_timeframe: str | None = None,
    expected_from_date: str | None = None,
    expected_to_date: str | None = None,
    directory: str | Path | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Load and verify an archive, optionally requiring an exact request identity."""
    manifest_path = _archive_path(archive_hash, "json", directory)
    parquet_path = _archive_path(archive_hash, "parquet", directory)
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise CandleArchiveError(f"Candle archive {archive_hash} is missing.") from exc
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CandleArchiveError(f"Candle archive manifest {archive_hash} is unreadable.") from exc
    if not isinstance(manifest, dict) or manifest.get("archive_hash") != archive_hash:
        raise CandleArchiveError(f"Candle archive manifest {archive_hash} is invalid.")
    if manifest.get("schema_version") != ARCHIVE_SCHEMA_VERSION:
        raise CandleArchiveError(f"Candle archive {archive_hash} uses an unsupported schema.")
    expected = {
        "instrument_key": expected_instrument_key,
        "timeframe": expected_timeframe,
        "from_date": expected_from_date,
        "to_date": expected_to_date,
    }
    for field, value in expected.items():
        if value is not None and manifest.get(field) != value:
            raise CandleArchiveError(
                f"Candle archive {archive_hash} {field} does not match the backtest request."
            )
    try:
        frame = pd.read_parquet(parquet_path)
    except FileNotFoundError as exc:
        raise CandleArchiveError(f"Candle archive data file {archive_hash} is missing.") from exc
    except (OSError, ImportError, TypeError, ValueError, pa.ArrowException) as exc:
        raise CandleArchiveError(f"Candle archive data file {archive_hash} is unreadable.") from exc
    try:
        payload = _fingerprint_payload(
            frame,
            instrument_key=str(manifest["instrument_key"]),
            timeframe=str(manifest["timeframe"]),
            from_date=str(manifest["from_date"]),
            to_date=str(manifest["to_date"]),
            provider=str(manifest["provider"]),
        )
    except (KeyError, CandleArchiveError) as exc:
        raise CandleArchiveError(f"Candle archive {archive_hash} has invalid candle data.") from exc
    if _hash_payload(payload) != archive_hash:
        raise CandleArchiveError(
            f"Candle archive {archive_hash} fingerprint mismatch; replay was stopped."
        )
    if len(frame) != manifest.get("row_count") or list(frame.columns) != manifest.get("columns"):
        raise CandleArchiveError(f"Candle archive {archive_hash} does not match its manifest.")
    normalized = _normalize_frame(frame)
    normalized["timestamp"] = pd.to_datetime(normalized["timestamp"], utc=True).dt.tz_convert(
        "Asia/Kolkata"
    )
    result = normalized.set_index("timestamp")
    result.index.name = "timestamp"
    return result, manifest


def inspect_candle_archive(
    archive_hash: str,
    *,
    directory: str | Path | None = None,
) -> tuple[dict[str, Any], int]:
    """Read archive identity and stored bytes without claiming content verification."""
    manifest_path = _archive_path(archive_hash, "json", directory)
    parquet_path = _archive_path(archive_hash, "parquet", directory)
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        parquet_size = parquet_path.stat().st_size
    except FileNotFoundError as exc:
        raise CandleArchiveError(f"Candle archive {archive_hash} is missing.") from exc
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CandleArchiveError(f"Candle archive {archive_hash} is unreadable.") from exc
    if not isinstance(manifest, dict) or manifest.get("archive_hash") != archive_hash:
        raise CandleArchiveError(f"Candle archive manifest {archive_hash} is invalid.")
    if manifest.get("schema_version") != ARCHIVE_SCHEMA_VERSION:
        raise CandleArchiveError(f"Candle archive {archive_hash} uses an unsupported schema.")
    return manifest, parquet_size


class CandleArchiveFrameCache:
    """Bounded, content-verified in-memory cache for archived candle frames."""

    def __init__(
        self,
        *,
        max_memory_bytes: int,
        directory: str | Path | None = None,
    ) -> None:
        if isinstance(max_memory_bytes, bool) or max_memory_bytes < 0:
            raise ValueError("max_memory_bytes must be a non-negative integer.")
        self.directory = Path(directory) if directory is not None else None
        self._max_memory_bytes = int(max_memory_bytes)
        self._frames: OrderedDict[
            tuple[str, str],
            tuple[pd.DataFrame, dict[str, Any], int],
        ] = OrderedDict()
        self._memory_bytes = 0
        self._loads = 0
        self._verifications = 0
        self._hits = 0
        self._evictions = 0
        self._lock = RLock()

    @property
    def max_memory_bytes(self) -> int:
        return self._max_memory_bytes

    @property
    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "loads": self._loads,
                "verifications": self._verifications,
                "hits": self._hits,
                "evictions": self._evictions,
                "memory_bytes": self._memory_bytes,
                "max_memory_bytes": self._max_memory_bytes,
            }

    def set_max_memory_bytes(self, max_memory_bytes: int) -> None:
        if isinstance(max_memory_bytes, bool) or max_memory_bytes < 0:
            raise ValueError("max_memory_bytes must be a non-negative integer.")
        with self._lock:
            self._max_memory_bytes = int(max_memory_bytes)
            self._evict_until_within_limit()

    def load(
        self,
        archive_hash: str,
        *,
        expected_instrument_key: str | None = None,
        expected_timeframe: str | None = None,
        expected_from_date: str | None = None,
        expected_to_date: str | None = None,
        directory: str | Path | None = None,
    ) -> tuple[pd.DataFrame, dict[str, Any]]:
        archive_directory = (
            Path(directory)
            if directory is not None
            else self.directory
        )
        resolved_directory = str(_archive_directory(archive_directory).resolve())
        key = (resolved_directory, archive_hash)
        expected = {
            "instrument_key": expected_instrument_key,
            "timeframe": expected_timeframe,
            "from_date": expected_from_date,
            "to_date": expected_to_date,
        }
        with self._lock:
            cached = self._frames.get(key)
            if cached is not None:
                frame, manifest, _ = cached
                for field, value in expected.items():
                    if value is not None and manifest.get(field) != value:
                        raise CandleArchiveError(
                            f"Candle archive {archive_hash} {field} does not match "
                            "the backtest request."
                        )
                self._frames.move_to_end(key)
                self._hits += 1
                return frame, dict(manifest)

            frame, manifest = load_candle_archive(
                archive_hash,
                expected_instrument_key=expected_instrument_key,
                expected_timeframe=expected_timeframe,
                expected_from_date=expected_from_date,
                expected_to_date=expected_to_date,
                directory=archive_directory,
            )
            self._loads += 1
            self._verifications += 1
            frame_bytes = int(frame.memory_usage(index=True, deep=True).sum())
            if frame_bytes <= self._max_memory_bytes:
                while (
                    self._frames
                    and self._memory_bytes + frame_bytes > self._max_memory_bytes
                ):
                    self._evict_oldest()
                self._frames[key] = (frame, dict(manifest), frame_bytes)
                self._memory_bytes += frame_bytes
            return frame, manifest

    def _evict_oldest(self) -> None:
        _, (_, _, frame_bytes) = self._frames.popitem(last=False)
        self._memory_bytes -= frame_bytes
        self._evictions += 1

    def _evict_until_within_limit(self) -> None:
        while self._frames and self._memory_bytes > self._max_memory_bytes:
            self._evict_oldest()
