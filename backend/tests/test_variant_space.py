import pytest

from backend.app.core.config import settings
from backend.app.optimization.variant_space import (
    VariantDimension,
    VariantSpace,
    VariantSpaceError,
    capability_catalog,
    count_variants,
    generate_variants,
    generate_one_at_a_time_variants,
    generate_condition_ablation_variants,
    generate_sampled_variants,
)


def _strategy():
    return {
        "schema_version": 2,
        "name": "Variant test",
        "instrument": "NIFTY 50",
        "timeframe": "5m",
        "capital": 100_000,
        "trading_window": {
            "start_time": "09:15",
            "end_time": "15:14",
        },
        "indicator_config": [{"type": "EMA", "period": 9}],
        "cases": [{
            "case_id": 1,
            "entry_when": [{
                "lhs": "Current Candle Close",
                "op": ">",
                "rhs_value": 100,
            }],
            "exit_when": [],
            "legs": [{
                "segment": "Option",
                "action": "Buy",
                "option_type": "CE",
                "expiry": "NEAREST_EXPIRY",
                "strike_selection": "ATM",
                "lots": 1,
            }],
        }],
    }


def test_variant_space_expands_and_validates_condition_inclusion():
    space = VariantSpace(
        spec_version=1,
        base_strategy=_strategy(),
        dimensions=[
            VariantDimension(
                name="condition_threshold",
                path="/cases/0/entry_when/0/rhs_value",
                values=[100, 105],
            ),
            VariantDimension(
                name="fixed_lots",
                path="/cases/0/legs/0/lots",
                values=[1, 2],
            ),
        ],
    )

    counts = count_variants(space)
    variants = generate_variants(space)

    assert counts["variant_count"] == 4
    assert counts["signal_configuration_count"] == 2
    assert counts["execution_variants_per_signal_configuration"] == 2
    assert len({item["signal_configuration_fingerprint"] for item in variants}) == 2
    assert len(variants) == 4
    assert all(item["strategy_config"]["cases"][0]["legs"][0]["lots"] in {1, 2} for item in variants)

    include_space = VariantSpace(
        spec_version=1,
        base_strategy=_strategy(),
        dimensions=[VariantDimension(
            name="condition_include",
            path="/cases/0/entry_when/0",
            values=[True, False],
        )],
    )
    included, omitted = generate_variants(include_space)
    assert len(included["strategy_config"]["cases"][0]["entry_when"]) == 1
    assert omitted["strategy_config"]["cases"][0]["entry_when"] == []


def test_variant_space_rejects_unsupported_or_misaddressed_dimensions():
    unsupported = VariantSpace(
        spec_version=1,
        base_strategy=_strategy(),
        dimensions=[VariantDimension(
            name="regime.vix",
            path="/features/vix",
            values=[10, 20],
        )],
    )
    with pytest.raises(VariantSpaceError, match="not executable"):
        count_variants(unsupported)

    invalid_path = VariantSpace(
        spec_version=1,
        base_strategy=_strategy(),
        dimensions=[VariantDimension(
            name="fixed_lots",
            path="/capital",
            values=[1, 2],
        )],
    )
    with pytest.raises(VariantSpaceError, match="not allowed"):
        count_variants(invalid_path)


def test_variant_count_cap_is_enforced_before_generation(monkeypatch):
    monkeypatch.setattr(settings, "OPTIMIZATION_MAX_VARIANTS", 2)
    space = VariantSpace(
        spec_version=1,
        base_strategy=_strategy(),
        dimensions=[
            VariantDimension(
                name="condition_threshold",
                path="/cases/0/entry_when/0/rhs_value",
                values=[100, 101],
            ),
            VariantDimension(
                name="fixed_lots",
                path="/cases/0/legs/0/lots",
                values=[1, 2],
            ),
        ],
    )
    assert count_variants(space)["cap_exceeded"] is True
    with pytest.raises(VariantSpaceError, match="exceeds the configured cap"):
        generate_variants(space)

def test_bounded_alternatives_are_deterministic_and_include_the_base():
    space = VariantSpace(
        spec_version=1,
        base_strategy=_strategy(),
        dimensions=[
            VariantDimension(
                name="condition_threshold",
                path="/cases/0/entry_when/0/rhs_value",
                values=[100, 101, 102],
            ),
            VariantDimension(
                name="fixed_lots",
                path="/cases/0/legs/0/lots",
                values=[1, 2],
            ),
        ],
    )
    one_at_a_time = generate_one_at_a_time_variants(space)
    sample_one = generate_sampled_variants(space, sample_count=3, seed=17)
    sample_two = generate_sampled_variants(space, sample_count=3, seed=17)

    assert one_at_a_time[0]["strategy_config"]["cases"][0]["entry_when"][0]["rhs_value"] == 100
    assert len(one_at_a_time) == 4
    assert [item["variant_id"] for item in sample_one] == [
        item["variant_id"] for item in sample_two
    ]
    assert len(sample_one) == 3


def test_condition_ablation_generates_base_and_each_single_condition_removal():
    base = _strategy()
    base["cases"][0]["entry_when"].append({
        "lhs": "Current Candle Close",
        "op": "<",
        "rhs_value": 120,
    })
    base["cases"][0]["exit_when"] = [{
        "lhs": "Current Candle Close",
        "op": ">",
        "rhs_value": 130,
    }]
    variants = generate_condition_ablation_variants(
        VariantSpace(spec_version=1, base_strategy=base)
    )

    assert len(variants) == 4
    assert variants[0]["overrides"] == {}
    removals = [item["overrides"]["path"] for item in variants[1:]]
    assert removals == [
        "/cases/0/entry_when/0",
        "/cases/0/entry_when/1",
        "/cases/0/exit_when/0",
    ]
    assert len({item["variant_id"] for item in variants}) == 4


def test_condition_ablation_does_not_silently_ignore_dimensions():
    space = VariantSpace(
        spec_version=1,
        base_strategy=_strategy(),
        dimensions=[
            VariantDimension(
                name="fixed_lots",
                path="/cases/0/legs/0/lots",
                values=[1, 2],
            ),
        ],
    )
    with pytest.raises(VariantSpaceError, match="dimensions must be empty"):
        generate_condition_ablation_variants(space)


def test_catalog_is_explicit_about_partial_and_unavailable_dimensions():
    catalog = {item["name"]: item for item in capability_catalog()}
    assert catalog["contract.premium_nearest"]["status"] == "PARTIAL"
    assert catalog["contract.premium_nearest"]["proof_test"]
    assert catalog["contract.delta_target"]["status"] == "NOT_SUPPORTED"
    assert catalog["contract.delta_target"]["reason"]
    assert catalog["exits.atr_multiple"]["status"] == "NOT_SUPPORTED"
    assert "not implemented" in catalog["exits.atr_multiple"]["reason"]
    assert catalog["execution.charge_profile"]["status"] == "NOT_SUPPORTED"
    assert "authoritative" in catalog["execution.charge_profile"]["reason"]
    assert catalog["sizing.direction"]["changes"] == "SIGNAL"
    assert catalog["indicators.type_swaps"]["status"] == "NOT_SUPPORTED"
    for item in catalog.values():
        if item["status"] == "SUPPORTED":
            assert item["proof_test"]
        if item["status"] != "SUPPORTED":
            assert item["reason"]
