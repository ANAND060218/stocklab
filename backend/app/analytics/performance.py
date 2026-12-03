"""Pure performance, trade-statistics, and excursion calculations."""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise
from typing import Any

from .equity import EquityPoint, drawdown_series


@dataclass(frozen=True)
class TradeRecord:
    net_pnl: float
    risk_per_trade: float | None
    duration_seconds: float | None


def daily_performance_metrics(
    daily_equity: Sequence[float] | Sequence[EquityPoint],
    *,
    risk_free_rate: float = 0.0,
    trading_days_per_year: int = 252,
) -> dict[str, Any]:
    """Calculate daily MTM returns and equity drawdown statistics.

    Sharpe is ``mean(r - rf/252) / sample_std(r, ddof=1) * sqrt(252)``.
    Sortino uses the RMS of returns below the same daily target. CAGR uses
    elapsed calendar days; Calmar and recovery factor are undefined when their
    drawdown denominators are zero.
    """
    _finite(risk_free_rate, "risk_free_rate")
    if trading_days_per_year <= 0:
        raise ValueError("trading_days_per_year must be greater than zero.")
    values, timestamps = _equity_values(daily_equity)
    if len(values) > 1 and any(
        later is not None and earlier is not None and later <= earlier
        for earlier, later in pairwise(timestamps)
    ):
        raise ValueError("Daily equity timestamps must be strictly increasing.")
    returns: list[float] = []
    valid_returns = True
    for before, after in pairwise(values):
        if before == 0:
            valid_returns = False
            break
        returns.append(_finite(after / before - 1, "daily return"))

    target = risk_free_rate / trading_days_per_year
    sharpe = None
    sortino = None
    if valid_returns and len(returns) >= 2:
        deviation = statistics.stdev(returns)
        if deviation > 0:
            excess_mean = sum(value - target for value in returns) / len(returns)
            sharpe = excess_mean / deviation * math.sqrt(trading_days_per_year)
        downside_deviation = math.sqrt(
            sum(min(value - target, 0.0) ** 2 for value in returns) / len(returns)
        )
        if downside_deviation > 0:
            excess_mean = sum(value - target for value in returns) / len(returns)
            sortino = excess_mean / downside_deviation * math.sqrt(trading_days_per_year)

    drawdown = drawdown_series(_drawdown_input(daily_equity))
    cagr = _cagr(values, timestamps)
    max_drawdown_fraction = (
        drawdown.max_drawdown_pct / 100.0
        if drawdown.max_drawdown_pct is not None
        else None
    )
    calmar = (
        cagr / max_drawdown_fraction
        if cagr is not None and max_drawdown_fraction not in (None, 0.0)
        else None
    )
    recovery_factor = (
        (values[-1] - values[0]) / drawdown.max_drawdown_amount
        if len(values) >= 2
        and drawdown.max_drawdown_amount is not None
        and drawdown.max_drawdown_amount > 0
        else None
    )
    return {
        "risk_free_rate": risk_free_rate,
        "risk_free_rate_per_period": target,
        "trading_days_per_year": trading_days_per_year,
        "return_frequency": "daily",
        "return_count": len(returns) if valid_returns else None,
        "equity_point_count": len(values),
        "sharpe_ratio": sharpe,
        "sortino_ratio": sortino,
        "cagr": cagr,
        "calmar_ratio": calmar,
        "recovery_factor": recovery_factor,
        "max_drawdown_amount": drawdown.max_drawdown_amount,
        "max_drawdown_pct": drawdown.max_drawdown_pct,
        "longest_duration": drawdown.longest_duration,
        "longest_duration_points": drawdown.longest_duration_points,
        "unrecovered": drawdown.unrecovered,
        "drawdown_periods": drawdown.drawdown_periods,
        "ulcer_index": drawdown.ulcer_index,
        "drawdown_basis": "mark_to_market_equity",
    }


