"""Train/validation-only finalist selection and its leakage guard."""

from __future__ import annotations

import math
from typing import Any


_OBJECTIVES = {
    "net_profit",
    "max_drawdown",
    "sharpe_ratio",
    "sortino_ratio",
    "profit_factor",
    "expectancy",
}


class DataLeakageError(ValueError):
    """Raised when a selection input includes a held-out test segment."""


def normalize_objectives(objectives: dict[str, Any] | None) -> dict[str, str]:
    if objectives is None:
        objectives = {}
    if not isinstance(objectives, dict):
        raise ValueError("objectives must be an object.")
    normalized = objectives or {
        "net_profit": "maximize",
        "max_drawdown": "minimize",
        "sharpe_ratio": "maximize",
    }
    if not normalized:
        raise ValueError("At least one selection objective is required.")
    for metric, direction in normalized.items():
        if metric not in _OBJECTIVES:
            raise ValueError(f"Unsupported selection objective '{metric}'.")
        if not isinstance(direction, str) or direction not in {"maximize", "minimize"}:
            raise ValueError(
                f"Objective '{metric}' direction must be maximize or minimize."
            )
    if len(normalized) < 2:
        raise ValueError(
            "Finalist selection requires multiple objectives; net profit cannot "
            "be ranked alone."
        )
    return dict(normalized)


def _is_test_segment(name: str) -> bool:
    return name == "test" or name.endswith("_test")


def select_finalists(
    trials: list[dict[str, Any]],
    *,
    objectives: dict[str, str],
    finalist_count: int,
    training_validation_segments: list[str],
) -> dict[str, Any]:
    if any(_is_test_segment(name) for name in training_validation_segments):
        raise DataLeakageError(
            "Held-out test segments cannot be used to select finalists."
        )
    if finalist_count < 1:
        raise ValueError("finalist_count must be at least one.")
    if not trials:
        return {"selected_ids": [], "ranked_trials": []}

    scores_by_objective: dict[str, dict[str, float]] = {}
    objective_values: dict[str, dict[str, float]] = {}
    for metric in objectives:
        objective_values[metric] = {}
        for trial in trials:
            values = []
            for segment_name in training_validation_segments:
                segment = trial["metrics_by_segment"].get(segment_name, {})
                metrics = segment.get("metrics") or {}
                value = metrics.get(metric)
                if (
                    isinstance(value, (int, float))
                    and not isinstance(value, bool)
                    and math.isfinite(float(value))
                ):
                    values.append(float(value))
            if values:
                objective_values[metric][trial["variant_id"]] = sum(values) / len(values)

        values_by_id = objective_values[metric]
        ordered_ids = sorted(
            values_by_id,
            key=lambda variant_id: (
                values_by_id[variant_id]
                if objectives[metric] == "maximize"
                else -values_by_id[variant_id],
                variant_id,
            ),
            reverse=True,
        )
        denominator = max(1, len(ordered_ids) - 1)
        scores_by_objective[metric] = {
            variant_id: 1.0 - rank / denominator
            for rank, variant_id in enumerate(ordered_ids)
        }

    ranked_trials = []
    for trial in trials:
        variant_id = trial["variant_id"]
        dimension_scores = [
            scores_by_objective[metric][variant_id]
            for metric in objectives
            if variant_id in scores_by_objective[metric]
        ]
        score = (
            sum(dimension_scores) / len(dimension_scores)
            if len(dimension_scores) == len(objectives)
            else None
        )
        ranked_trials.append(
            {
                "variant_id": variant_id,
                "score": score,
                "objective_values": {
                    metric: objective_values[metric].get(variant_id)
                    for metric in objectives
                },
            }
        )
    ranked_trials.sort(
        key=lambda item: (
            item["score"] is not None,
            item["score"] if item["score"] is not None else -1.0,
            item["variant_id"],
        ),
        reverse=True,
    )
    selected_ids = [
        item["variant_id"]
        for item in ranked_trials[: min(finalist_count, len(ranked_trials))]
        if item["score"] is not None
    ]
    return {"selected_ids": selected_ids, "ranked_trials": ranked_trials}


_PARETO_METRICS = {
    "net_return": "maximize",
    "max_drawdown": "minimize",
    "sharpe_ratio": "maximize",
    "sortino_ratio": "maximize",
    "profit_factor": "maximize",
    "expectancy": "maximize",
    "stability": "maximize",
}


