import asyncio
import unittest

from fastapi import HTTPException

from algoverse_unified_engine import AlgoverseEngine
from backend.app.api.backtest import get_strategy_templates, run_algoverse_strategy
from backend.app.strategies.algoverse_templates import (
    get_predefined_algoverse_templates,
)
from backend.app.strategies.canonical_schema import validate_canonical_strategy


class AlgoverseTemplateRegistryTests(unittest.TestCase):
    def test_primary_strategy_templates_are_complete_and_unique(self):
        templates = get_predefined_algoverse_templates()
        expected = {
            "long_call", "long_put", "short_call", "short_put",
            "long_straddle", "short_straddle", "long_strangle", "short_strangle",
            "bull_call_spread", "bear_put_spread", "bull_put_spread", "bear_call_spread",
            "iron_condor", "iron_butterfly", "call_butterfly", "put_butterfly",
            "calendar_spread", "diagonal_spread", "ratio_spread", "jade_lizard",
            "broken_wing_butterfly",
        }

        self.assertEqual({template["id"] for template in templates}, expected)
        self.assertEqual(len(templates), len(expected))
        for template in templates:
            with self.subTest(template=template["id"]):
                metadata = template["strategy_metadata"]
                case = template["cases"][0]
                self.assertEqual(metadata["leg_count"], len(case["legs"]))
                self.assertTrue(case["entry_when"])
                self.assertTrue(case["exit_when"])
                for condition_group in (case["entry_when"], case["exit_when"]):
                    ids = [condition["id"] for condition in condition_group]
                    self.assertEqual(len(ids), len(set(ids)))
                self.assertTrue(all(leg["segment"] == "Option" for leg in case["legs"]))
                self.assertTrue(all(leg["lots"] > 0 for leg in case["legs"]))

    def test_calendar_and_diagonal_use_distinct_expiries_per_leg(self):
        templates = {
            template["id"]: template
            for template in get_predefined_algoverse_templates()
        }
        for template_id in ("calendar_spread", "diagonal_spread"):
            expiries = [
                leg["expiry"]
                for leg in templates[template_id]["cases"][0]["legs"]
            ]
            self.assertEqual(expiries, ["Current Week", "Next Week"])

    def test_new_iron_condor_template_defaults_to_nearest_expiry(self):
        template = next(
            item for item in get_predefined_algoverse_templates()
            if item["id"] == "iron_condor"
        )
        self.assertEqual(
            [leg["expiry"] for leg in template["cases"][0]["legs"]],
            ["NEAREST_EXPIRY"] * 4,
        )
        api_templates = [
            item for item in get_strategy_templates()
            if item["id"] == "iron_condor"
        ]
        self.assertTrue(api_templates)
        self.assertTrue(all(
            leg["expiry"] == "NEAREST_EXPIRY"
            for item in api_templates
            for strategy_case in item["cases"]
            for leg in strategy_case["legs"]
        ))

    def test_iron_condor_rejects_mixed_resolved_expiries(self):
        engine = AlgoverseEngine({"name": "Iron Condor", "capital": 100000})
        case = {"name": "Case 1"}

        with self.assertRaisesRegex(ValueError, "one common listed expiry"):
            engine._validate_iron_condor_expiry(
                case,
                [{"expiry": "2026-10-27"}, {"expiry": "2026-11-03"}],
            )

        engine._validate_iron_condor_expiry(
            case,
            [{"expiry": "2026-10-27"}] * 4,
        )

    def test_unbounded_or_asymmetric_risk_requires_acknowledgement(self):
        templates = {
            template["id"]: template
            for template in get_predefined_algoverse_templates()
        }
        for template_id in (
            "short_call", "short_put", "short_straddle", "short_strangle",
            "ratio_spread", "jade_lizard", "broken_wing_butterfly",
        ):
            with self.subTest(template=template_id):
                metadata = templates[template_id]["strategy_metadata"]
                self.assertTrue(metadata["risk_acknowledgement_required"])
                self.assertTrue(metadata["risk_warning"])

    def test_templates_are_copied_and_exposed_through_existing_api(self):
        templates = get_predefined_algoverse_templates()
        templates[0]["name"] = "mutated"
        self.assertEqual(
            get_predefined_algoverse_templates()[0]["name"],
            "Long Call",
        )

        api_ids = {template["id"] for template in get_strategy_templates()}
        self.assertTrue(
            {template["id"] for template in get_predefined_algoverse_templates()}
            .issubset(api_ids)
        )

    def test_all_api_templates_are_v2_and_execution_ready(self):
        for template in get_strategy_templates():
            with self.subTest(template=template["id"]):
                result = validate_canonical_strategy(template)
                self.assertTrue(result["execution_ready"], result["issues"])
                self.assertEqual(
                    result["normalized_config"]["schema_version"],
                    2,
                )
                self.assertEqual(result["issues"], [])

    def test_backtest_rejects_risk_acknowledgement_templates_without_ack(self):
        template = next(
            item for item in get_predefined_algoverse_templates()
            if item["id"] == "short_call"
        )
        with self.assertRaises(HTTPException) as raised:
            asyncio.run(run_algoverse_strategy(template))

        self.assertEqual(raised.exception.status_code, 400)
        self.assertIn("unlimited theoretical loss", raised.exception.detail)


if __name__ == "__main__":
    unittest.main()
