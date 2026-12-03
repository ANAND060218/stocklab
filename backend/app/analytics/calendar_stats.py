"""Calendar and instrument summaries over explicit trade/equity inputs."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date, datetime, time
from itertools import pairwise
from typing import Any, cast
from zoneinfo import ZoneInfo

from .equity import EquityPoint

EXCHANGE_TIMEZONE = ZoneInfo("Asia/Kolkata")


def monthly_stats(trades: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Group trade P&L by ``(year, month)`` and build a nullable year-month matrix."""
    grouped: dict[tuple[int, int], list[float]] = defaultdict(list)
    for trade in trades:
        timestamp = trade_timestamp(trade)
        if timestamp is None:
            raise ValueError("monthly_stats requires an exit_time or timestamp per trade.")
        grouped[(timestamp.year, timestamp.month)].append(trade_pnl(trade))

    year_month: dict[tuple[int, int], dict[str, Any]] = {}
    matrix: dict[int, dict[int, float | None]] = {}
    for year, month in sorted(grouped):
        pnls = grouped[(year, month)]
        wins = sum(pnl > 0 for pnl in pnls)
        year_month[(year, month)] = {
            "trade_count": len(pnls),
            "win_rate_pct": wins / len(pnls) * 100.0 if pnls else None,
            "pnl": sum(pnls) if pnls else None,
        }
        matrix.setdefault(year, {month_number: None for month_number in range(1, 13)})
        matrix[year][month] = sum(pnls) if pnls else None
    return {"year_month": year_month, "matrix": matrix}


def day_of_week_stats(trades: Sequence[Mapping[str, Any]]) -> dict[int, dict[str, Any]]:
    """Return Monday-Friday buckets, including empty weekdays with null metrics."""
    buckets: dict[int, list[float]] = {weekday: [] for weekday in range(5)}
    for trade in trades:
        timestamp = trade_timestamp(trade)
        if timestamp is None:
            raise ValueError("day_of_week_stats requires an exit_time or timestamp per trade.")
        if timestamp.weekday() < 5:
            buckets[timestamp.weekday()].append(trade_pnl(trade))
    return {
        weekday: {
            "trade_count": len(pnls),
            "win_rate_pct": (
                sum(pnl > 0 for pnl in pnls) / len(pnls) * 100.0 if pnls else None
            ),
            "pnl": sum(pnls) if pnls else None,
        }
        for weekday, pnls in buckets.items()
    }


