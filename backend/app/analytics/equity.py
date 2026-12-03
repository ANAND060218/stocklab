"""Pure equity-curve and drawdown calculations."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

EXCHANGE_TIMEZONE = ZoneInfo("Asia/Kolkata")


@dataclass(frozen=True)
class EquityPoint:
    timestamp: datetime | None
    equity: float
    realized_only_equity: float


@dataclass(frozen=True)
class EquityCurve:
    bars: tuple[EquityPoint, ...]
    daily: tuple[EquityPoint, ...]
    realized_only: tuple[EquityPoint, ...]


@dataclass(frozen=True)
class DrawdownPoint:
    equity: float
    peak: float
    drawdown_amount: float
    drawdown_pct: float | None


@dataclass(frozen=True)
class DrawdownReport:
    points: tuple[DrawdownPoint, ...]
    max_drawdown_amount: float | None
    max_drawdown_pct: float | None
    longest_duration: timedelta | None
    longest_duration_points: int | None
    unrecovered: bool | None
    drawdown_periods: int
    ulcer_index: float | None


def build_mtm_equity(
    initial_capital: float,
    marks: Sequence[tuple[datetime, float, float]],
    *,
    trading_days: Sequence[date] | None = None,
) -> EquityCurve:
    """Build bar equity as capital + cumulative realized + unrealized P&L.

    The daily curve uses the final mark for each local exchange date. When a
    Group 1 calendar's resolved trading dates are supplied, missing dates are
    forward-filled from the preceding available mark. The caller resolves
    reference data so this analytics function performs no I/O.
    """
    _finite(initial_capital, "initial_capital")
    if initial_capital <= 0:
        raise ValueError("initial_capital must be greater than zero.")

    bars: list[EquityPoint] = []
    seen_timestamps: set[datetime] = set()
    previous_timestamp: datetime | None = None
    daily_by_date: dict[date, EquityPoint] = {}
    for timestamp, realized_cum, unrealized in marks:
        if not isinstance(timestamp, datetime):
            raise TypeError("Every equity mark timestamp must be a datetime.")
        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
            raise ValueError("Every equity mark timestamp must be timezone-aware.")
        if previous_timestamp is not None and timestamp <= previous_timestamp:
            raise ValueError("Equity mark timestamps must be strictly increasing.")
        if timestamp in seen_timestamps:
            raise ValueError("Equity mark timestamps must be unique.")
        _finite(realized_cum, "realized_cum")
        _finite(unrealized, "unrealized")
        mtm_equity = initial_capital + realized_cum + unrealized
        realized_equity = initial_capital + realized_cum
        _finite(mtm_equity, "mark-to-market equity")
        _finite(realized_equity, "realized-only equity")
        point = EquityPoint(
            timestamp=timestamp,
            equity=mtm_equity,
            realized_only_equity=realized_equity,
        )
        bars.append(point)
        local_date = timestamp.astimezone(EXCHANGE_TIMEZONE).date()
        daily_by_date[local_date] = point
        seen_timestamps.add(timestamp)
        previous_timestamp = timestamp

    if not daily_by_date:
        return EquityCurve((), (), ())

    if trading_days is None:
        dates = sorted(daily_by_date)
    else:
        first_date = min(daily_by_date)
        last_date = max(daily_by_date)
        dates = list(trading_days)
        if any(day2 <= day1 for day1, day2 in pairwise(dates)):
            raise ValueError("trading_days must be unique and strictly increasing.")
        dates = [day for day in dates if first_date <= day <= last_date]

    daily: list[EquityPoint] = []
    realized_daily: list[EquityPoint] = []
    last_point: EquityPoint | None = None
    for day in dates:
        last_point = daily_by_date.get(day, last_point)
        if last_point is None:
            continue
        day_timestamp = datetime.combine(day, time.min, EXCHANGE_TIMEZONE)
        daily.append(
            EquityPoint(day_timestamp, last_point.equity, last_point.realized_only_equity)
        )
        realized_daily.append(
            EquityPoint(
                day_timestamp,
                last_point.realized_only_equity,
                last_point.realized_only_equity,
            )
        )

    return EquityCurve(tuple(bars), tuple(daily), tuple(realized_daily))


def drawdown_series(equity: Sequence[float] | Sequence[EquityPoint]) -> DrawdownReport:
    """Measure drawdown from each point's running peak, not the final peak.

    Drawdown amount is ``max(peak - equity, 0)``; percent is that amount
    divided by the time-local peak. A period lasts from its peak until recovery,
    or until the final point when unrecovered.
    """
    values: list[tuple[float, datetime | None]] = []
    for point in equity:
        if isinstance(point, EquityPoint):
            value, timestamp = point.equity, point.timestamp
        else:
            if isinstance(point, bool):
                raise TypeError("equity values must be finite numbers.")
            value, timestamp = float(point), None
        _finite(value, "equity")
        if timestamp is not None and (timestamp.tzinfo is None or timestamp.utcoffset() is None):
            raise ValueError("Drawdown timestamps must be timezone-aware.")
        values.append((value, timestamp))
    if not values:
        return DrawdownReport((), None, None, None, None, None, 0, None)
    if any(timestamp is not None for _, timestamp in values) and any(
        timestamp is None for _, timestamp in values
    ):
        raise ValueError("Drawdown points must either all have timestamps or none.")
    timestamps = [timestamp for _, timestamp in values]
    if timestamps[0] is not None and any(
        later <= earlier
        for earlier, later in pairwise(timestamps)
        if earlier is not None and later is not None
    ):
        raise ValueError("Drawdown timestamps must be strictly increasing.")

    peak = values[0][0]
    peak_index = 0
    peak_timestamp = values[0][1]
    points: list[DrawdownPoint] = []
    periods = 0
    active = False
    longest_duration: timedelta | None = None
    longest_points: int | None = None
    longest_unrecovered: bool | None = None
    percentages: list[float] = []
    maximum_amount = 0.0
    maximum_pct: float | None = None

    for index, (value, timestamp) in enumerate(values):
        if value >= peak:
            if active:
                duration, point_count, unrecovered = _period_duration(
                    index, timestamp, peak_index, peak_timestamp, False
                )
                if _duration_is_longer(duration, point_count, longest_duration, longest_points):
                    longest_duration, longest_points, longest_unrecovered = (
                        duration,
                        point_count,
                        unrecovered,
                    )
                active = False
            peak = value
            peak_index = index
            peak_timestamp = timestamp
            amount = 0.0
        else:
            amount = peak - value
            if not active:
                periods += 1
                active = True
        pct = amount / peak * 100.0 if peak > 0 else None
        if pct is not None:
            percentages.append(pct)
            maximum_pct = pct if maximum_pct is None else max(maximum_pct, pct)
        maximum_amount = max(maximum_amount, amount)
        points.append(DrawdownPoint(value, peak, amount, pct))

    if active:
        duration, point_count, unrecovered = _period_duration(
            len(values) - 1,
            values[-1][1],
            peak_index,
            peak_timestamp,
            True,
        )
        if _duration_is_longer(duration, point_count, longest_duration, longest_points):
            longest_duration, longest_points, longest_unrecovered = (
                duration,
                point_count,
                unrecovered,
            )
    ulcer = (
        math.sqrt(sum(value * value for value in percentages) / len(percentages))
        if percentages
        else None
    )
    return DrawdownReport(
        tuple(points),
        maximum_amount,
        maximum_pct,
        longest_duration,
        longest_points,
        longest_unrecovered,
        periods,
        ulcer,
    )


def _period_duration(
    end_index: int,
    end_timestamp: datetime | None,
    start_index: int,
    start_timestamp: datetime | None,
    unrecovered: bool,
) -> tuple[timedelta | None, int, bool]:
    duration = None
    if end_timestamp is not None and start_timestamp is not None:
        duration = end_timestamp - start_timestamp
    return duration, end_index - start_index, unrecovered


def _duration_is_longer(
    duration: timedelta | None,
    point_count: int,
    current_duration: timedelta | None,
    current_points: int | None,
) -> bool:
    if duration is not None and current_duration is not None:
        return duration > current_duration
    if duration is not None:
        return current_duration is None and (current_points is None or point_count > current_points)
    return current_duration is None and (current_points is None or point_count > current_points)


def _finite(value: float, name: str) -> None:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be finite.")
    if not math.isfinite(float(value)):
        raise ValueError(f"{name} must be finite.")
