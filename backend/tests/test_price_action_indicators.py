import unittest

import numpy as np
import pandas as pd

from algoverse_unified_engine import AlgoverseEngine
from backend.app.indicators import (
    calculate_indicator_series,
    indicator_output_labels,
    normalize_indicator_settings,
)
from backend.app.indicators.price_action import pivot_outputs


def frame(rows, times=None):
    index = times if times is not None else pd.date_range(
        "2026-01-05 09:15", periods=len(rows), freq="min", tz="Asia/Kolkata"
    )
    return pd.DataFrame(rows, index=index, columns=["open", "high", "low", "close", "volume"], dtype=float)


class PriceActionIndicatorTests(unittest.TestCase):
    def test_pivot_methods_use_previous_completed_daily_bar(self):
        data = frame(
            [
                (11, 12, 8, 10, 100),
                (10, 11, 9, 11, 100),
            ],
            pd.DatetimeIndex([
                "2026-01-05 09:15+05:30",
                "2026-01-06 09:15+05:30",
            ]),
        )
        traditional = pivot_outputs(data, "TRADITIONAL", "Asia/Kolkata")
        self.assertAlmostEqual(traditional["Pivot Traditional PP"].iloc[-1], 10)
        self.assertAlmostEqual(traditional["Pivot Traditional R1"].iloc[-1], 12)
        self.assertAlmostEqual(traditional["Pivot Traditional S1"].iloc[-1], 8)
        fibonacci = pivot_outputs(data, "FIBONACCI", "Asia/Kolkata")
        self.assertAlmostEqual(fibonacci["Pivot Fibonacci R1"].iloc[-1], 11.528)
        camarilla = pivot_outputs(data, "CAMARILLA", "Asia/Kolkata")
        self.assertAlmostEqual(camarilla["Pivot Camarilla R4"].iloc[-1], 12.2)
        woodie = pivot_outputs(data, "WOODIE", "Asia/Kolkata")
        self.assertAlmostEqual(woodie["Pivot Woodie PP"].iloc[-1], 10)
        demark = pivot_outputs(data, "DEMARK", "Asia/Kolkata")
        self.assertAlmostEqual(demark["Pivot Demark PP"].iloc[-1], 9.5)
        self.assertTrue(traditional["Pivot Traditional PP"].iloc[:1].isna().all())

    def test_cpr_preserves_bc_tc_and_normalizes_top_bottom(self):
        data = frame(
            [(10, 12, 8, 11, 1), (11, 12, 10, 11, 1)],
            pd.DatetimeIndex(["2026-01-05 09:15+05:30", "2026-01-06 09:15+05:30"]),
        )
        values = calculate_indicator_series(data, [{"type": "CPR"}], False)
        self.assertAlmostEqual(values["CPR BC"].iloc[-1], 10)
        self.assertAlmostEqual(values["CPR TC"].iloc[-1], 10.6666666667)
        self.assertEqual(values["CPR Top"].iloc[-1], values["CPR TC"].iloc[-1])
        self.assertEqual(values["CPR Bottom"].iloc[-1], values["CPR BC"].iloc[-1])

    def test_previous_period_levels_are_carried_forward_without_current_period_leak(self):
        times = pd.DatetimeIndex([
            "2026-01-05 09:15+05:30", "2026-01-05 09:16+05:30",
            "2026-01-06 09:15+05:30",
        ])
        data = frame([(10, 12, 8, 11, 1), (11, 13, 9, 12, 1), (13, 14, 12, 13, 1)], times)
        values = calculate_indicator_series(
            data,
            [{"type": "PREVIOUS_LEVELS", "previous_period": "DAY"}],
            False,
        )
        self.assertTrue(values["Previous Day High"].iloc[:2].isna().all())
        self.assertEqual(values["Previous Day High"].iloc[-1], 13)
        self.assertEqual(values["Previous Day Low"].iloc[-1], 8)

    def test_opening_range_only_appears_after_full_window(self):
        times = pd.date_range("2026-01-05 09:15", periods=7, freq="min", tz="Asia/Kolkata")
        data = frame([(10, 11 + i, 9 - i, 10, 1) for i in range(7)], times)
        values = calculate_indicator_series(data, [{"type": "OPENING_RANGE", "minutes": 5}], False)
        self.assertTrue(values["Opening Range 5m High"].iloc[:5].isna().all())
        self.assertEqual(values["Opening Range 5m High"].iloc[5], 15)
        self.assertEqual(values["Opening Range 5m Low"].iloc[5], 5)

    def test_confirmed_swing_uses_confirmation_timestamp(self):
        data = frame([
            (2, 3, 1, 2, 1), (3, 4, 2, 3, 1), (4, 7, 3, 5, 1),
            (3, 5, 2, 3, 1), (2, 3, 1, 2, 1),
        ])
        values = calculate_indicator_series(
            data,
            [{"type": "SWING_STRUCTURE", "left_bars": 1, "right_bars": 1}],
            False,
        )
        swings = values["Swing Structure Swing High Confirmed"]
        self.assertTrue(np.isnan(swings.iloc[2]))
        self.assertEqual(swings.iloc[3], 7)

    def test_fvg_boundaries_fill_and_invalidation(self):
        data = frame([
            (9, 10, 8, 9, 1),
            (10, 12, 9, 11, 1),
            (12, 13, 11, 12, 1),
            (11, 12, 10.5, 11, 1),
            (10, 10.5, 9.5, 9.8, 1),
        ])
        values = calculate_indicator_series(data, [{"type": "FAIR_VALUE_GAP"}], False)
        self.assertEqual(values["Bullish FVG Created"].iloc[2], 1)
        self.assertEqual(values["Bullish FVG Top"].iloc[3], 11)
        self.assertEqual(values["Bullish FVG Bottom"].iloc[3], 10)
        self.assertEqual(values["Bullish FVG Mitigated"].iloc[3], 1)
        self.assertEqual(values["Bullish FVG Fill %"].iloc[3], 50)
        self.assertEqual(values["Bullish FVG Invalidated"].iloc[4], 1)

    def test_structure_events_and_zone_outputs_are_in_strategy_series(self):
        data = frame([
            (7, 8, 5, 7, 1),
            (8, 10, 6, 9, 1),
            (9, 9, 7, 8, 1),
            (9, 11, 8, 10.5, 1),
            (8, 9, 6, 7, 1),
            (6, 8, 4, 6, 1),
            (7, 9, 5, 7, 1),
            (6, 7, 3, 4, 1),
            (5, 8, 4, 5, 1),
            (4, 7, 2, 2.5, 1),
        ])
        settings = [
            {"type": "STRUCTURE_EVENTS", "left_bars": 1, "right_bars": 1},
            {"type": "ORDER_BLOCKS", "left_bars": 1, "right_bars": 1, "atr_period": 1, "displacement_atr": 0.1},
            {"type": "SUPPLY_DEMAND", "base_bars": 2, "atr_period": 1, "displacement_atr": 0.1},
        ]
        values = calculate_indicator_series(data, settings, False)
        self.assertEqual(values["Bullish BOS"].iloc[3], 1)
        self.assertEqual(values["Bearish CHoCH"].iloc[9], 1)
        self.assertTrue(values["Order Block Bullish Created"].eq(1).any())
        self.assertTrue(values["Supply/Demand Demand Created"].eq(1).any())

    def test_sweep_equal_levels_zigzag_confirmation_and_prefix_causality(self):
        sweep_data = frame([
            (8, 9, 7, 8, 1),
            (9, 10, 8, 9, 1),
            (8, 9, 7, 8, 1),
            (9, 11, 8, 9.5, 1),
        ])
        equal_data = frame([
            (8, 9, 7, 8, 1),
            (9, 10, 8, 9, 1),
            (8, 9, 7, 8, 1),
            (8, 9, 7, 8, 1),
            (10, 10.05, 8, 9, 1),
            (9, 9.5, 7, 8, 1),
            (8, 9, 6, 7, 1),
        ])
        settings = [
            {"type": "STRUCTURE_EVENTS", "left_bars": 1, "right_bars": 1,
             "tolerance_type": "TICKS", "tolerance": 2, "tick_size": 0.05, "min_separation": 3},
            {"type": "SWING_STRUCTURE", "left_bars": 1, "right_bars": 1,
             "threshold_type": "ABSOLUTE", "threshold": 2, "atr_period": 1},
            {"type": "FIBONACCI", "left_bars": 1, "right_bars": 1},
            {"type": "FAIR_VALUE_GAP"},
        ]
        sweep = calculate_indicator_series(sweep_data, [settings[0]], False)
        full = calculate_indicator_series(equal_data, settings, False)
        self.assertEqual(sweep["Liquidity Sweep Above High"].iloc[3], 1)
        self.assertEqual(full["Equal High Detected"].iloc[5], 1)
        self.assertAlmostEqual(full["Equal High Level"].iloc[6], 10.025)
        zigzag = full["Swing Structure ZigZag Confirmed"]
        self.assertTrue(np.isnan(zigzag.iloc[1]))
        self.assertEqual(zigzag.iloc[2], 10)
        for name, series in full.items():
            prefix = calculate_indicator_series(equal_data.iloc[:6], settings, False)[name]
            pd.testing.assert_series_equal(series.iloc[:6].reset_index(drop=True), prefix.reset_index(drop=True))

    def test_all_price_action_output_names_are_backtest_columns(self):
        data = frame([(10, 12, 8, 11, 1)] * 4, pd.date_range(
            "2026-01-05 09:15", periods=4, freq="D", tz="Asia/Kolkata"
        ))
        settings = [
            {"type": "PIVOT_POINTS"},
            {"type": "CPR"},
            {"type": "PREVIOUS_LEVELS"},
            {"type": "OPENING_RANGE"},
            {"type": "FIBONACCI"},
            {"type": "SWING_STRUCTURE"},
            {"type": "FAIR_VALUE_GAP"},
            {"type": "STRUCTURE_EVENTS"},
            {"type": "ORDER_BLOCKS"},
            {"type": "SUPPLY_DEMAND"},
        ]
        normalized = normalize_indicator_settings(settings)
        values = calculate_indicator_series(data, normalized, False)
        for item in normalized:
            self.assertTrue(set(indicator_output_labels(item)).issubset(values))

    def test_algoverse_resolves_price_action_level_condition_values(self):
        data = frame(
            [(11, 12, 8, 10, 1), (10, 11, 9, 11, 1)],
            pd.DatetimeIndex(["2026-01-05 09:15+05:30", "2026-01-06 09:15+05:30"]),
        )
        engine = AlgoverseEngine({
            "instrument": "NIFTY 50",
            "indicator_config": [{"type": "PIVOT_POINTS", "method": "TRADITIONAL"}],
        })
        prepared = engine._prepare_indicators(data)
        self.assertEqual(engine._resolve_indicator_val("Pivot Traditional R1", 1, prepared), 12)

    def test_fibonacci_and_range_parameters_validate(self):
        with self.assertRaises(ValueError):
            normalize_indicator_settings([{"type": "OPENING_RANGE", "minutes": 0}])
        with self.assertRaises(ValueError):
            normalize_indicator_settings([{"type": "PIVOT_POINTS", "method": "UNKNOWN"}])
        self.assertEqual(
            normalize_indicator_settings([{"type": "FIBONACCI"}])[0]["right_bars"],
            3,
        )


if __name__ == "__main__":
    unittest.main()
