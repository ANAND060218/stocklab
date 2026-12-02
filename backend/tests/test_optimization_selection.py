import pytest

from backend.app.optimization.selection import (
    DataLeakageError,
    assess_candidates,
    normalize_objectives,
    select_finalists,
)


def test_finalist_selection_uses_train_and_validation_not_test_metrics():
    trials = [
        {
            "variant_id": "train-validation-winner",
            "metrics_by_segment": {
                "train": {"metrics": {"net_profit": 10.0}},
                "validation": {"metrics": {"net_profit": 10.0}},
                "test": {"metrics": {"net_profit": -1000.0}},
            },
        },
        {
            "variant_id": "test-only-winner",
            "metrics_by_segment": {
                "train": {"metrics": {"net_profit": 1.0}},
                "validation": {"metrics": {"net_profit": 1.0}},
                "test": {"metrics": {"net_profit": 100000.0}},
            },
        },
    ]

    selection = select_finalists(
        trials,
        objectives={"net_profit": "maximize"},
        finalist_count=1,
        training_validation_segments=["train", "validation"],
    )

    assert selection["selected_ids"] == ["train-validation-winner"]


def test_test_segment_in_selection_inputs_fails_the_leakage_guard():
    with pytest.raises(DataLeakageError, match="cannot be used"):
        select_finalists(
            [],
            objectives={"net_profit": "maximize"},
            finalist_count=1,
            training_validation_segments=["train", "test"],
        )


def test_default_objectives_are_multi_metric_and_invalid_objectives_reject():
    assert normalize_objectives({}) == {
        "net_profit": "maximize",
        "max_drawdown": "minimize",
        "sharpe_ratio": "maximize",
    }
    with pytest.raises(ValueError, match="Unsupported selection objective"):
        normalize_objectives({"win_rate": "maximize"})


def _candidate_trial(variant_id, profit, drawdown, sharpe, expectancy):
    metrics = {
        "net_profit": profit,
        "initial_capital": 1000.0,
        "max_drawdown": drawdown,
        "sharpe_ratio": sharpe,
        "sortino_ratio": sharpe + 0.2,
        "profit_factor": sharpe + 1.0,
        "expectancy": expectancy,
    }
    evidence = {
        "status": "SUFFICIENT_EVIDENCE",
        "session_count": 10,
        "trade_count": 15,
        "reasons": [],
    }
    return {
        "variant_id": variant_id,
        "metrics_by_segment": {
            "train": {
                "status": "COMPLETED",
                "metrics": metrics,
                "evidence": evidence,
            },
            "validation": {
                "status": "COMPLETED",
                "metrics": metrics,
                "evidence": evidence,
            },
            "test": {
                "status": "COMPLETED",
                "metrics": {
                    **metrics,
                    "net_profit": 10**9 if variant_id == "dominated" else -10**9,
                },
                "evidence": evidence,
            },
            "robustness": {
                "chronological": {
                    "neighbor_stability": {"status": "PLATEAU"},
                    "slippage_sensitivity": {
                        "results": [{"status": "RESILIENT"}]
                    },
                }
            },
        },
    }


def test_candidate_assessment_is_multiobjective_and_ignores_test_metrics():
    trials = [
        _candidate_trial("frontier", 100.0, 0.1, 1.0, 10.0),
        _candidate_trial("tradeoff", 200.0, 0.3, 2.0, 5.0),
        _candidate_trial("dominated", 50.0, 0.2, 0.5, 1.0),
    ]

    assessment = assess_candidates(
        trials,
        finalist_ids={"frontier", "tradeoff", "dominated"},
        train_validation_segments=["train", "validation"],
        minimum_sessions=5,
        minimum_trades=10,
    )

    assert set(assessment["pareto_frontier"]) == {"frontier", "tradeoff"}
    assert assessment["candidates"]["frontier"]["status"] == "RECOMMENDED"
    assert assessment["candidates"]["tradeoff"]["status"] == "RECOMMENDED"
    assert assessment["candidates"]["dominated"]["status"] == "REJECTED"
    assert assessment["candidates"]["dominated"]["test_segment_used"] is False


def test_candidates_below_evidence_threshold_are_not_recommended():
    trial = _candidate_trial("thin", 100, 0.1, 1.0, 10.0)
    trial["metrics_by_segment"]["validation"]["evidence"]["trade_count"] = 2
    result = assess_candidates(
        [trial],
        finalist_ids={"thin"},
        train_validation_segments=["train", "validation"],
        minimum_sessions=5,
        minimum_trades=10,
    )
    assert result["candidates"]["thin"]["status"] == "INSUFFICIENT_EVIDENCE"
