import unittest

from backend.app.optimization.robustness import (
    build_neighbor_probes,
    build_slippage_probes,
    build_timeframe_probe,
    summarize_validation_trades,
)
from backend.app.optimization.variant_space import VariantDimension


def _strategy():
    return {
        "schema_version": 2,
        "name": "Robustness fixture",
        "instrument": "RELIANCE",
        "timeframe": "5m",
        "from_date": "2025-01-06",
        "to_date": "2025-01-08",
        "capital": 100000,
        "slippage": 0.1,
        "trading_window": {"start_time": "09:15", "end_time": "15:14"},
        "cases": [
            {
                "case_id": 1,
                "entry_when": [
                    {
                        "lhs": "Current Candle Close",
                        "op": ">",
                        "rhs_value": 10000,
                    }
                ],
                "exit_when": [],
                "legs": [
                    {"segment": "Equity", "action": "Buy", "lots": 1},
                ],
            }
        ],
    }


class OptimizationRobustnessTests(unittest.TestCase):
    def test_validation_summaries_keep_costs_and_measure_concentration(self):
        trades = [
            {
                "entry_time": "06 Jan 2025 09:30",
                "day_of_week": "Monday",
                "profit": 100.0,
                "gross_profit": 120.0,
                "slippage_cost": 10.0,
                "transaction_costs": 10.0,
                "legs": [{"expiry": "2025-01-06"}],
            },
            {
                "entry_time": "07 Jan 2025 11:15",
                "day_of_week": "Tuesday",
                "profit": 50.0,
                "gross_profit": 60.0,
                "slippage_cost": 5.0,
                "transaction_costs": 5.0,
                "legs": [{"expiry": "2025-01-09"}],
            },
            {
                "entry_time": "08 Jan 2025 13:15",
                "day_of_week": "Wednesday",
                "profit": -25.0,
                "gross_profit": -20.0,
                "slippage_cost": 2.0,
                "transaction_costs": 3.0,
                "legs": [{"expiry": "2025-01-09"}],
            },
        ]

        report = summarize_validation_trades(
            trades,
            min_trade_count=3,
            total_variants_tried=10,
            sharpe_ratio=1.5,
        )

        self.assertEqual(report["trade_count"], 3)
        self.assertTrue(report["minimum_trade_count"]["met"])
        self.assertEqual(
            report["profit_concentration"]["share"],
            1.0,
        )
        self.assertEqual(
            report["performance_breakdowns"]["time_of_day"]["09:15-11:00"][
                "net_profit"
            ],
            100.0,
        )
        self.assertEqual(
            report["performance_breakdowns"]["expiry_status"]["expiry_day"][
                "trade_count"
            ],
            1,
        )
        self.assertEqual(report["expiry_breakdown_status"], "COMPUTED")
        self.assertEqual(
            report["multiple_testing_adjustment"]["status"],
            "APPROXIMATION",
        )

    def test_neighbors_slippage_and_timeframe_probes_are_concrete_validated_configs(self):
        strategy = _strategy()
        dimension = VariantDimension(
            name="condition_threshold",
            path="/cases/0/entry_when/0/rhs_value",
            values=[10000, 10001, 10002],
        )

        neighbors = build_neighbor_probes(strategy, [dimension])
        self.assertEqual([probe["value"] for probe in neighbors], [10001])
        self.assertEqual(
            neighbors[0]["strategy_config"]["cases"][0]["entry_when"][0][
                "rhs_value"
            ],
            10001,
        )

        slippage = build_slippage_probes(strategy)
        self.assertEqual(
            [probe["strategy_config"]["slippage"] for probe in slippage],
            [
                {"mode": "fixed_points", "value": 0.15},
                {"mode": "fixed_points", "value": 0.2},
            ],
        )
        self.assertEqual(
            build_timeframe_probe(strategy, "15m")["strategy_config"]["timeframe"],
            "15m",
        )

    def test_expiry_breakdown_and_slippage_sensitivity_are_not_fabricated(self):
        report = summarize_validation_trades(
            [
                {
                    "entry_time": "06 Jan 2025 09:30",
                    "profit": 10.0,
                    "legs": [],
                }
            ],
            min_trade_count=2,
            total_variants_tried=1,
            sharpe_ratio=None,
        )

        self.assertFalse(report["minimum_trade_count"]["met"])
        self.assertEqual(report["expiry_breakdown_status"], "NOT_RUN")
        self.assertEqual(
            report["multiple_testing_adjustment"]["status"],
            "NOT_RUN",
        )
