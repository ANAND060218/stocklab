"""Deterministic robustness summaries for persisted standard-engine trades."""

from __future__ import annotations

import math
import copy
import json
import time
import zlib
from datetime import datetime
from typing import Any

from sqlalchemy import select

from backend.app.optimization.variant_space import (
    VariantDimension,
    VariantSpace,
    VariantSpaceError,
    generate_variants,
)


_TIME_BUCKETS = (
    ("09:15-11:00", 9 * 60 + 15, 11 * 60),
    ("11:00-13:00", 11 * 60, 13 * 60),
    ("13:00-15:30", 13 * 60, 15 * 60 + 1),
)


def _entry_datetime(trade: dict[str, Any]) -> datetime | None:
    value = trade.get("entry_time")
    if isinstance(value, str):
        try:
            return datetime.strptime(value, "%d %b %Y %H:%M")
        except ValueError:
            try:
                return datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                return None
    timestamp = trade.get("entry_timestamp")
    if isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool):
        return datetime.fromtimestamp(timestamp)
    return None


def _expiry_day(trade: dict[str, Any], entry: datetime) -> bool | None:
    expiries = [
        str(leg.get("expiry", leg.get("expiry_date", "")))[:10]
        for leg in trade.get("legs", [])
        if isinstance(leg, dict)
        and (leg.get("expiry") or leg.get("expiry_date"))
    ]
    if not expiries:
        return None
    return any(expiry == entry.date().isoformat() for expiry in expiries)


def _read_pointer(document: dict[str, Any], path: str) -> Any:
    current: Any = document
    for token in path[1:].split("/"):
        key = token.replace("~1", "/").replace("~0", "~")
        current = current[int(key)] if isinstance(current, list) else current[key]
    return current


def build_neighbor_probes(
    strategy: dict[str, Any],
    dimensions: list[VariantDimension],
) -> list[dict[str, Any]]:
    probes = []
    for dimension in dimensions:
        try:
            current = _read_pointer(strategy, dimension.path)
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        matching = next(
            (
                index
                for index, value in enumerate(dimension.values)
                if value == current
            ),
            None,
        )
        if matching is None:
            continue
        neighbor_indexes = [
            index
            for index in (matching - 1, matching + 1)
            if 0 <= index < len(dimension.values)
        ]
        for index in neighbor_indexes:
            neighbor = dimension.values[index]
            try:
                micro_space = VariantSpace(
                    spec_version=1,
                    base_strategy=copy.deepcopy(strategy),
                    dimensions=[
                        VariantDimension(
                            name=dimension.name,
                            path=dimension.path,
                            values=[current, neighbor],
                        )
                    ],
                )
                records = generate_variants(micro_space)
            except (VariantSpaceError, ValueError) as exc:
                probes.append(
                    {
                        "status": "REJECTED",
                        "dimension": dimension.name,
                        "path": dimension.path,
                        "value": neighbor,
                        "reason": str(exc),
                    }
                )
                continue
            record = next(
                item
                for item in records
                if _read_pointer(item["strategy_config"], dimension.path)
                == neighbor
            )
            probes.append(
                {
                    **record,
                    "status": "READY",
                    "dimension": dimension.name,
                    "path": dimension.path,
                    "value": neighbor,
                }
            )
    return probes


def build_slippage_probes(strategy: dict[str, Any]) -> list[dict[str, Any]]:
    baseline = strategy.get("slippage")
    if (
        not isinstance(baseline, (int, float))
        or isinstance(baseline, bool)
        or baseline <= 0
    ):
        return []
    values = [round(baseline * 1.5, 8), round(baseline * 2.0, 8)]
    space = VariantSpace(
        spec_version=1,
        base_strategy=copy.deepcopy(strategy),
        dimensions=[
            VariantDimension(
                name="slippage_percent",
                path="/slippage",
                values=values,
            )
        ],
    )
    return [
        {
            **item,
            "sensitivity_factor": 1.5 if index == 0 else 2.0,
        }
        for index, item in enumerate(generate_variants(space))
    ]


def build_timeframe_probe(
    strategy: dict[str, Any],
    timeframe: str,
) -> dict[str, Any]:
    alternate = copy.deepcopy(strategy)
    alternate["timeframe"] = timeframe
    return generate_variants(
        VariantSpace(
            spec_version=1,
            base_strategy=alternate,
            dimensions=[],
        )
    )[0]