def calculate_trade_stats(
    trades: Sequence[Mapping[str, Any] | float],
    *,
    total_period_seconds: float | None = None,
) -> dict[str, Any]:
    """Calculate trade outcomes, risk-normalized expectancy, streaks and exposure.

    Zero-P&L trades are neutral: they neither extend nor break a current
    winning/losing streak. Exposure is total supplied trade duration divided
    by the explicitly supplied observation period.
    """
    if total_period_seconds is not None:
        _finite(total_period_seconds, "total_period_seconds")
        if total_period_seconds <= 0:
            raise ValueError("total_period_seconds must be greater than zero.")
    records = [_trade_record(trade) for trade in trades]
    pnl_values = [record.net_pnl for record in records]
    wins = [value for value in pnl_values if value > 0]
    losses = [value for value in pnl_values if value < 0]
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    count = len(pnl_values)
    profit_factor_infinite = bool(gross_profit > 0 and gross_loss == 0)
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else None
    expectancy = sum(pnl_values) / count if count else None
    average_win = sum(wins) / len(wins) if wins else None
    average_loss = abs(sum(losses)) / len(losses) if losses else None
    payoff_ratio = (
        average_win / average_loss
        if average_win is not None and average_loss not in (None, 0)
        else None
    )
    risk_values = [record.risk_per_trade for record in records]
    expectancy_r = None
    risk_pairs = [
        (pnl, risk)
        for pnl, risk in zip(pnl_values, risk_values)
        if risk is not None and risk > 0
    ]
    if count and len(risk_pairs) == count:
        expectancy_r = sum(pnl / risk for pnl, risk in risk_pairs) / count
    sqn = None
    if count >= 2:
        pnl_deviation = statistics.stdev(pnl_values)
        if pnl_deviation > 0:
            sqn = math.sqrt(count) * statistics.mean(pnl_values) / pnl_deviation
    max_wins, max_losses = _streaks(pnl_values)
    durations = [record.duration_seconds for record in records]
    known_durations = [value for value in durations if value is not None]
    average_duration = (
        sum(known_durations) / len(known_durations) if known_durations else None
    )
    exposure = None
    if total_period_seconds is not None and count and all(
        duration is not None for duration in durations
    ):
        exposure = sum(value for value in durations if value is not None) / total_period_seconds * 100
    return {
        "trade_count": count,
        "gross_profit": gross_profit,
        "gross_loss": gross_loss,
        "profit_factor": profit_factor,
        "profit_factor_infinite": profit_factor_infinite,
        "win_rate_pct": len(wins) / count * 100 if count else None,
        "average_win": average_win,
        "average_loss": average_loss,
        "payoff_ratio": payoff_ratio,
        "expectancy": expectancy,
        "expectancy_R": expectancy_r,
        "sqn": sqn,
        "max_consecutive_wins": max_wins,
        "max_consecutive_losses": max_losses,
        "exposure_time_pct": exposure,
        "average_duration_seconds": average_duration,
        "duration_count": len(known_durations),
    }


def trade_mae_mfe(
    price_path: Sequence[float],
    *,
    risk_per_trade: float | None = None,
) -> dict[str, float | None]:
    """Return max adverse/favorable P&L excursions and their R multiples.

    MAE is the positive magnitude of the minimum path P&L; MFE is the maximum
    positive path P&L. R values divide those magnitudes by known positive risk.
    """
    if risk_per_trade is not None:
        _finite(risk_per_trade, "risk_per_trade")
        if risk_per_trade <= 0:
            raise ValueError("risk_per_trade must be greater than zero.")
    values = [_finite(value, "price_path value") for value in price_path]
    if not values:
        return {"mae": None, "mfe": None, "mae_R": None, "mfe_R": None}
    mae = max(0.0, -min(values))
    mfe = max(0.0, max(values))
    return {
        "mae": mae,
        "mfe": mfe,
        "mae_R": mae / risk_per_trade if risk_per_trade is not None else None,
        "mfe_R": mfe / risk_per_trade if risk_per_trade is not None else None,
    }


