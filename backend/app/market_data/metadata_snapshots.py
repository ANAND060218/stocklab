"""Immutable content-addressed storage for provider market-metadata snapshots."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from backend.app.core.config import settings


class MarketDataSnapshotError(RuntimeError):
    """Raised when a market-metadata snapshot cannot be read or verified."""


def _canonical_json(payload: dict[str, Any]) -> bytes:
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        default=str,
    ).encode("utf-8")


def snapshot_directory(directory: str | Path | None = None) -> Path:
    if directory is not None:
        return Path(directory)
    return Path(settings.PARQUET_DATA_DIR).expanduser().resolve() / "market_data_snapshots"


def _snapshot_path(snapshot_hash: str, directory: str | Path | None = None) -> Path:
    if not re.fullmatch(r"[a-f0-9]{64}", snapshot_hash):
        raise MarketDataSnapshotError("Market-data snapshot hash must be a SHA-256 digest.")
    return snapshot_directory(directory) / f"{snapshot_hash}.json"


def save_market_data_snapshot(
    payload: dict[str, Any],
    directory: str | Path | None = None,
) -> str:
    encoded = _canonical_json(payload)
    snapshot_hash = hashlib.sha256(encoded).hexdigest()
    destination = _snapshot_path(snapshot_hash, directory)
    destination.parent.mkdir(parents=True, exist_ok=True)

    if destination.exists():
        existing = load_market_data_snapshot(snapshot_hash, directory)
        if _canonical_json(existing) != encoded:
            raise MarketDataSnapshotError(
                f"Existing market-data snapshot {snapshot_hash} failed content verification."
            )
        return snapshot_hash

    document = _canonical_json({"snapshot_hash": snapshot_hash, "payload": payload})
    temporary_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=destination.parent,
            prefix=f".{snapshot_hash}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary_path = temporary.name
            temporary.write(document)
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_path, destination)
    except OSError as exc:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)
        raise MarketDataSnapshotError(
            f"Could not persist market-data snapshot {snapshot_hash}."
        ) from exc
    return snapshot_hash


def load_market_data_snapshot(
    snapshot_hash: str,
    directory: str | Path | None = None,
) -> dict[str, Any]:
    path = _snapshot_path(snapshot_hash, directory)
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise MarketDataSnapshotError(
            f"Market-data snapshot {snapshot_hash} was not found."
        ) from exc
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MarketDataSnapshotError(
            f"Market-data snapshot {snapshot_hash} could not be read."
        ) from exc

    payload = document.get("payload") if isinstance(document, dict) else None
    stored_hash = document.get("snapshot_hash") if isinstance(document, dict) else None
    if not isinstance(payload, dict) or stored_hash != snapshot_hash:
        raise MarketDataSnapshotError(
            f"Market-data snapshot {snapshot_hash} has an invalid envelope."
        )
    actual_hash = hashlib.sha256(_canonical_json(payload)).hexdigest()
    if actual_hash != snapshot_hash:
        raise MarketDataSnapshotError(
            f"Market-data snapshot {snapshot_hash} failed content verification."
        )
    return payload
