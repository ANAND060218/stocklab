"""Pure robustness helpers with injected execution runners."""

from __future__ import annotations

import copy
import itertools
import math
import random
from collections.abc import Callable, Mapping, Sequence
from typing import Any, cast

from .calendar_stats import trade_pnl, trade_timestamp
from .equity import drawdown_series

MetricsRunner = Callable[..., Mapping[str, Any]]


def walk_forward(
    run_fn: MetricsRunner,
    df: Any,
    config: Mapping[str, Any],
    splits: int | Sequence[tuple[int, int, int, int] | Mapping[str, int]],
    *,
    mode: str,
) -> list[dict[str, Any]]:
    """Run chronological in/out-of-sample windows using an injected runner.

    Explicit split tuples are ``(train_start, train_end, test_start, test_end)``.
    Integer splits create consecutive test blocks; anchored training always
    starts at row zero, while rolling training uses one test-block of history.
    """
    if mode not in {"rolling", "anchored"}:
        raise ValueError("mode must be 'rolling' or 'anchored'.")
    if isinstance(splits, bool):
        raise TypeError("splits must be an integer count or a sequence of bounds.")
    length = _data_length(df)
    if isinstance(splits, int):
        if splits <= 0:
            raise ValueError("splits must be greater than zero.")
        block = length // (splits + 1)
        if block <= 0:
            raise ValueError("data must contain at least splits + 1 rows.")
        bounds = []
        for index in range(splits):
            test_start = block * (index + 1)
            test_end = length if index == splits - 1 else min(length, test_start + block)
            train_end = test_start
            train_start = 0 if mode == "anchored" else max(0, train_end - block)
            bounds.append((train_start, train_end, test_start, test_end))
    else:
        bounds = [_split_bounds(split) for split in splits]

    results: list[dict[str, Any]] = []
    for window, (train_start, train_end, test_start, test_end) in enumerate(bounds):
        if not (
            0 <= train_start < train_end <= test_start < test_end <= length
        ):
            raise ValueError(f"Invalid chronological split bounds: {bounds[window]!r}.")
        in_sample = _run_metrics(
            run_fn, _slice_data(df, train_start, train_end), copy.deepcopy(dict(config))
        )
        out_of_sample = _run_metrics(
            run_fn, _slice_data(df, test_start, test_end), copy.deepcopy(dict(config))
        )
        results.append(
            {
                "window": window,
                "train_bounds": (train_start, train_end),
                "test_bounds": (test_start, test_end),
                "in_sample": in_sample,
                "out_of_sample": out_of_sample,
            }
        )
    return results


def monte_carlo(
    trade_pnls: Sequence[float],
    *,
    initial_equity: float,
    ruin_threshold: float | None = None,
    n: int = 5000,
    seed: int,
    block_size: int | None = None,
) -> dict[str, Any]:
    """Bootstrap trade P&Ls and return 5/50/95 percentile risk summaries.

    Ruin is the fraction of simulated paths whose equity reaches or falls below
    ``ruin_threshold`` at any point. ``block_size`` preserves contiguous trade
    order within sampled blocks; the default resamples individual trades.
    """
    _finite(initial_equity, "initial_equity")
    if initial_equity <= 0:
        raise ValueError("initial_equity must be greater than zero.")
    if ruin_threshold is not None:
        _finite(ruin_threshold, "ruin_threshold")
    if type(n) is not int or n <= 0:
        raise ValueError("n must be greater than zero.")
    if block_size is not None and (type(block_size) is not int or block_size <= 0):
        raise ValueError("block_size must be greater than zero when supplied.")
    values = [_finite(value, "trade_pnl") for value in trade_pnls]
    if not values:
        return {
            "simulations": n,
            "seed": seed,
            "block_size": block_size or 1,
            "final_equity_percentiles": None,
            "max_drawdown_pct_percentiles": None,
            "probability_of_ruin": None,
        }

    rng = random.Random(seed)
    size = block_size or 1
    finals: list[float] = []
    drawdowns: list[float] = []
    ruined = 0
    for _ in range(n):
        sample = _bootstrap_sample(values, rng, size)
        equity_path: list[float] = [initial_equity]
        current = initial_equity
        breached = ruin_threshold is not None and current <= ruin_threshold
        for pnl in sample:
            current += pnl
            equity_path.append(current)
            if ruin_threshold is not None and current <= ruin_threshold:
                breached = True
        finals.append(current)
        drawdown = drawdown_series(equity_path)
        drawdowns.append(
            drawdown.max_drawdown_pct
            if drawdown.max_drawdown_pct is not None
            else 0.0
        )
        ruined += int(breached)
    return {
        "simulations": n,
        "seed": seed,
        "block_size": size,
        "final_equity_percentiles": _percentile_band(finals),
        "max_drawdown_pct_percentiles": _percentile_band(drawdowns),
        "probability_of_ruin": ruined / n if ruin_threshold is not None else None,
    }