def mae_mfe_summary(
    trades: Sequence[Mapping[str, Any]],
    *,
    stop_threshold: float,
) -> dict[str, Any]:
    """Summarize excursions and winning trades whose MAE exceeded a stop threshold."""
    threshold = _finite(stop_threshold, "stop_threshold")
    if threshold < 0:
        raise ValueError("stop_threshold must be non-negative.")
    rows = []
    for trade in trades:
        if "price_path" not in trade:
            raise ValueError("Each trade must supply a price_path.")
        row = trade_mae_mfe(
            trade["price_path"], risk_per_trade=trade.get("risk_per_trade")
        )
        rows.append((trade, row))
    winners = [
        (trade, row) for trade, row in rows
        if _trade_record(trade).net_pnl > 0 and row["mae"] is not None
    ]
    winning_maes = [row["mae"] for _, row in winners if row["mae"] is not None]
    mae_values = [row["mae"] for _, row in rows if row["mae"] is not None]
    mfe_values = [row["mfe"] for _, row in rows if row["mfe"] is not None]
    mae_r_values = [row["mae_R"] for _, row in rows if row["mae_R"] is not None]
    mfe_r_values = [row["mfe_R"] for _, row in rows if row["mfe_R"] is not None]
    exceeds = sum(value > threshold for value in winning_maes)
    return {
        "trade_count": len(rows),
        "winning_trades": len(winners),
        "average_mae": (
            sum(mae_values) / len(mae_values)
            if mae_values
            else None
        ),
        "average_mfe": (
            sum(mfe_values) / len(mfe_values)
            if mfe_values
            else None
        ),
        "average_mae_R": sum(mae_r_values) / len(mae_r_values) if mae_r_values else None,
        "average_mfe_R": sum(mfe_r_values) / len(mfe_r_values) if mfe_r_values else None,
        "stop_threshold": threshold,
        "wins_exceeding_stop_threshold_pct": (
            exceeds / len(winners) * 100 if winners else None
        ),
    }


def performance_metrics(
    profits: list[float],
    equity: list[float],
    initial: float,
    *,
    daily_equity: list[float] | None = None,
    trade_durations_seconds: list[float] | None = None,
) -> dict[str, Any]:
    """Backward-compatible adapter for historical backtest analytics callers."""
    trade_stats = calculate_trade_stats(profits)
    if trade_durations_seconds is not None:
        durations = [_finite(value, "trade duration") for value in trade_durations_seconds]
        if any(value < 0 for value in durations):
            raise ValueError("Trade durations must be non-negative.")
        average_duration = sum(durations) / len(durations) if durations else None
        duration_count = len(durations)
    else:
        average_duration = None
        duration_count = 0
    equity_values = [float(value) for value in equity]
    drawdown_values = (
        equity_values
        if equity_values and equity_values[0] == float(initial)
        else [float(initial), *equity_values]
    )
    drawdown = drawdown_series(drawdown_values)
    daily_metrics = daily_performance_metrics(
        daily_equity if daily_equity is not None else drawdown_values
    )
    return {
        "gross_profit": trade_stats["gross_profit"],
        "gross_loss": trade_stats["gross_loss"],
        "profit_factor": trade_stats["profit_factor"],
        "profit_factor_infinite": trade_stats["profit_factor_infinite"],
        "expectancy": trade_stats["expectancy"],
        "win_rate_pct": trade_stats["win_rate_pct"],
        "average_win": trade_stats["average_win"],
        "average_loss": trade_stats["average_loss"],
        "risk_reward_ratio": trade_stats["payoff_ratio"],
        "sharpe_ratio": daily_metrics["sharpe_ratio"],
        "sortino_ratio": daily_metrics["sortino_ratio"],
        "cagr": daily_metrics["cagr"],
        "calmar_ratio": daily_metrics["calmar_ratio"],
        "recovery_factor": daily_metrics["recovery_factor"],
        "max_drawdown": drawdown.max_drawdown_amount,
        "max_drawdown_pct": drawdown.max_drawdown_pct,
        "average_trade_duration_seconds": average_duration,
        "trade_duration_count": duration_count,
        "return_frequency": "daily" if daily_equity is not None else "input_interval",
        "drawdown_basis": "mark_to_market_equity",
    }


