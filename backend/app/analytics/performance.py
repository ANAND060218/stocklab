"""Performance metrics shared by backtests and runtime reporting."""

from __future__ import annotations

import math
from typing import Any


def performance_metrics(
    profits: list[float],
    equity: list[float],
    initial: float,
    *,
    daily_equity: list[float] | None = None,
    trade_durations_seconds: list[float] | None = None,
) -> dict[str, Any]:
    """Return net trade metrics and mark-to-market drawdown from equity samples."""
    values = [float(value) for value in profits]
    wins = [value for value in values if value > 0]
    losses = [value for value in values if value < 0]
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    returns = []
    return_samples = daily_equity if daily_equity is not None else equity
    for before, after in zip(return_samples, return_samples[1:]):  # noqa: RUF007
        if before:
            returns.append((after - before) / before)
    mean_return = sum(returns) / len(returns) if returns else 0.0
    variance = (
        sum((value - mean_return) ** 2 for value in returns) / len(returns)
        if returns else 0.0
    )
    deviation = math.sqrt(variance)
    downside = [min(0.0, value) for value in returns]
    downside_deviation = math.sqrt(
        sum(value * value for value in downside) / len(downside)
    ) if downside else 0.0
    peak = float(initial)
    max_drawdown = 0.0
    for value in equity:
        peak = max(peak, float(value))
        max_drawdown = max(max_drawdown, peak - float(value))
    average_win = sum(wins) / len(wins) if wins else 0.0
    average_loss = abs(sum(losses)) / len(losses) if losses else 0.0
    durations = [float(value) for value in trade_durations_seconds or []]
    return {
        "gross_profit": round(gross_profit, 8),
        "gross_loss": round(gross_loss, 8),
        "profit_factor": round(gross_profit / gross_loss, 8) if gross_loss else (round(gross_profit, 8) if gross_profit else 1.0),
        "expectancy": round(sum(values) / len(values), 8) if values else 0.0,
        "win_rate_pct": round(len(wins) / len(values) * 100.0, 8) if values else 0.0,
        "average_win": round(average_win, 8),
        "average_loss": round(average_loss, 8),
        "risk_reward_ratio": round(average_win / average_loss, 8)
        if average_loss else 0.0,
        "sharpe_ratio": round(mean_return / deviation * math.sqrt(252), 8)
        if deviation else 0.0,
        "sortino_ratio": round(mean_return / downside_deviation * math.sqrt(252), 8)
        if downside_deviation else 0.0,
        "max_drawdown": round(max_drawdown, 8),
        "average_trade_duration_seconds": round(
            sum(durations) / len(durations), 8
        ) if durations else 0.0,
        "trade_duration_count": len(durations),
        "return_frequency": "daily" if daily_equity is not None else "input_interval",
        "drawdown_basis": "mark_to_market_equity",
    }