def parameter_sensitivity(
    run_fn: MetricsRunner,
    config: Mapping[str, Any],
    param_grid: Mapping[str, Sequence[Any]],
    *,
    metric: str = "sharpe_ratio",
) -> dict[str, Any]:
    """Evaluate every parameter combination and score best-point neighbors.

    The plateau score is the fraction of one-grid-step neighbors of the best
    configuration whose selected metric is within 20% of that best score.
    """
    names = list(param_grid)
    if not names:
        raise ValueError("param_grid must contain at least one parameter.")
    if any(not values for values in param_grid.values()):
        raise ValueError("Every parameter grid must contain at least one value.")
    if any(
        value in values[:index]
        for values in param_grid.values()
        for index, value in enumerate(values)
    ):
        raise ValueError("Parameter grid values must be unique per parameter.")
    combinations = list(itertools.product(*(param_grid[name] for name in names)))
    rows: list[dict[str, Any]] = []
    for combination in combinations:
        candidate = copy.deepcopy(dict(config))
        params = dict(zip(names, combination))
        for name, value in params.items():
            _set_path(candidate, name, value)
        metrics = _run_metrics(run_fn, candidate)
        score = metrics.get(metric)
        if score is not None:
            score = _finite(score, metric)
        rows.append({"parameters": params, "metrics": metrics, "score": score})

    scored = [row for row in rows if row["score"] is not None]
    if not scored:
        return {"metric": metric, "grid": rows, "best": None, "plateau_score": None}
    best = max(scored, key=lambda row: row["score"])
    best_score = best["score"]
    neighbors = [
        row
        for row in rows
        if row is not best and _are_neighbors(best["parameters"], row["parameters"], param_grid)
    ]
    plateau = None
    if neighbors:
        threshold = abs(best_score) * 0.8
        plateau = sum(
            row["score"] is not None
            and abs(best_score - row["score"]) <= threshold
            for row in neighbors
        ) / len(neighbors)
    return {
        "metric": metric,
        "grid": rows,
        "best": best,
        "plateau_score": plateau,
    }


def stress_run(
    run_fn: MetricsRunner,
    config: Mapping[str, Any],
    *,
    cost_multiplier: float = 1.5,
    slippage_multiplier: float = 1.5,
) -> dict[str, Any]:
    """Re-run with configured transaction costs and slippage scaled explicitly."""
    for value, name in (
        (cost_multiplier, "cost_multiplier"),
        (slippage_multiplier, "slippage_multiplier"),
    ):
        _finite(value, name)
        if value < 0:
            raise ValueError(f"{name} must be non-negative.")
    stressed = copy.deepcopy(dict(config))
    cost_configured = False
    costs = stressed.get("transaction_costs")
    if isinstance(costs, Mapping):
        cost_configured = _has_numeric_cost(costs)
        stressed["transaction_costs"] = _scale_cost_mapping(
            costs, cost_multiplier
        )
    elif costs is not None:
        raise TypeError("transaction_costs must be a mapping when supplied.")

    slippage = stressed.get("slippage")
    slippage_configured = False
    if isinstance(slippage, Mapping):
        changed = dict(slippage)
        for key in ("value", "floor_points", "spread_k"):
            if key in changed and changed[key] is not None:
                slippage_configured = True
                changed[key] = _finite(changed[key], f"slippage.{key}") * slippage_multiplier
        stressed["slippage"] = changed
    elif isinstance(slippage, (int, float)) and not isinstance(slippage, bool):
        slippage_configured = True
        stressed["slippage"] = _finite(slippage, "slippage") * slippage_multiplier
    elif slippage is not None:
        raise TypeError("slippage must be a numeric value or mapping.")
    if not cost_configured and not slippage_configured:
        raise ValueError(
            "Stress run requires at least one explicitly configured transaction-cost "
            "or slippage input."
        )

    return {
        "cost_multiplier": cost_multiplier,
        "slippage_multiplier": slippage_multiplier,
        "cost_stress_applied": cost_configured,
        "slippage_stress_applied": slippage_configured,
        "metrics": _run_metrics(run_fn, stressed),
    }


