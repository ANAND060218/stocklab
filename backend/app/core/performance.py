from __future__ import annotations

import asyncio
import os
import time
from collections import defaultdict, deque
from threading import Lock
from typing import Any


class PerformanceMetrics:
    """Bounded in-process counters and latency samples for the runtime dashboard."""

    def __init__(self, sample_capacity: int = 4096) -> None:
        self._samples: dict[str, deque[float]] = defaultdict(
            lambda: deque(maxlen=sample_capacity)
        )
        self._counters: dict[str, int] = defaultdict(int)
        self._gauges: dict[str, float | int | None] = {}
        self._lock = Lock()

    def record_latency(self, name: str, milliseconds: float) -> None:
        if milliseconds < 0:
            return
        with self._lock:
            self._samples[name].append(milliseconds)

    def increment(self, name: str, amount: int = 1) -> None:
        with self._lock:
            self._counters[name] += amount

    def set_gauge(self, name: str, value: float | int | None) -> None:
        with self._lock:
            self._gauges[name] = value

    @staticmethod
    def _percentile(samples: list[float], percentile: float) -> float | None:
        if not samples:
            return None
        ordered = sorted(samples)
        index = min(len(ordered) - 1, int((len(ordered) - 1) * percentile))
        return round(ordered[index], 3)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            samples = {key: list(values) for key, values in self._samples.items()}
            counters = dict(self._counters)
            gauges = dict(self._gauges)
        return {
            "latencies_ms": {
                name: {
                    "samples": len(values),
                    "p50": self._percentile(values, 0.50),
                    "p95": self._percentile(values, 0.95),
                    "p99": self._percentile(values, 0.99),
                }
                for name, values in samples.items()
            },
            "counters": counters,
            "gauges": gauges,
        }


performance_metrics = PerformanceMetrics()


def _process_memory_bytes() -> int | None:
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class ProcessMemoryCounters(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                    ("PrivateUsage", ctypes.c_size_t),
                ]

            counters = ProcessMemoryCounters()
            counters.cb = ctypes.sizeof(counters)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(
                handle, ctypes.byref(counters), counters.cb
            ):
                return int(counters.WorkingSetSize)
            return None

        with open("/proc/self/statm", encoding="ascii") as statm:
            resident_pages = int(statm.read().split()[1])
        return resident_pages * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError, AttributeError):
        return None


async def monitor_event_loop(interval_seconds: float = 1.0) -> None:
    """Record event-loop lag and process resource samples without blocking the loop."""
    loop = asyncio.get_running_loop()
    expected = loop.time() + interval_seconds
    previous_cpu = time.process_time()
    previous_wall = time.monotonic()
    while True:
        await asyncio.sleep(interval_seconds)
        now = loop.time()
        performance_metrics.record_latency(
            "event_loop_lag", max(0.0, now - expected) * 1000
        )
        expected = now + interval_seconds

        wall_now = time.monotonic()
        cpu_now = time.process_time()
        elapsed = wall_now - previous_wall
        cpu_percent = (cpu_now - previous_cpu) / elapsed * 100 if elapsed > 0 else None
        performance_metrics.set_gauge("process_cpu_percent", cpu_percent)
        performance_metrics.set_gauge("process_memory_bytes", _process_memory_bytes())
        previous_cpu = cpu_now
        previous_wall = wall_now