def _summarize_group(trades: list[dict[str, Any]]) -> dict[str, Any]:
    profits = [float(trade.get("profit", 0.0)) for trade in trades]
    return {
        "trade_count": len(trades),
        "net_profit": round(sum(profits), 2),
        "gross_profit": round(
            sum(float(trade.get("gross_profit", 0.0)) for trade in trades), 2
        ),
        "slippage_cost": round(
            sum(float(trade.get("slippage_cost", 0.0)) for trade in trades), 2
        ),
        "transaction_costs": round(
            sum(float(trade.get("transaction_costs", 0.0)) for trade in trades), 2
        ),
        "win_rate": (
            round(sum(profit > 0 for profit in profits) / len(profits), 4)
            if profits
            else 0.0
        ),
    }


def summarize_validation_trades(
    trades: list[dict[str, Any]],
    *,
    min_trade_count: int,
    total_variants_tried: int,
    sharpe_ratio: float | None,
) -> dict[str, Any]:
    positive_profits = sorted(
        (float(trade.get("profit", 0.0)) for trade in trades if float(trade.get("profit", 0.0)) > 0),
        reverse=True,
    )
    positive_profit_total = sum(positive_profits)
    grouped: dict[str, dict[str, list[dict[str, Any]]]] = {
        "day_of_week": {},
        "time_of_day": {},
        "expiry_status": {},
    }
    expiry_observed = False
    for trade in trades:
        entry = _entry_datetime(trade)
        day = trade.get("day_of_week")
        if day is None and entry is not None:
            day = entry.strftime("%A")
        if day is not None:
            grouped["day_of_week"].setdefault(str(day), []).append(trade)
        if entry is not None:
            minute = entry.hour * 60 + entry.minute
            bucket = next(
                (
                    label
                    for label, start, end in _TIME_BUCKETS
                    if start <= minute < end
                ),
                "outside_session",
            )
            grouped["time_of_day"].setdefault(bucket, []).append(trade)
            is_expiry_day = _expiry_day(trade, entry)
            if is_expiry_day is not None:
                expiry_observed = True
                expiry_key = "expiry_day" if is_expiry_day else "non_expiry_day"
                grouped["expiry_status"].setdefault(expiry_key, []).append(trade)

    metrics_by_group = {
        name: {
            key: _summarize_group(group_trades)
            for key, group_trades in sorted(groups.items())
        }
        for name, groups in grouped.items()
    }
    trade_count = len(trades)
    raw_sharpe = (
        float(sharpe_ratio)
        if isinstance(sharpe_ratio, (int, float))
        and not isinstance(sharpe_ratio, bool)
        and math.isfinite(float(sharpe_ratio))
        else None
    )
    penalty = (
        math.sqrt(
            2.0
            * math.log(max(total_variants_tried, 2))
            / max(trade_count, 1)
        )
        if raw_sharpe is not None
        else None
    )
    return {
        "trade_count": trade_count,
        "minimum_trade_count": {
            "required": min_trade_count,
            "met": trade_count >= min_trade_count,
        },
        "profit_concentration": {
            "measure": "top_three_positive_net_trades_share_of_positive_net_profit",
            "share": (
                round(sum(positive_profits[:3]) / positive_profit_total, 6)
                if positive_profit_total
                else 0.0
            ),
        },
        "performance_breakdowns": metrics_by_group,
        "expiry_breakdown_status": (
            "COMPUTED" if expiry_observed else "NOT_RUN"
        ),
        "multiple_testing_adjustment": {
            "status": "APPROXIMATION" if raw_sharpe is not None else "NOT_RUN",
            "formula": (
                "adjusted_sharpe = raw_sharpe - "
                "sqrt(2 * ln(max(total_variants_tried, 2)) / max(trade_count, 1))"
            ),
            "raw_sharpe": raw_sharpe,
            "penalty": round(penalty, 6) if penalty is not None else None,
            "adjusted_sharpe": (
                round(raw_sharpe - penalty, 6)
                if raw_sharpe is not None and penalty is not None
                else None
            ),
            "total_variants_tried": total_variants_tried,
            "warning": (
                "Heuristic multiple-testing penalty; not a canonical deflated "
                "Sharpe ratio and not a recommendation rule."
            ),
        },
    }