def analytics_warnings(
    trades: Sequence[Mapping[str, Any]],
    *,
    data_quality: Mapping[str, Any] | None = None,
) -> list[dict[str, str]]:
    """Flag limited samples, concentrated profits, and unverified inputs."""
    warnings: list[dict[str, str]] = []
    if len(trades) < 30:
        warnings.append(
            {
                "code": "LOW_TRADE_COUNT",
                "severity": "warning",
                "message": f"Only {len(trades)} closed trades; at least 30 are recommended.",
            }
        )

    pnls = [trade_pnl(trade) for trade in trades]
    total_profit = sum(pnls)
    if total_profit > 0:
        top_three = sum(sorted((pnl for pnl in pnls if pnl > 0), reverse=True)[:3])
        if top_three / total_profit > 0.5:
            warnings.append(
                {
                    "code": "TOP_TRADE_DEPENDENCE",
                    "severity": "warning",
                    "message": "The top three profitable trades contribute more than 50% of gross profit.",
                }
            )
        monthly: dict[tuple[int, int], float] = {}
        for trade, pnl in zip(trades, pnls):
            timestamp = trade_timestamp(trade)
            if timestamp is not None:
                key = (timestamp.year, timestamp.month)
                monthly[key] = monthly.get(key, 0.0) + pnl
        if any(month_profit > total_profit * 0.5 for month_profit in monthly.values()):
            warnings.append(
                {
                    "code": "SINGLE_MONTH_DEPENDENCE",
                    "severity": "warning",
                    "message": "A single month contributes more than 50% of gross profit.",
                }
            )

    quality = data_quality or {}
    verification = quality.get("data_verification")
    if verification != "VERIFIED":
        code = "DATA_VERIFICATION_MISSING" if verification is None else "DATA_UNVERIFIED"
        warnings.append(
            {
                "code": code,
                "severity": "warning",
                "message": (
                    "Data verification status is absent."
                    if verification is None
                    else f"Data verification status is {verification!r}."
                ),
            }
        )
    return warnings


def _data_length(data: Any) -> int:
    try:
        return len(data)
    except TypeError as exc:
        raise TypeError("walk-forward data must have a finite length.") from exc


def _slice_data(data: Any, start: int, end: int) -> Any:
    if hasattr(data, "iloc"):
        return data.iloc[start:end]
    return data[start:end]


def _split_bounds(
    split: tuple[int, int, int, int] | Mapping[str, int],
) -> tuple[int, int, int, int]:
    if isinstance(split, Mapping):
        keys = ("train_start", "train_end", "test_start", "test_end")
        missing = [key for key in keys if key not in split]
        if missing:
            raise ValueError(f"Split is missing bounds: {', '.join(missing)}.")
        return cast(tuple[int, int, int, int], tuple(split[key] for key in keys))
    if len(split) != 4:
        raise ValueError("Each split tuple must contain four row bounds.")
    return split


def _run_metrics(run_fn: MetricsRunner, *args: Any) -> dict[str, Any]:
    result = run_fn(*args)
    if not isinstance(result, Mapping):
        raise TypeError("The injected analytics runner must return a mapping.")
    return dict(result)


def _bootstrap_sample(values: list[float], rng: random.Random, block_size: int) -> list[float]:
    sample: list[float] = []
    while len(sample) < len(values):
        start = rng.randrange(len(values))
        sample.extend(values[(start + offset) % len(values)] for offset in range(block_size))
    return sample[: len(values)]


def _percentile_band(values: Sequence[float]) -> dict[int, float]:
    ordered = sorted(values)
    return {percentile: _percentile(ordered, percentile) for percentile in (5, 50, 95)}


def _percentile(ordered: Sequence[float], percentile: int) -> float:
    position = (len(ordered) - 1) * percentile / 100
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def _set_path(target: dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    current = target
    for part in parts[:-1]:
        existing = current.get(part)
        if not isinstance(existing, dict):
            existing = {}
            current[part] = existing
        current = existing
    current[parts[-1]] = value


def _are_neighbors(
    left: Mapping[str, Any],
    right: Mapping[str, Any],
    grid: Mapping[str, Sequence[Any]],
) -> bool:
    differing: list[str] = []
    for name in grid:
        if left.get(name) != right.get(name):
            differing.append(name)
    if len(differing) != 1:
        return False
    name = differing[0]
    values = list(grid[name])
    return abs(values.index(left[name]) - values.index(right[name])) == 1


def _scale_cost_mapping(costs: Mapping[str, Any], multiplier: float) -> dict[str, Any]:
    scaled: dict[str, Any] = {}
    for key, value in costs.items():
        if isinstance(value, Mapping):
            scaled[key] = _scale_cost_mapping(value, multiplier)
        elif (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and any(token in key.lower() for token in ("rate", "fee", "charge", "brokerage"))
        ):
            scaled[key] = _finite(value, f"transaction_costs.{key}") * multiplier
        else:
            scaled[key] = copy.deepcopy(value)
    return scaled


def _has_numeric_cost(costs: Mapping[str, Any]) -> bool:
    for key, value in costs.items():
        if isinstance(value, Mapping) and _has_numeric_cost(value):
            return True
        if (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and any(token in key.lower() for token in ("rate", "fee", "charge", "brokerage"))
        ):
            return True
    return False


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
