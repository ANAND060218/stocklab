import asyncio
import json
import unittest

from backend.app.ai.security import validate_provider_url
from backend.app.ai.strategy import (
    strategy_capabilities,
    validate_strategy_config,
)
from backend.app.ai.tools import (
    execute_tool,
    get_application_context_tool,
    get_indicator_registry_tool,
    tool_definitions,
    tool_permission,
)
from backend.app.api.ai import _system_prompt
from backend.app.api.backtest import get_strategy_templates
from backend.app.strategies.condition_registry import (
    canonical_condition_operator,
    evaluate_condition_operator,
    strategy_field_schemas,
)


class AIAgentContractTests(unittest.TestCase):
    def test_system_prompt_requires_structured_evidence_based_strategy_responses(self):
        prompt = _system_prompt({"context": {}, "custom_instructions": ""})
        self.assertIn("Draft status; Implemented and validated", prompt)
        self.assertIn("Never invent placeholder prices", prompt)
        self.assertIn("only if applicable", prompt)
        self.assertIn("Report validation, backtest, and optimization outcomes only", prompt)
        self.assertIn("natural-language request is not approval", prompt)
        self.assertIn("VERIFIED_ENGINE_RESULT", prompt)
        self.assertIn("discover_optimization_data_sources", prompt)
        self.assertIn("never invent archive hashes", prompt)
        self.assertIn("per-variant preflight", prompt)

    def test_strategy_validation_uses_runtime_operator_registry(self):
        capabilities = strategy_capabilities()
        self.assertIn("CROSSES_ABOVE", capabilities["operators"])
        self.assertEqual(canonical_condition_operator("Crosses Above"), "CROSSES_ABOVE")
        self.assertTrue(evaluate_condition_operator(
            ">",
            {
                "current_lhs": 4,
                "current_rhs": 3,
                "previous_lhs": 2,
                "previous_rhs": 3,
                "condition": {},
            },
        ))

    def test_strategy_validator_rejects_unregistered_operator_and_fields(self):
        config = {
            "instrument": "NIFTY 50",
            "timeframe": "5m",
            "cases": [{
                "entry_when": [{
                    "lhs": "Current Candle Close",
                    "op": "DOES_NOT_EXIST",
                    "rhs_value": 1,
                }],
                "exit_when": [],
                "legs": [],
            }],
            "unexpected": True,
        }
        result = validate_strategy_config(config)
        self.assertFalse(result["valid"])
        self.assertTrue(any("DOES_NOT_EXIST" in error for error in result["errors"]))
        self.assertTrue(any("unexpected" in error for error in result["errors"]))

    def test_strategy_schema_and_tools_are_runtime_discovered(self):
        context = strategy_capabilities()
        self.assertEqual(set(context["schema"]["properties"]), set(strategy_field_schemas()))
        tools = {item["function"]["name"] for item in tool_definitions()}
        self.assertIn("get_application_context", tools)
        self.assertIn("run_strategy_backtest", tools)
        self.assertIn("list_deployed_strategies", tools)
        self.assertIn("run_optimizer_baseline_backtest", tools)
        self.assertIn("discover_optimization_data_sources", tools)
        self.assertIn("prepare_optimization", tools)
        self.assertIn("get_optimization_job_status", tools)
        self.assertIn("get_optimization_job_results", tools)
        self.assertNotIn("optimize_strategy", tools)
        self.assertEqual(
            tool_permission("optimize_strategy"),
            "legacy_optimizer_disabled",
        )
        forbidden_tools = {
            "place_order",
            "place_live_order",
            "submit_order",
            "deploy_strategy",
            "deploy_live_strategy",
            "activate_strategy",
        }
        self.assertTrue(forbidden_tools.isdisjoint(tools))

    def test_application_context_is_compact_and_dynamically_discovered(self):
        context = asyncio.run(get_application_context_tool({}, None, "test"))
        self.assertLess(len(json.dumps(context)), 12000)
        self.assertEqual(set(context["indicators"]), set(strategy_capabilities()["indicators"]))
        self.assertEqual(
            {template["id"] for template in context["strategy"]["templates"]},
            {template["id"] for template in get_strategy_templates()},
        )

    def test_indicator_registry_tool_returns_awaited_registry(self):
        registry = asyncio.run(get_indicator_registry_tool({}, None, "test"))
        self.assertIsInstance(registry, dict)
        self.assertNotIn("coroutine object", str(registry))

    def test_existing_full_strategy_templates_pass_backend_validation(self):
        complete = [
            item for item in get_strategy_templates()
            if item.get("instrument") and item.get("timeframe")
        ]
        self.assertGreater(len(complete), 0)
        invalid = [
            (item.get("name"), validate_strategy_config(item)["errors"])
            for item in complete
            if not validate_strategy_config(item)["valid"]
        ]
        self.assertEqual(invalid, [])

    def test_tool_permission_is_checked_server_side(self):
        with self.assertRaises(PermissionError):
            asyncio.run(execute_tool("get_application_context", {}, None, "test", {"read": False}))

    def test_provider_url_requires_https_for_remote_hosts(self):
        self.assertEqual(validate_provider_url("http://localhost:11434/v1"), "http://localhost:11434/v1")
        self.assertEqual(validate_provider_url("https://provider.example/v1"), "https://provider.example/v1")
        with self.assertRaises(ValueError):
            validate_provider_url("http://provider.example/v1")
        with self.assertRaises(ValueError):
            validate_provider_url("https://user:password@provider.example/v1")


if __name__ == "__main__":
    unittest.main()