def trade_type_breakdown(trades: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Count strategy types per trade and leg types per leg with explicit denominators."""
    trade_groups: dict[str, int] = defaultdict(int)
    leg_groups: dict[str, int] = defaultdict(int)
    total_legs = 0
    for trade in trades:
        trade_type = trade.get("trade_type")
        trade_groups[str(trade_type) if trade_type is not None else "UNSPECIFIED"] += 1
        legs = trade.get("legs", [])
        if not isinstance(legs, Sequence) or isinstance(legs, (str, bytes)):
            raise TypeError("trade legs must be a sequence when supplied.")
        for leg in legs:
            if not isinstance(leg, Mapping):
                raise TypeError("Each trade leg must be a mapping.")
            label = leg.get("type", leg.get("option_type", leg.get("instrument_type")))
            leg_groups[str(label) if label is not None else "UNSPECIFIED"] += 1
            total_legs += 1
    return {
        "trades": _with_denominator(trade_groups, len(trades)),
        "legs": _with_denominator(leg_groups, total_legs),
    }


def instrument_breakdown(trades: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Aggregate trades by supplied instrument label, excluding unclassified trades."""
    groups: dict[str, list[float]] = defaultdict(list)
    for trade in trades:
        instrument = trade.get("instrument", trade.get("underlying"))
        if instrument is not None:
            groups[str(instrument)].append(trade_pnl(trade))
    denominator = len(trades)
    return {
        instrument: {
            "trade_count": len(pnls),
            "share_pct": len(pnls) / denominator * 100.0 if denominator else None,
            "pnl": sum(pnls) if pnls else None,
            "win_rate_pct": sum(pnl > 0 for pnl in pnls) / len(pnls) * 100.0
            if pnls
            else None,
            "denominator": denominator,
        }
        for instrument, pnls in sorted(groups.items())
    }


def rolling_twenty_day_metrics(
    daily_equity: Sequence[float] | Sequence[EquityPoint],
    *,
    window: int = 20,
    risk_free_rate: float = 0.0,
) -> list[dict[str, Any]]:
    """Return rolling daily Sharpe and drawdown for complete equity windows."""
    if window < 2:
        raise ValueError("window must be at least 2 daily observations.")
    if not math.isfinite(float(risk_free_rate)):
        raise ValueError("risk_free_rate must be finite.")
    values = cast(list[float] | list[EquityPoint], list(daily_equity))
    if len(values) < window:
        return []
    from .performance import daily_performance_metrics

    output: list[dict[str, Any]] = []
    for end in range(window, len(values) + 1):
        subset = values[end - window : end]
        result = daily_performance_metrics(
            subset, risk_free_rate=risk_free_rate
        )
        output.append(
            {
                "start": _equity_timestamp(subset[0]),
                "end": _equity_timestamp(subset[-1]),
                "sharpe_ratio": result["sharpe_ratio"],
                "max_drawdown_pct": result["max_drawdown_pct"],
            }
        )
    return output


def compare_benchmark(
    strategy_equity: Sequence[float] | Sequence[EquityPoint],
    benchmark_equity: Sequence[float] | Sequence[EquityPoint],
    *,
    risk_free_rate: float = 0.0,
    trading_days_per_year: int = 252,
) -> dict[str, float | None]:
    """Compare aligned equity series; alpha is annualized and beta uses sample covariance.

    Returns are simple period returns. Beta and alpha require at least two
    paired returns; beta is undefined when benchmark return variance is zero.
    """
    if not math.isfinite(float(risk_free_rate)):
        raise ValueError("risk_free_rate must be finite.")
    if trading_days_per_year <= 0:
        raise ValueError("trading_days_per_year must be greater than zero.")
    strategy, benchmark = _align_equity(strategy_equity, benchmark_equity)
    strategy_return = _total_return(strategy)
    benchmark_return = _total_return(benchmark)
    strategy_returns = _period_returns(strategy)
    benchmark_returns = _period_returns(benchmark)
    beta = None
    alpha = None
    if len(strategy_returns) >= 2:
        benchmark_mean = sum(benchmark_returns) / len(benchmark_returns)
        strategy_mean = sum(strategy_returns) / len(strategy_returns)
        benchmark_variance = sum(
            (value - benchmark_mean) ** 2 for value in benchmark_returns
        ) / (len(benchmark_returns) - 1)
        if benchmark_variance > 0:
            covariance = sum(
                (left - strategy_mean) * (right - benchmark_mean)
                for left, right in zip(strategy_returns, benchmark_returns)
            ) / (len(strategy_returns) - 1)
            beta = covariance / benchmark_variance
            daily_rf = risk_free_rate / trading_days_per_year
            alpha = sum(
                left - daily_rf - beta * (right - daily_rf)
                for left, right in zip(strategy_returns, benchmark_returns)
            ) / len(strategy_returns) * trading_days_per_year
    return {
        "strategy_return": strategy_return,
        "benchmark_return": benchmark_return,
        "beta": beta,
        "alpha": alpha,
    }


def trade_pnl(trade: Mapping[str, Any]) -> float:
    """Read net trade P&L from a supported ledger field without a zero fallback."""
    for name in ("net_pnl", "pnl", "profit"):
        if name in trade and trade[name] is not None:
            value = trade[name]
            if isinstance(value, bool):
                break
            try:
                result = float(value)
            except (TypeError, ValueError):
                break
            if math.isfinite(result):
                return result
            break
    raise ValueError("Trade must contain finite net_pnl, pnl, or profit.")


def trade_timestamp(trade: Mapping[str, Any]) -> datetime | None:
    """Return the timezone-aware local exit timestamp, if supplied."""
    value = trade.get("exit_time", trade.get("timestamp"))
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Trade timestamps must be timezone-aware.")
        return value.astimezone(EXCHANGE_TIMEZONE)
    if isinstance(value, date):
        return datetime.combine(value, time.min, EXCHANGE_TIMEZONE)
    raise TypeError("Trade exit_time/timestamp must be a date or datetime.")


def _with_denominator(groups: Mapping[str, int], denominator: int) -> dict[str, dict[str, Any]]:
    return {
        label: {
            "count": count,
            "denominator": denominator,
            "share_pct": count / denominator * 100.0 if denominator else None,
        }
        for label, count in sorted(groups.items())
    }


def _equity_value(item: float | EquityPoint) -> float:
    value = item.equity if isinstance(item, EquityPoint) else float(item)
    if not math.isfinite(value):
        raise ValueError("Equity values must be finite.")
    return value


def _equity_timestamp(item: float | EquityPoint) -> datetime | None:
    return item.timestamp if isinstance(item, EquityPoint) else None


def _align_equity(
    strategy: Sequence[float] | Sequence[EquityPoint],
    benchmark: Sequence[float] | Sequence[EquityPoint],
) -> tuple[list[float], list[float]]:
    strategy_points = all(isinstance(item, EquityPoint) for item in strategy)
    benchmark_points = all(isinstance(item, EquityPoint) for item in benchmark)
    if strategy_points != benchmark_points:
        raise TypeError("Strategy and benchmark series must use the same point type.")
    if strategy_points and benchmark_points:
        strategy_timestamps = [
            item.timestamp for item in strategy if isinstance(item, EquityPoint)
        ]
        benchmark_timestamps = [
            item.timestamp for item in benchmark if isinstance(item, EquityPoint)
        ]
        has_strategy_dates = any(value is not None for value in strategy_timestamps)
        has_benchmark_dates = any(value is not None for value in benchmark_timestamps)
        if has_strategy_dates != has_benchmark_dates:
            raise ValueError("Both equity series must provide timestamps or neither may.")
        if not has_strategy_dates:
            if len(strategy) != len(benchmark):
                raise ValueError("Equity series without timestamps must have equal lengths.")
            return (
                [_equity_value(item) for item in strategy],
                [_equity_value(item) for item in benchmark],
            )
        if any(value is None for value in strategy_timestamps + benchmark_timestamps):
            raise ValueError("Timestamped equity series cannot contain missing timestamps.")
        for timestamps in (strategy_timestamps, benchmark_timestamps):
            if any(
                timestamp is not None
                and (timestamp.tzinfo is None or timestamp.utcoffset() is None)
                for timestamp in timestamps
            ):
                raise ValueError("Equity timestamps must be timezone-aware.")
            if any(
                later <= earlier
                for earlier, later in pairwise(timestamps)
                if earlier is not None and later is not None
            ):
                raise ValueError("Equity timestamps must be unique and increasing.")
        strategy_map = {
            item.timestamp: item.equity
            for item in strategy
            if isinstance(item, EquityPoint) and item.timestamp is not None
        }
        benchmark_map = {
            item.timestamp: item.equity
            for item in benchmark
            if isinstance(item, EquityPoint) and item.timestamp is not None
        }
        if any(
            timestamp is not None
            and (timestamp.tzinfo is None or timestamp.utcoffset() is None)
            for timestamp in strategy_timestamps + benchmark_timestamps
        ):
            raise ValueError("Equity timestamps must be timezone-aware.")
        common = sorted(set(strategy_map) & set(benchmark_map))
        return [strategy_map[key] for key in common], [benchmark_map[key] for key in common]
    if any(isinstance(item, EquityPoint) for item in strategy) or any(
        isinstance(item, EquityPoint) for item in benchmark
    ):
        raise TypeError("Strategy and benchmark series cannot mix equity points and numbers.")
    if len(strategy) != len(benchmark):
        raise ValueError("Equity series without timestamps must have equal lengths.")
    return (
        [_equity_value(item) for item in strategy],
        [_equity_value(item) for item in benchmark],
    )


def _total_return(values: Sequence[float]) -> float | None:
    if len(values) < 2 or values[0] == 0:
        return None
    result = values[-1] / values[0] - 1
    if not math.isfinite(result):
        raise ValueError("Total return is outside the finite numeric range.")
    return result


def _period_returns(values: Sequence[float]) -> list[float]:
    returns = []
    for before, after in pairwise(values):
        if before == 0:
            return []
        result = after / before - 1
        if not math.isfinite(result):
            raise ValueError("Equity return is outside the finite numeric range.")
        returns.append(result)
    return returns
