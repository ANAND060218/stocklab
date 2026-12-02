from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

import numpy as np
import pandas as pd


def frame_fingerprint(frame: pd.DataFrame) -> str:
    digest = hashlib.sha256()
    digest.update(
        json.dumps(
            {
                "columns": list(frame.columns),
                "dtypes": [str(dtype) for dtype in frame.dtypes],
                "index_dtype": str(frame.index.dtype),
                "index_timezone": str(getattr(frame.index, "tz", None)),
                "behavior_flags": {
                    key: frame.attrs.get(key)
                    for key in (
                        "backtest_ignore_missing_volume_conditions",
                        "vwap_requires_futures",
                    )
                },
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    )
    digest.update(pd.util.hash_pandas_object(frame, index=True).to_numpy().tobytes())
    return digest.hexdigest()


def _settings_fingerprint(settings: Any) -> str:
    return hashlib.sha256(
        json.dumps(
            settings,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()


class IndicatorSeriesCache:
    def __init__(self, *, max_bytes: int):
        if max_bytes <= 0:
            raise ValueError("Indicator cache max_bytes must be positive.")
        self.max_bytes = max_bytes
        self._entries: OrderedDict[tuple[str, str, str], tuple[dict[str, pd.Series], int]] = (
            OrderedDict()
        )
        self._bytes = 0
        self.hits = 0
        self.misses = 0

    def get_or_calculate(
        self,
        frame: pd.DataFrame,
        timeframe: str,
        settings: Any,
        calculate: Callable[[], dict[str, pd.Series]],
    ) -> dict[str, pd.Series]:
        key = (
            frame_fingerprint(frame),
            timeframe,
            _settings_fingerprint(settings),
        )
        cached = self._entries.get(key)
        if cached is not None:
            self._entries.move_to_end(key)
            self.hits += 1
            return {name: series.copy() for name, series in cached[0].items()}

        self.misses += 1
        values = calculate()
        stored = {name: series.copy() for name, series in values.items()}
        size = sum(int(series.memory_usage(deep=True)) for series in stored.values())
        if size <= self.max_bytes:
            self._entries[key] = (stored, size)
            self._bytes += size
            while self._bytes > self.max_bytes and self._entries:
                _, (_, removed_size) = self._entries.popitem(last=False)
                self._bytes -= removed_size
        return {name: series.copy() for name, series in stored.items()}

    @property
    def memory_bytes(self) -> int:
        return self._bytes


class SignalMaskCache:
    def __init__(self, *, max_bytes: int):
        if max_bytes <= 0:
            raise ValueError("Signal mask cache max_bytes must be positive.")
        self.max_bytes = max_bytes
        self._entries: OrderedDict[tuple[str, str], tuple[np.ndarray, int]] = (
            OrderedDict()
        )
        self._bytes = 0
        self.hits = 0
        self.misses = 0

    def get_or_calculate(
        self,
        frame: pd.DataFrame,
        conditions: list[dict[str, Any]],
        calculate: Callable[[], np.ndarray],
        *,
        frame_hash: str | None = None,
    ) -> np.ndarray:
        key = (
            frame_hash if frame_hash is not None else frame_fingerprint(frame),
            _settings_fingerprint(conditions),
        )
        cached = self._entries.get(key)
        if cached is not None:
            self._entries.move_to_end(key)
            self.hits += 1
            return cached[0]

        self.misses += 1
        values = np.asarray(calculate(), dtype=np.bool_)
        if values.shape != (len(frame),):
            raise ValueError("Signal mask length must match its candle frame.")
        size = int(values.nbytes)
        if size <= self.max_bytes:
            stored = values.copy()
            stored.setflags(write=False)
            self._entries[key] = (stored, size)
            self._bytes += size
            while self._bytes > self.max_bytes and self._entries:
                _, (_, removed_size) = self._entries.popitem(last=False)
                self._bytes -= removed_size
            return stored
        values.setflags(write=False)
        return values

    @property
    def memory_bytes(self) -> int:
        return self._bytes