def assess_candidates(
    trials: list[dict[str, Any]],
    *,
    finalist_ids: set[str],
    train_validation_segments: list[str],
    minimum_sessions: int,
    minimum_trades: int,
) -> dict[str, Any]:
    """Assess finalized candidates using train/validation evidence only."""
    assessments: dict[str, dict[str, Any]] = {}
    metric_vectors: dict[str, dict[str, float]] = {}
    rejection_reasons: dict[str, list[str]] = {}

    for trial in trials:
        variant_id = str(trial["variant_id"])
        if variant_id not in finalist_ids:
            continue
        metrics_by_segment = trial.get("metrics_by_segment") or {}
        robustness_by_window = metrics_by_segment.get("robustness") or {}
        window_report = robustness_by_window.get("chronological") or next(
            iter(robustness_by_window.values()),
            {},
        )
        reasons: list[str] = []
        segment_metrics = []
        evidence_segments = []
        for segment_name in train_validation_segments:
            segment = metrics_by_segment.get(segment_name) or {}
            evidence = segment.get("evidence") or {}
            metrics = segment.get("metrics") or {}
            evidence_segments.append(
                {
                    "segment": segment_name,
                    "status": evidence.get("status", "INSUFFICIENT_EVIDENCE"),
                    "session_count": int(evidence.get("session_count", 0)),
                    "trade_count": int(evidence.get("trade_count", 0)),
                    "thresholds_met": (
                        int(evidence.get("session_count", 0)) >= minimum_sessions
                        and int(evidence.get("trade_count", 0)) >= minimum_trades
                    ),
                    "reasons": evidence.get("reasons", []),
                }
            )
            if (
                evidence.get("status") != "SUFFICIENT_EVIDENCE"
                or int(evidence.get("session_count", 0)) < minimum_sessions
                or int(evidence.get("trade_count", 0)) < minimum_trades
            ):
                reasons.append(
                    f"{segment_name} does not meet the configured session/trade evidence thresholds."
                )
            if segment.get("status") != "COMPLETED" or not metrics:
                reasons.append(f"{segment_name} has no completed engine metrics.")
            else:
                segment_metrics.append(metrics)

        robustness = window_report or {}
        neighbor_status = (
            (robustness.get("neighbor_stability") or {}).get("status")
        )
        if neighbor_status == "SHARP_PEAK":
            reasons.append("Neighbor stability detected a sharp performance peak.")
        slippage_results = (
            (robustness.get("slippage_sensitivity") or {}).get("results") or []
        )
        if any(result.get("status") == "SENSITIVE" for result in slippage_results):
            reasons.append("Net performance becomes negative under configured slippage stress.")

        if segment_metrics:
            return_values = [
                float(item["net_profit"]) / float(item["initial_capital"])
                for item in segment_metrics
                if isinstance(item.get("net_profit"), (int, float))
                and not isinstance(item.get("net_profit"), bool)
                and isinstance(item.get("initial_capital"), (int, float))
                and not isinstance(item.get("initial_capital"), bool)
                and float(item["initial_capital"]) > 0
            ]
            values: dict[str, list[float]] = {
                metric: [
                    float(item[metric])
                    for item in segment_metrics
                    if isinstance(item.get(metric), (int, float))
                    and not isinstance(item.get(metric), bool)
                    and math.isfinite(float(item[metric]))
                ]
                for metric in (
                    "max_drawdown",
                    "sharpe_ratio",
                    "sortino_ratio",
                    "profit_factor",
                    "expectancy",
                )
            }
            stability = (
                1.0
                if neighbor_status == "PLATEAU"
                else 0.0
                if neighbor_status == "SHARP_PEAK"
                else None
            )
            vector = {
                "net_return": sum(return_values) / len(return_values)
                if return_values
                else None,
                "max_drawdown": max(values["max_drawdown"])
                if values["max_drawdown"]
                else None,
                "sharpe_ratio": sum(values["sharpe_ratio"])
                / len(values["sharpe_ratio"])
                if values["sharpe_ratio"]
                else None,
                "sortino_ratio": sum(values["sortino_ratio"])
                / len(values["sortino_ratio"])
                if values["sortino_ratio"]
                else None,
                "profit_factor": sum(values["profit_factor"])
                / len(values["profit_factor"])
                if values["profit_factor"]
                else None,
                "expectancy": sum(values["expectancy"])
                / len(values["expectancy"])
                if values["expectancy"]
                else None,
                "stability": stability,
            }
        else:
            vector = {metric: None for metric in _PARETO_METRICS}

        if vector.get("net_return") is not None and vector["net_return"] <= 0:
            reasons.append("Train/validation net return is not positive.")

        evidence_sufficient = (
            len(evidence_segments) == len(train_validation_segments)
            and bool(evidence_segments)
            and all(
                item["status"] == "SUFFICIENT_EVIDENCE"
                and item["thresholds_met"]
                for item in evidence_segments
            )
            and not any("no completed engine metrics" in reason for reason in reasons)
        )
        if not evidence_sufficient:
            status = "INSUFFICIENT_EVIDENCE"
        elif reasons:
            status = "REJECTED"
        elif any(value is None for value in vector.values()):
            reasons.append("One or more required Pareto metrics are unavailable.")
            status = "INSUFFICIENT_EVIDENCE"
        else:
            status = "PENDING_PARETO"
        assessments[variant_id] = {
            "status": status,
            "reasons": reasons,
            "evidence_by_segment": evidence_segments,
            "pareto_metrics": vector,
            "source_segments": list(train_validation_segments),
            "test_segment_used": False,
        }
        if status == "PENDING_PARETO":
            metric_vectors[variant_id] = {
                key: float(value)
                for key, value in vector.items()
                if value is not None
            }
        rejection_reasons[variant_id] = reasons

    frontier: list[str] = []
    for candidate_id, candidate in metric_vectors.items():
        dominated = False
        for other_id, other in metric_vectors.items():
            if other_id == candidate_id:
                continue
            at_least_as_good = all(
                other[metric] >= candidate[metric]
                if direction == "maximize"
                else other[metric] <= candidate[metric]
                for metric, direction in _PARETO_METRICS.items()
            )
            strictly_better = any(
                other[metric] > candidate[metric]
                if direction == "maximize"
                else other[metric] < candidate[metric]
                for metric, direction in _PARETO_METRICS.items()
            )
            if at_least_as_good and strictly_better:
                dominated = True
                break
        if not dominated:
            frontier.append(candidate_id)

    for candidate_id in metric_vectors:
        assessment = assessments[candidate_id]
        if candidate_id in frontier:
            assessment["status"] = "RECOMMENDED"
            assessment["pareto_frontier"] = True
        else:
            assessment["status"] = "REJECTED"
            assessment["reasons"].append(
                "Candidate is dominated across the configured multi-objective Pareto metrics."
            )
            assessment["pareto_frontier"] = False

    return {
        "pareto_metrics": dict(_PARETO_METRICS),
        "pareto_frontier": sorted(frontier),
        "candidates": assessments,
    }
