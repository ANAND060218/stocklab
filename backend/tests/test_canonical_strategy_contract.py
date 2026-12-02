import asyncio
import unittest

import pandas as pd

from algoverse_unified_engine import AlgoverseEngine
from backend.app.strategies.canonical_schema import (
    build_execution_plan,
    capability_registry,
    migrate_strategy_config,
    validate_canonical_strategy,
)


def _strategy():
    return {
        "name": "Contract test",
        "instrument": "NIFTY 50",
        "timeframe": "5m",
        "capital": 100000,
        "trading_window": {"start_time": "09:15", "end_time": "15:15"},
        "cases": [{
            "case_id": 2,
            "priority": 2,
            "entry_when": [{
                "lhs": "Current Candle Close",
                "op": ">",
                "rhs_value": 100,
            }],
            "exit_when": [{
                "lhs": "Time",
                "op": ">=",
                "rhs_value": "15:15",
            }],
            "legs": [{
                "leg_id": 1,
                "segment": "Option",
                "action": "Buy",
                "option_type": "CE",
                "strike_selection": "ATM",
                "expiry": "Current Week",
                "lots": 1,
            }],
        }],
    }


class CanonicalStrategyContractTests(unittest.TestCase):
    def test_legacy_condition_values_keep_behavior_after_normalization(self):
        config = {
            "schema_version": 1,
            "name": "Legacy condition compatibility",
            "instrument": "RELIANCE",
            "timeframe": "5m",
            "capital": 100_000,
            "slippage": 0,
            "transaction_costs": {"exchange": "NSE"},
            "trading_window": {
                "start_time": "09:15",
                "end_time": "15:14",
            },
            "risk_management": {
                "max_transactions_per_day": 1,
            },
            "cases": [{
                "case_id": 1,
                "entry_when": [{
                    "indicator": "Time",
                    "operator": ">=",
                    "value": "09:20",
                }],
                "exit_when": [{
                    "indicator": "Time",
                    "operator": ">=",
                    "value": "09:30",
                }],
                "legs": [{
                    "segment": "Equity",
                    "action": "Buy",
                    "lots": 1,
                }],
            }],
        }
        normalized = validate_canonical_strategy(config)
        self.assertTrue(normalized["execution_ready"])
        frame = pd.DataFrame(
            {
                "open": [100.0] * 5,
                "high": [101.0] * 5,
                "low": [99.0] * 5,
                "close": [100.0] * 5,
                "volume": [10] * 5,
            },
            index=pd.date_range(
                "2026-01-05 09:15",
                periods=5,
                freq="5min",
                tz="Asia/Kolkata",
            ),
        )
        raw_result = asyncio.run(AlgoverseEngine(config).run(frame))
        normalized_result = asyncio.run(
            AlgoverseEngine(normalized["normalized_config"]).run(frame)
        )

        self.assertEqual(raw_result["trades"][0]["exit_time"], "05 Jan 2026 09:30")
        self.assertEqual(
            normalized_result["trades"][0]["exit_time"],
            raw_result["trades"][0]["exit_time"],
        )
        self.assertEqual(
            normalized_result["trades"][0]["exit_reason"],
            raw_result["trades"][0]["exit_reason"],
        )

    def test_legacy_config_is_migrated_without_dropping_fields(self):
        config = _strategy()
        config["legacy_metadata"] = {"source": "saved-strategy"}
        result = validate_canonical_strategy(config)
        self.assertFalse(result["valid"])
        self.assertTrue(any("legacy_metadata" in issue["field_path"] for issue in result["issues"]))
        self.assertTrue(any("schema_version" in warning for warning in result["warnings"]))

    def test_validation_returns_structured_blocking_issues(self):
        config = _strategy()
        config["cases"][0]["entry_when"][0]["op"] = "NOT_REGISTERED"
        result = validate_canonical_strategy(config)
        self.assertFalse(result["valid"])
        issue = next(item for item in result["issues"] if item["error_code"] == "UNSUPPORTED_OPERATOR")
        self.assertEqual(issue["field_path"], "cases[0].conditions[0].op")
        self.assertTrue(issue["blocks_execution"])
        self.assertIn("suggested_correction", issue)

    def test_expiry_selection_accepts_supported_values_and_rejects_unknown_values(self):
        config = _strategy()
        config["cases"][0]["legs"][0]["expiry"] = "EXACT_EXPIRY:2026-10-27"
        result = validate_canonical_strategy(config)
        self.assertFalse(any(
            issue["error_code"] == "INVALID_EXPIRY_SELECTION"
            for issue in result["issues"]
        ))

        config["cases"][0]["legs"][0]["expiry"] = "NEXT_AVAILABLE"
        result = validate_canonical_strategy(config)
        issue = next(
            issue for issue in result["issues"]
            if issue["error_code"] == "INVALID_EXPIRY_SELECTION"
        )
        self.assertEqual(issue["field_path"], "cases[0].legs[0].expiry")

    def test_saved_expiry_choice_is_not_rewritten_during_validation(self):
        config = _strategy()
        result = validate_canonical_strategy(config)
        self.assertEqual(
            result["normalized_config"]["cases"][0]["legs"][0]["expiry"],
            "Current Week",
        )

    def test_version_two_strike_selectors_validate_and_delta_requires_real_greeks(self):
        config = _strategy()
        config["schema_version"] = 2
        config["cases"][0]["legs"][0].pop("strike_selection")
        config["cases"][0]["legs"][0]["strike_selector"] = {
            "kind": "DISTANCE_POINTS",
            "distance_points": 100,
            "moneyness": "OTM",
        }
        supported = validate_canonical_strategy(config)
        self.assertTrue(supported["execution_ready"])
        self.assertEqual(
            supported["normalized_config"]["cases"][0]["legs"][0]["strike_selector"]["kind"],
            "DISTANCE_POINTS",
        )

        config["cases"][0]["legs"][0]["strike_selector"] = {
            "kind": "DELTA_TARGET",
            "target_delta": 0.3,
        }
        unsupported = validate_canonical_strategy(config)
        self.assertFalse(unsupported["execution_ready"])
        self.assertTrue(any(
            issue["error_code"] == "HISTORICAL_GREEKS_UNAVAILABLE"
            for issue in unsupported["issues"]
        ))

    def test_builtin_indicators_are_available_without_explicit_indicator_config(self):
        config = _strategy()
        config["cases"][0]["entry_when"][0] = {
            "lhs": "EMA 9",
            "op": ">",
            "rhs_type": "indicator",
            "rhs_indicator": "EMA 21",
        }
        result = validate_canonical_strategy(config)
        self.assertTrue(result["execution_ready"])
        self.assertFalse(any(item["error_code"] == "UNKNOWN_REFERENCE" for item in result["issues"]))

    def test_execution_plan_is_deterministic_and_orders_cases(self):
        config = _strategy()
        config["cases"].append({
            "case_id": 1,
            "priority": 1,
            "entry_when": [],
            "exit_when": [],
            "legs": [{
                "leg_id": 2,
                "segment": "Equity",
                "action": "Buy",
                "lots": 1,
            }],
        })
        first = build_execution_plan(config)
        second = build_execution_plan(config)
        self.assertTrue(first["execution_ready"])
        self.assertEqual(first["plan"], second["plan"])
        self.assertEqual([item["case_id"] for item in first["plan"]["cases"]], [1, 2])
        self.assertEqual(first["plan"]["required_timeframes"], ["5m"])
        self.assertEqual(first["plan"]["required_historical_data"], True)

    def test_capability_registry_labels_data_requirements(self):
        capabilities = capability_registry()
        self.assertEqual(capabilities["schema_version"], 2)
        self.assertEqual(capabilities["execution"]["live_order_placement"], "unsupported")
        self.assertEqual(
            capabilities["indicators"]["BID_ASK_IMBALANCE"]["status"],
            "requires_market_data",
        )

    def test_unknown_nested_config_keys_return_json_paths(self):
        config = _strategy()
        config["features"] = {"unrecognized_switch": True}
        result = validate_canonical_strategy(config)

        self.assertFalse(result["valid"])
        self.assertTrue(any(
            issue["path"] == "features.unrecognized_switch"
            and issue["code"] == "SCHEMA_INVALID"
            for issue in result["issues"]
        ))
        for field in (
            "risk_management",
            "exit_rules",
            "position_sizing",
            "transaction_costs",
            "fill_timing",
        ):
            config = _strategy()
            config[field] = {"unrecognized_switch": True}
            result = validate_canonical_strategy(config)
            self.assertTrue(any(
                issue["path"] == f"{field}.unrecognized_switch"
                for issue in result["issues"]
            ), field)

    def test_D81_v1_migration_normalizes_exits_reentry_slippage_and_daily_loss(self):
        config = _strategy()
        config.update({
            "schema_version": 1,
            "slippage": 0.1,
            "exit_rules": {"stop_loss_points": 12},
            "features": {
                "re_entry": True,
                "max_re_entries": 2,
                "re_entry_trigger": "on_sl",
                "breathing_space_candles": 3,
            },
            "risk_management": {
                "daily_max_loss": -1500,
                "daily_max_profit": None,
                "transaction_sl_pct": None,
                "transaction_tp_pct": None,
            },
        })
        migrated, warnings = migrate_strategy_config(config)
        migrated_again, _ = migrate_strategy_config(migrated)

        self.assertEqual(migrated["schema_version"], 2)
        self.assertEqual(migrated_again, migrated)
        self.assertEqual(migrated["exit_rules"]["premium_sl_pts"], 12)
        self.assertNotIn("stop_loss_points", migrated["exit_rules"])
        self.assertEqual(migrated["reentry_policy"], {
            "enabled": True,
            "max_reentries": 2,
            "cooldown_candles": 3,
            "trigger": "on_sl",
        })
        self.assertEqual(migrated["risk_management"]["daily_max_loss"], 1500)
        self.assertIsNone(migrated["risk_management"]["daily_max_profit"])
        validated = validate_canonical_strategy(config)
        self.assertIsNone(
            validated["normalized_config"]["risk_management"]["daily_max_profit"]
        )
        self.assertEqual(migrated["slippage"]["mode"], "fixed_points")
        self.assertTrue(any("premium_sl_pts" in warning for warning in warnings))
        self.assertTrue(any("daily_max_loss" in warning for warning in warnings))

    def test_zero_stop_and_synthetic_pricing_in_paper_are_rejected(self):
        config = _strategy()
        config["risk_management"] = {"transaction_sl_pct": 0}
        zero_stop = validate_canonical_strategy(config)
        self.assertFalse(zero_stop["valid"])
        self.assertTrue(any(
            issue["path"] == "risk_management.transaction_sl_pct"
            for issue in zero_stop["issues"]
        ))

        config = _strategy()
        config["mode"] = "paper"
        config["pricing_mode"] = "historical_with_synthetic_fallback"
        paper_fallback = validate_canonical_strategy(config)
        self.assertFalse(paper_fallback["execution_ready"])
        self.assertTrue(any(
            issue["code"] == "INCOMPATIBLE_PRICING_MODE"
            for issue in paper_fallback["issues"]
        ))


if __name__ == "__main__":
    unittest.main()