async def evaluate_window_finalists(
    *,
    session_factory: Any,
    job_id: str,
    window_name: str,
    selected_ids: set[str],
    variants: list[dict[str, Any]],
    dimensions: list[VariantDimension],
    validation_segments: list[dict[str, Any]],
    segment_frames: dict[str, dict[str, Any]],
    derivative_data_by_timeframe: dict[str, Any],
    available_timeframes: set[str],
    min_trade_count: int,
    total_variants_tried: int,
    job_started_at: float,
    max_runtime_seconds: float,
    max_memory_mib: int,
) -> None:
    """Run finalist stress checks on validation segments only and persist them."""
    from backend.app.models import OptimizationTrial
    from backend.app.optimization.runner import (
        OptimizationRuntimeLimitError,
        replay_variants,
    )

    variant_by_id = {str(item["variant_id"]): item for item in variants}
    probes_by_candidate: dict[str, list[dict[str, Any]]] = {}
    probe_records: dict[str, dict[str, Any]] = {}
    for candidate_id in sorted(selected_ids):
        candidate = variant_by_id.get(candidate_id)
        if candidate is None:
            continue
        strategy = candidate["strategy_config"]
        probes: list[dict[str, Any]] = []
        probes.extend(
            {**probe, "robustness_kind": "neighbor"}
            for probe in build_neighbor_probes(strategy, dimensions)
        )
        probes.extend(
            {**probe, "robustness_kind": "slippage"}
            for probe in build_slippage_probes(strategy)
        )
        for timeframe in sorted(available_timeframes - {str(strategy["timeframe"])}):
            try:
                probe = build_timeframe_probe(strategy, timeframe)
            except (VariantSpaceError, ValueError) as exc:
                probes.append(
                    {
                        "status": "REJECTED",
                        "robustness_kind": "cross_timeframe",
                        "timeframe": timeframe,
                        "reason": str(exc),
                    }
                )
                continue
            probes.append(
                {
                    **probe,
                    "status": "READY",
                    "robustness_kind": "cross_timeframe",
                    "timeframe": timeframe,
                }
            )
        probes_by_candidate[candidate_id] = probes
        for probe in probes:
            if probe.get("status") == "READY":
                probe_records.setdefault(str(probe["variant_id"]), probe)

    probe_results: dict[str, dict[str, dict[str, Any]]] = {}
    probe_errors: dict[tuple[str, str], str] = {}
    expected_probe_segments: dict[str, list[str]] = {}
    for probe_id, probe in probe_records.items():
        timeframe = str(probe["strategy_config"]["timeframe"])
        expected_probe_segments[probe_id] = [
            str(segment["name"])
            for segment in validation_segments
            if (
                segment_frames[str(segment["name"])].get(timeframe) is not None
                and not segment_frames[str(segment["name"])][timeframe].empty
            )
        ]
    executed_probe_segments: set[tuple[str, str]] = set()
    runtime_error: str | None = None
    for segment in validation_segments:
        segment_name = str(segment["name"])
        segment_candles = segment_frames[segment_name]
        runnable = []
        for probe_id, probe in probe_records.items():
            if (probe_id, segment_name) in executed_probe_segments:
                continue
            timeframe = str(probe["strategy_config"]["timeframe"])
            frame = segment_candles.get(timeframe)
            if frame is None or frame.empty:
                continue
            runnable.append(probe)
        if not runnable:
            continue
        remaining_runtime = max_runtime_seconds - (time.perf_counter() - job_started_at)
        if remaining_runtime <= 0:
            runtime_error = "The configured runtime limit was reached during robustness checks."
            break

        async def collect_probe_result(item: dict[str, Any]) -> None:
            probe_id = str(item["variant_id"])
            if item.get("status") == "rejected":
                probe_errors[(probe_id, segment_name)] = str(
                    item.get("rejection_reason")
                )
                return
            result = item.get("result") or {}
            probe_results.setdefault(probe_id, {})[segment_name] = {
                "status": "COMPLETED",
                "metrics": {
                    key: result.get(key)
                    for key in (
                        "net_profit",
                        "max_drawdown",
                        "sharpe_ratio",
                        "sortino_ratio",
                        "profit_factor",
                        "expectancy",
                    )
                },
                "trade_count": len(result.get("trades", [])),
            }

        try:
            await replay_variants(
                VariantSpace(
                    spec_version=1,
                    base_strategy=runnable[0]["strategy_config"],
                    dimensions=[],
                ),
                candles_by_timeframe=segment_candles,
                derivative_data_by_timeframe=derivative_data_by_timeframe,
                variant_records=runnable,
                result_callback=collect_probe_result,
                retain_results=False,
                continue_on_variant_error=True,
                runtime_cap_seconds=remaining_runtime,
                memory_cap_mib=max_memory_mib,
            )
            executed_probe_segments.update(
                (str(item["variant_id"]), segment_name) for item in runnable
            )
        except (MemoryError, OptimizationRuntimeLimitError) as exc:
            runtime_error = str(exc)
            break

    async with session_factory() as db:
        rows = (
            await db.execute(
                select(OptimizationTrial).where(
                    OptimizationTrial.job_id == job_id,
                    OptimizationTrial.variant_id.in_(sorted(selected_ids)),
                )
            )
        ).scalars().all()
        rows_by_id = {row.variant_id: row for row in rows}

    for candidate_id in sorted(selected_ids):
        row = rows_by_id.get(candidate_id)
        candidate = variant_by_id.get(candidate_id)
        if row is None or candidate is None:
            continue
        trades_by_segment = json.loads(zlib.decompress(row.compressed_trades))
        validation_trades = [
            trade
            for segment in validation_segments
            for trade in trades_by_segment.get(str(segment["name"]), [])
        ]
        validation_metrics = [
            (
                row.metrics_by_segment.get(str(segment["name"]), {}).get("metrics")
                or {}
            )
            for segment in validation_segments
        ]
        base_net_profit = sum(
            float(metrics.get("net_profit", 0.0))
            for metrics in validation_metrics
        )
        sharpe_values = [
            float(metrics["sharpe_ratio"])
            for metrics in validation_metrics
            if isinstance(metrics.get("sharpe_ratio"), (int, float))
            and not isinstance(metrics.get("sharpe_ratio"), bool)
        ]
        base_sharpe = (
            sum(sharpe_values) / len(sharpe_values) if sharpe_values else None
        )
        candidate_probes = probes_by_candidate.get(candidate_id, [])
        neighbor_results = []
        slippage_results = []
        timeframe_results = []
        for probe in candidate_probes:
            kind = probe["robustness_kind"]
            status = str(probe.get("status", "NOT_RUN"))
            probe_id = str(probe.get("variant_id", ""))
            segments = probe_results.get(probe_id, {})
            expected_segments = expected_probe_segments.get(probe_id, [])
            all_expected_completed = (
                bool(expected_segments)
                and all(
                    segment_name in segments
                    for segment_name in expected_segments
                )
                and not any(
                    (probe_id, segment_name) in probe_errors
                    for segment_name in expected_segments
                )
            )
            if status == "READY" and segments and all_expected_completed:
                probe_net = sum(
                    float(item["metrics"].get("net_profit") or 0.0)
                    for item in segments.values()
                )
                if kind == "neighbor":
                    if base_net_profit > 0:
                        retention = probe_net / base_net_profit
                        outcome = (
                            "PLATEAU"
                            if probe_net >= 0 and retention >= 0.5
                            else "SHARP_PEAK"
                        )
                    else:
                        retention = None
                        outcome = "NOT_COMPARABLE"
                    neighbor_results.append(
                        {
                            "dimension": probe["dimension"],
                            "path": probe["path"],
                            "value": probe["value"],
                            "net_profit": round(probe_net, 2),
                            "baseline_net_profit": round(base_net_profit, 2),
                            "retention_ratio": (
                                round(retention, 6)
                                if retention is not None
                                else None
                            ),
                            "status": outcome,
                            "segments": segments,
                        }
                    )
                elif kind == "slippage":
                    slippage_results.append(
                        {
                            "factor": probe["sensitivity_factor"],
                            "net_profit": round(probe_net, 2),
                            "status": "RESILIENT" if probe_net >= 0 else "SENSITIVE",
                            "segments": segments,
                        }
                    )
                elif kind == "cross_timeframe":
                    timeframe_results.append(
                        {
                            "timeframe": probe["timeframe"],
                            "status": "COMPLETED",
                            "segments": segments,
                        }
                    )
            else:
                reason = (
                    probe.get("reason")
                    or next(
                        (
                            probe_errors[(probe_id, str(source_segment["name"]))]
                            for source_segment in validation_segments
                            if (
                                probe_id,
                                str(source_segment["name"]),
                            ) in probe_errors
                        ),
                        None,
                    )
                    or runtime_error
                    or (
                        "The probe did not complete on every validation segment "
                        "with archived candles."
                        if segments
                        else "No archived validation candles were available for this probe."
                    )
                )
                rejected = status == "REJECTED" or any(
                    (probe_id, segment_name) in probe_errors
                    for segment_name in expected_segments
                )
                entry = {
                    "status": "REJECTED" if rejected else "NOT_RUN",
                    "reason": reason,
                }
                if kind == "neighbor":
                    neighbor_results.append(
                        {
                            "dimension": probe.get("dimension"),
                            "path": probe.get("path"),
                            "value": probe.get("value"),
                            **entry,
                        }
                    )
                elif kind == "slippage":
                    slippage_results.append(
                        {
                            "factor": probe.get("sensitivity_factor"),
                            **entry,
                        }
                    )
                elif kind == "cross_timeframe":
                    timeframe_results.append(
                        {"timeframe": probe.get("timeframe"), **entry}
                    )

        neighbor_statuses = [item["status"] for item in neighbor_results]
        if not neighbor_results or all(
            status in {"NOT_COMPARABLE", "NOT_RUN", "REJECTED"}
            for status in neighbor_statuses
        ):
            overall_neighbor_status = "NOT_RUN"
        elif "SHARP_PEAK" in neighbor_statuses:
            overall_neighbor_status = "SHARP_PEAK"
        else:
            overall_neighbor_status = "PLATEAU"
        probe_count = sum(
            1
            for probe in candidate_probes
            if probe.get("status") == "READY"
        )
        report = summarize_validation_trades(
            validation_trades,
            min_trade_count=min_trade_count * len(validation_segments),
            total_variants_tried=total_variants_tried + probe_count,
            sharpe_ratio=base_sharpe,
        )
        per_segment_trade_counts = {
            str(segment["name"]): len(
                trades_by_segment.get(str(segment["name"]), [])
            )
            for segment in validation_segments
        }
        report["minimum_trade_count"] = {
            "required_per_segment": min_trade_count,
            "per_segment": per_segment_trade_counts,
            "met": bool(per_segment_trade_counts)
            and all(count >= min_trade_count for count in per_segment_trade_counts.values()),
        }
        report.update(
            {
                "status": "PARTIAL" if runtime_error else "COMPLETED",
                "source_segments": [
                    str(segment["name"]) for segment in validation_segments
                ],
                "neighbor_stability": {
                    "status": overall_neighbor_status,
                    "classification_rule": (
                        "PLATEAU requires non-negative neighbor net profit and at "
                        "least 50% retention of positive baseline validation net profit; "
                        "otherwise SHARP_PEAK. Non-positive baselines are not comparable."
                    ),
                    "neighbors": neighbor_results,
                },
                "slippage_sensitivity": {
                    "fee_profile": "UNCHANGED",
                    "results": slippage_results,
                    "status": (
                        "NOT_RUN"
                        if not slippage_results
                        or all(item["status"] in {"NOT_RUN", "REJECTED"} for item in slippage_results)
                        else "COMPLETED"
                    ),
                    "reason": (
                        "Configured base slippage is zero or unavailable, so "
                        "multiplicative sensitivity cannot be meaningfully run."
                        if not slippage_results
                        else None
                    ),
                },
                "cross_timeframe": {
                    "results": timeframe_results,
                    "status": (
                        "COMPLETED"
                        if any(item["status"] == "COMPLETED" for item in timeframe_results)
                        else "NOT_RUN"
                    ),
                },
                "cross_instrument": {
                    "status": "NOT_RUN",
                    "reason": (
                        "No alternate-instrument archives were included in this job."
                    ),
                },
                "total_variants_tried": total_variants_tried,
                "robustness_probe_count": probe_count,
                "reason": runtime_error,
            }
        )
        metrics_by_segment = dict(row.metrics_by_segment)
        robustness_by_window = dict(metrics_by_segment.get("robustness", {}))
        robustness_by_window[window_name] = report
        metrics_by_segment["robustness"] = robustness_by_window
        async with session_factory() as db:
            stored = await db.get(
                OptimizationTrial,
                (job_id, candidate_id),
            )
            if stored is not None:
                stored.metrics_by_segment = metrics_by_segment
                await db.commit()