def _trade_record(trade: Mapping[str, Any] | float) -> TradeRecord:
    if isinstance(trade, Mapping):
        value = next(
            (trade[key] for key in ("net_pnl", "pnl", "profit") if key in trade and trade[key] is not None),
            None,
        )
        if value is None:
            raise ValueError("Trade must contain finite net_pnl, pnl, or profit.")
        pnl = _finite(value, "net_pnl")
        risk = trade.get("risk_per_trade")
        duration = trade.get("duration_seconds")
        if duration is None and trade.get("entry_time") is not None and trade.get("exit_time") is not None:
            start = _aware_datetime(trade["entry_time"], "entry_time")
            end = _aware_datetime(trade["exit_time"], "exit_time")
            duration = (end - start).total_seconds()
        risk_value = _finite(risk, "risk_per_trade") if risk is not None else None
        duration_value = _finite(duration, "duration_seconds") if duration is not None else None
    else:
        pnl = _finite(trade, "net_pnl")
        risk_value = None
        duration_value = None
    if risk_value is not None and risk_value < 0:
        raise ValueError("risk_per_trade must be non-negative.")
    if duration_value is not None and duration_value < 0:
        raise ValueError("duration_seconds must be non-negative.")
    return TradeRecord(pnl, risk_value, duration_value)


def _streaks(values: Sequence[float]) -> tuple[int, int]:
    current_side = 0
    current_count = 0
    max_wins = 0
    max_losses = 0
    for value in values:
        side = 1 if value > 0 else -1 if value < 0 else 0
        if side == 0:
            continue
        if side == current_side:
            current_count += 1
        else:
            current_side = side
            current_count = 1
        if side > 0:
            max_wins = max(max_wins, current_count)
        else:
            max_losses = max(max_losses, current_count)
    return max_wins, max_losses


def _equity_values(
    series: Sequence[float] | Sequence[EquityPoint],
) -> tuple[list[float], list[datetime | None]]:
    values: list[float] = []
    timestamps: list[datetime | None] = []
    for item in series:
        if isinstance(item, EquityPoint):
            value, timestamp = item.equity, item.timestamp
        else:
            value, timestamp = _equity_tuple(item)
        values.append(_finite(value, "equity"))
        if timestamp is not None and (timestamp.tzinfo is None or timestamp.utcoffset() is None):
            raise ValueError("Equity timestamps must be timezone-aware.")
        timestamps.append(timestamp)
    if any(value is not None for value in timestamps) and any(
        value is None for value in timestamps
    ):
        raise ValueError("Equity series must either provide timestamps for every point or none.")
    return values, timestamps


def _equity_tuple(item: Any) -> tuple[float, datetime | None]:
    if isinstance(item, (tuple, list)) and len(item) == 2:
        timestamp, value = item
        if not isinstance(timestamp, datetime):
            raise TypeError("Timestamped equity points must begin with a datetime.")
        return value, timestamp
    return item, None


def _drawdown_input(
    series: Sequence[float] | Sequence[EquityPoint],
) -> Sequence[float] | Sequence[EquityPoint]:
    if len(series) > 0 and isinstance(series[0], (tuple, list)):
        values, timestamps = _equity_values(series)
        return [
            EquityPoint(timestamp, value, value)
            for value, timestamp in zip(values, timestamps)
            if timestamp is not None
        ]
    return series


def _cagr(values: Sequence[float], timestamps: Sequence[datetime | None]) -> float | None:
    if len(values) < 2 or values[0] <= 0 or values[-1] <= 0:
        return None
    start, end = timestamps[0], timestamps[-1]
    if start is None or end is None:
        return None
    elapsed_days = (end - start).total_seconds() / 86400
    if elapsed_days <= 0:
        return None
    try:
        return _finite((values[-1] / values[0]) ** (365.0 / elapsed_days) - 1, "CAGR")
    except OverflowError as exc:
        raise ValueError("CAGR is outside the finite numeric range.") from exc


def _aware_datetime(value: Any, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be a timezone-aware datetime.")
    return value


def _finite(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be a finite number.")
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite number.") from exc
    if not math.isfinite(result):
        raise ValueError(f"{name} must be a finite number.")
    return result
