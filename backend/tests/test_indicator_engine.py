import asyncio
import copy
import json
import unittest
import warnings
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import numpy as np
import pandas as pd
import pytest

from algoverse_unified_engine import AlgoverseEngine
from backend.app.api import backtest, market_data
from backend.app.indicators import (
    IndicatorCalculator,
    calculate_indicator_series,
    indicator_data_status,
    indicator_output_labels,
    indicator_registry,
    normalize_indicator_settings,
)
from backend.app.market_data.upstox_derivatives import (
    HistoricalMarketDataError,
    UpstoxDerivativesData,
    attach_index_futures_candles,
)


def candles(close, high=None, low=None, volume=None, open_=None, index=None):
    close = pd.Series(close, index=index, dtype=float)
    return pd.DataFrame(
        {
            "open": pd.Series(open_ if open_ is not None else close, index=close.index, dtype=float),
            "high": pd.Series(high if high is not None else close + 1, index=close.index, dtype=float),
            "low": pd.Series(low if low is not None else close - 1, index=close.index, dtype=float),
            "close": close,
            "volume": pd.Series(volume if volume is not None else np.ones(len(close)), index=close.index, dtype=float),
        },
        index=close.index,
    )


class IndicatorFormulaTests(unittest.TestCase):
    def test_default_indicator_settings_are_fully_normalized(self):
        settings = normalize_indicator_settings(None)
        vwap = next(item for item in settings if item["type"] == "VWAP")

        self.assertIn("band_multiplier", vwap)
        self.assertEqual(len(indicator_output_labels(vwap)), 3)

    def test_market_candle_compatibility_fields_use_shared_engine(self):
        index = pd.date_range("2026-01-01", periods=30, freq="5min", tz="UTC")
        close = np.linspace(100, 129, len(index))
        frame = candles(close, index=index)
        settings = [
            {"type": "EMA", "period": 9},
            {"type": "EMA", "period": 21},
            {"type": "RSI", "period": 14},
            {"type": "SUPERTREND", "period": 10, "multiplier": 3},
            {"type": "STOCH", "period": 5, "k_smooth": 3, "d_smooth": 2},
            {"type": "CCI", "period": 5, "price_source": "HLC3"},
        ]
        expected = calculate_indicator_series(frame, settings, False)
        futures_data = SimpleNamespace(
            get_futures_candles=AsyncMock(return_value=frame),
            close=AsyncMock(),
        )

        with (
            patch.object(market_data.settings, "UPSTOX_ACCESS_TOKEN", "test-token"),
            patch.object(
                market_data,
                "UpstoxDerivativesData",
                return_value=futures_data,
            ),
            patch(
                "backend.app.market_data.upstox_history.get_historical_candles",
                new_callable=AsyncMock,
                return_value=frame,
            ),
            patch(
                "backend.app.market_data.upstox_history.get_intraday_candles",
                new_callable=AsyncMock,
                return_value=frame.iloc[0:0],
            ),
        ):
            response = asyncio.run(
                market_data.get_candles(
                    "NIFTY 50",
                    timeframe="5m",
                    days=7,
                    indicator_config=json.dumps(settings),
                )
            )

        last_candle = response.candles[-1]
        self.assertEqual(last_candle.ema9, round(expected["EMA 9"].iloc[-1], 2))
        self.assertEqual(last_candle.ema21, round(expected["EMA 21"].iloc[-1], 2))
        self.assertEqual(last_candle.rsi, round(expected["RSI (14)"].iloc[-1], 2))
        self.assertEqual(
            last_candle.supertrend,
            round(expected["Supertrend (10, 3)"].iloc[-1], 2),
        )
        self.assertEqual(
            last_candle.indicator_values["Stochastic (5, 3, 2, SMA/SMA) %K"],
            round(expected["Stochastic (5, 3, 2, SMA/SMA) %K"].iloc[-1], 6),
        )
        self.assertEqual(
            last_candle.indicator_values["CCI (5) [HLC3]"],
            round(expected["CCI (5) [HLC3]"].iloc[-1], 6),
        )
        self.assertEqual(response.data_provenance["source_type"], "OHLCV")
        self.assertEqual(response.data_provenance["provider"], "Upstox Historical Candle Data V3")
        self.assertEqual(response.candles[0].session_id, str(index[0].date()))
        self.assertTrue(all(item["status"] == "available" for item in response.indicator_status))

    def test_pine_backtest_loads_futures_ohlcv_for_index_vwap(self):
        index = pd.date_range(
            "2026-11-20 09:15",
            periods=3,
            freq="5min",
            tz="Asia/Kolkata",
        )
        index_frame = candles([100.0, 101.0, 102.0], volume=[0.0] * 3, index=index)
        futures_frame = candles(
            [2000.0, 2001.0, 2002.0],
            volume=[10.0, 20.0, 30.0],
            index=index,
        )
        futures_data = SimpleNamespace(
            get_futures_candles=AsyncMock(return_value=futures_frame),
            close=AsyncMock(),
        )
        captured = {}

        async def run_worker(function, *args, **kwargs):
            captured["candles"] = args[-1]
            captured["has_volume"] = args[4]
            return (pd.DataFrame(), 100_000.0, [], [], [], [], [], [], [])

        with (
            patch.object(backtest.settings, "UPSTOX_ACCESS_TOKEN", "test-token"),
            patch.object(
                backtest,
                "get_historical_candles",
                new_callable=AsyncMock,
                return_value=index_frame,
            ),
            patch.object(
                backtest,
                "get_intraday_candles",
                new_callable=AsyncMock,
                return_value=index_frame.iloc[0:0],
            ),
            patch.object(
                backtest,
                "UpstoxDerivativesData",
                return_value=futures_data,
            ),
            patch.object(backtest, "run_cpu_task", side_effect=run_worker),
        ):
            response = asyncio.run(
                backtest.run_backtest(
                    backtest.BacktestRequest(
                        symbol="NIFTY 50",
                        timeframe="5m",
                        days=1,
                        parameters={"use_vwap": True},
                    )
                )
            )

        self.assertEqual(captured["candles"]["close"].tolist(), [100.0, 101.0, 102.0])
        self.assertEqual(
            captured["candles"]["futures_close"].tolist(),
            [2000.0, 2001.0, 2002.0],
        )
        self.assertTrue(captured["has_volume"])
        self.assertEqual(
            response.volume_data_source,
            "Upstox nearest monthly index futures OHLCV",
        )
        futures_data.close.assert_awaited_once()

    def test_pine_backtest_does_not_load_futures_when_vwap_is_disabled(self):
        index = pd.date_range(
            "2026-11-20 09:15",
            periods=3,
            freq="5min",
            tz="Asia/Kolkata",
        )
        index_frame = candles([100.0, 101.0, 102.0], volume=[0.0] * 3, index=index)

        async def run_worker(function, *args, **kwargs):
            return (pd.DataFrame(), 100_000.0, [], [], [], [], [], [], [])

        with (
            patch.object(backtest.settings, "UPSTOX_ACCESS_TOKEN", "test-token"),
            patch.object(
                backtest,
                "get_historical_candles",
                new_callable=AsyncMock,
                return_value=index_frame,
            ),
            patch.object(
                backtest,
                "get_intraday_candles",
                new_callable=AsyncMock,
                return_value=index_frame.iloc[0:0],
            ),
            patch.object(backtest, "UpstoxDerivativesData") as futures_provider,
            patch.object(backtest, "run_cpu_task", side_effect=run_worker),
        ):
            response = asyncio.run(
                backtest.run_backtest(
                    backtest.BacktestRequest(
                        symbol="NIFTY 50",
                        timeframe="5m",
                        days=1,
                        parameters={"use_vwap": False},
                    )
                )
            )

        futures_provider.assert_not_called()
        self.assertEqual(
            response.volume_data_source,
            "Not requested by strategy conditions",
        )

    def test_algoverse_short_straddle_does_not_require_futures_volume(self):
        short_straddle = copy.deepcopy(next(
            item
            for item in backtest.ALGOVERSE_TEMPLATES
            if item.get("id") == "short_straddle"
        ))

        self.assertFalse(backtest._strategy_uses_volume_conditions(short_straddle))
        short_straddle["cases"][0]["entry_when"].append({
            "lhs": "Current Candle Close",
            "op": ">",
            "rhs_type": "indicator",
            "rhs_indicator": "VWAP",
        })
        self.assertTrue(backtest._strategy_uses_volume_conditions(short_straddle))

    def test_algoverse_backtest_ignores_volume_condition_only_when_futures_data_is_missing(self):
        index = pd.date_range(
            "2026-01-05 09:15",
            periods=2,
            freq="5min",
            tz="Asia/Kolkata",
        )
        frame = attach_index_futures_candles(
            candles([100.0, 101.0], volume=[0.0, 0.0], index=index),
            None,
        )
        engine = AlgoverseEngine({"instrument": "NIFTY 50", "cases": []})
        condition = {
            "lhs": "Current Candle Close",
            "op": ">",
            "rhs_type": "indicator",
            "rhs_indicator": "VWAP",
        }

        prepared = engine._prepare_indicators(frame)
        self.assertFalse(
            engine._eval_condition_group(
                [condition],
                1,
                prepared,
                index[1].to_pydatetime(),
            )
        )

        frame.attrs["backtest_ignore_missing_volume_conditions"] = True
        prepared = engine._prepare_indicators(frame)
        self.assertTrue(
            engine._eval_condition_group(
                [condition],
                1,
                prepared,
                index[1].to_pydatetime(),
            )
        )

    def test_single_day_market_candles_use_upstox_intraday_endpoint(self):
        index = pd.date_range("2026-11-11 09:15", periods=30, freq="5min", tz="Asia/Kolkata")
        frame = candles(np.linspace(100, 129, len(index)), index=index)
        futures_data = SimpleNamespace(
            get_futures_candles=AsyncMock(return_value=frame),
            close=AsyncMock(),
        )

        with (
            patch.object(market_data.settings, "UPSTOX_ACCESS_TOKEN", "test-token"),
            patch.object(
                market_data,
                "UpstoxDerivativesData",
                return_value=futures_data,
            ),
            patch(
                "backend.app.market_data.upstox_history.get_historical_candles",
                new_callable=AsyncMock,
            ) as historical_candles,
            patch(
                "backend.app.market_data.upstox_history.get_intraday_candles",
                new_callable=AsyncMock,
                return_value=frame,
            ) as intraday_candles,
        ):
            response = asyncio.run(
                market_data.get_candles(
                    "NIFTY 50",
                    timeframe="5m",
                    days=1,
                    indicator_config="[]",
                )
            )

        historical_candles.assert_not_awaited()
        intraday_candles.assert_awaited_once_with("NIFTY 50", "5m")
        self.assertEqual(response.candles[0].session_id, "2026-11-11")
        self.assertEqual(len(response.candles), len(frame))

    def test_single_day_market_candles_fall_back_to_latest_session_when_closed(self):
        index = pd.date_range("2026-11-10 09:15", periods=30, freq="5min", tz="Asia/Kolkata")
        frame = candles(np.linspace(100, 129, len(index)), index=index)
        empty_frame = frame.iloc[0:0]
        futures_data = SimpleNamespace(
            get_futures_candles=AsyncMock(return_value=frame),
            close=AsyncMock(),
        )

        with (
            patch.object(market_data.settings, "UPSTOX_ACCESS_TOKEN", "test-token"),
            patch.object(
                market_data,
                "UpstoxDerivativesData",
                return_value=futures_data,
            ),
            patch(
                "backend.app.market_data.upstox_history.get_intraday_candles",
                new_callable=AsyncMock,
                return_value=empty_frame,
            ),
            patch(
                "backend.app.market_data.upstox_history.get_historical_candles",
                new_callable=AsyncMock,
                return_value=frame,
            ) as historical_candles,
        ):
            response = asyncio.run(
                market_data.get_candles(
                    "NIFTY 50",
                    timeframe="5m",
                    days=1,
                    indicator_config="[]",
                )
            )

        historical_candles.assert_awaited_once_with("NIFTY 50", "5m", 7)
        self.assertEqual(len(response.candles), len(frame))
        self.assertEqual(response.candles[-1].session_id, "2026-11-10")

    def test_moving_average_formulas_and_warmup(self):
        frame = candles([1, 2, 3, 4, 5])
        values = calculate_indicator_series(frame, [
            {"type": "EMA", "period": 2},
            {"type": "SMA", "period": 3},
            {"type": "WMA", "period": 3},
            {"type": "DEMA", "period": 2},
            {"type": "TEMA", "period": 2},
        ], include_defaults=False)
        self.assertTrue(values["EMA 2"].iloc[:1].isna().all())
        self.assertAlmostEqual(values["EMA 2"].iloc[1], 1.5)
        self.assertAlmostEqual(values["EMA 2"].iloc[2], 2.5)
        self.assertTrue(values["SMA 3"].iloc[:2].isna().all())
        self.assertAlmostEqual(values["SMA 3"].iloc[2], 2)
        self.assertAlmostEqual(values["WMA 3"].iloc[2], 14 / 6)
        self.assertAlmostEqual(values["DEMA 2"].iloc[4], 5)
        self.assertAlmostEqual(values["TEMA 2"].iloc[4], 5)

    def test_hma_and_vwma(self):
        frame = candles([1, 2, 3, 4, 5, 6], volume=[1, 2, 3, 4, 5, 6])
        values = calculate_indicator_series(frame, [
            {"type": "HMA", "period": 4},
            {"type": "VWMA", "period": 3},
        ], include_defaults=False)
        self.assertTrue(values["HMA 4"].iloc[:4].isna().all())
        self.assertAlmostEqual(values["VWMA 3"].iloc[2], 14 / 6)
        self.assertTrue(np.isfinite(values["HMA 4"].iloc[-1]))

    def test_wilder_rsi_and_atr(self):
        rising = candles([1, 2, 3, 4])
        falling = candles([4, 3, 2, 1])
        rsi_up = calculate_indicator_series(rising, [{"type": "RSI", "period": 2}], False)["RSI (2)"]
        rsi_down = calculate_indicator_series(falling, [{"type": "RSI", "period": 2}], False)["RSI (2)"]
        self.assertTrue(rsi_up.iloc[:2].isna().all())
        self.assertEqual(rsi_up.iloc[-1], 100)
        self.assertEqual(rsi_down.iloc[-1], 0)

        frame = candles([1, 2, 3], high=[2, 3, 4], low=[0, 1, 2])
        atr = calculate_indicator_series(frame, [{"type": "ATR", "period": 2}], False)["ATR (2)"]
        self.assertTrue(atr.iloc[:1].isna().all())
        self.assertEqual(atr.iloc[1], 2)
        self.assertEqual(atr.iloc[2], 2)

    def test_new_momentum_indicators_hand_calculated_values(self):
        close = [1, 2, 1, 3, 5, 4]
        frame = candles(
            close,
            high=[value + 1 for value in close],
            low=[value - 1 for value in close],
        )
        values = calculate_indicator_series(frame, [
            {"type": "STOCH", "period": 2, "k_smooth": 1, "d_smooth": 1},
            {"type": "CCI", "period": 3, "price_source": "HLC3"},
            {"type": "WILLIAMS_R", "period": 2},
            {"type": "ROC", "period": 2},
            {"type": "MOMENTUM", "period": 2},
            {"type": "TSI", "long": 2, "short": 1, "signal": 1},
            {"type": "AWESOME", "fast": 2, "slow": 3},
            {"type": "TRIX", "period": 1, "signal": 1},
        ], False)

        self.assertAlmostEqual(values["Stochastic (2, 1, 1, SMA/SMA) Raw %K"].iloc[2], 100 / 3)
        self.assertAlmostEqual(values["Stochastic (2, 1, 1, SMA/SMA) %K"].iloc[2], 100 / 3)
        self.assertAlmostEqual(values["Stochastic (2, 1, 1, SMA/SMA) %D"].iloc[2], 100 / 3)
        self.assertAlmostEqual(values["CCI (3) [HLC3]"].iloc[2], -50)
        self.assertAlmostEqual(values["Williams %R (2)"].iloc[2], -200 / 3)
        self.assertAlmostEqual(values["ROC (2)"].iloc[2], 0)
        self.assertAlmostEqual(values["Momentum (2)"].iloc[2], 0)
        self.assertAlmostEqual(values["TSI (2, 1, 1)"].iloc[3], 80)
        self.assertAlmostEqual(values["TSI Signal (2, 1, 1)"].iloc[3], 80)
        self.assertAlmostEqual(values["Awesome Oscillator (2, 3) [HL2]"].iloc[2], 1 / 6)
        self.assertAlmostEqual(values["TRIX (1, 1)"].iloc[1], 100)
        self.assertAlmostEqual(values["TRIX Signal (1, 1)"].iloc[1], 100)

    def test_stoch_rsi_ultimate_fisher_and_macd_components(self):
        rising = candles(
            [1, 2, 3, 4, 5, 6, 7],
            high=[2, 3, 4, 5, 6, 7, 8],
            low=[0, 1, 2, 3, 4, 5, 6],
        )
        values = calculate_indicator_series(rising, [
            {"type": "STOCH_RSI", "rsi_period": 2, "stoch_period": 2, "k_smooth": 1, "d_smooth": 1},
            {"type": "ULTIMATE", "short": 1, "medium": 2, "long": 3},
            {"type": "FISHER", "period": 3},
            {"type": "MACD", "fast": 1, "slow": 2, "signal": 1},
        ], False)
        self.assertEqual(values["Stochastic RSI (2, 2, 1, 1, SMA/SMA) RSI"].iloc[3], 100)
        self.assertTrue(np.isnan(values["Stochastic RSI (2, 2, 1, 1, SMA/SMA) %K"].iloc[3]))
        self.assertAlmostEqual(values["Ultimate Oscillator (1, 2, 3)"].iloc[2], 50)
        self.assertAlmostEqual(values["MACD Histogram (1, 2, 1)"].iloc[-1], 0)
        flat = candles([10, 10, 10, 10, 10])
        fisher = calculate_indicator_series(flat, [{"type": "FISHER", "period": 3}], False)
        self.assertTrue(fisher["Fisher (3) [HL2]"].dropna().eq(0).all())

    def test_new_momentum_validation_and_warmup(self):
        frame = candles([1, 2, 3, 4, 5])
        values = calculate_indicator_series(frame, [
            {"type": "ROC"},
            {"type": "MOMENTUM"},
            {"type": "STOCH_RSI"},
            {"type": "TRIX"},
        ], False)
        self.assertTrue(values["ROC (12)"].isna().all())
        self.assertTrue(values["Momentum (10)"].isna().all())
        self.assertTrue(values["Stochastic RSI (14, 14, 3, 3, SMA/SMA) %K"].isna().all())
        self.assertTrue(values["TRIX (15, 9)"].isna().all())
        with self.assertRaises(ValueError):
            normalize_indicator_settings([{"type": "TSI", "long": 5, "short": 5, "signal": 7}])
        with self.assertRaises(ValueError):
            normalize_indicator_settings([{"type": "STOCH", "k_smoothing": "RMA"}])

    def test_new_momentum_batch_incremental_and_strategy_values_match(self):
        frame = candles(
            [10, 12, 9, 14, 11, 16, 13, 18],
            high=[11, 13, 10, 15, 12, 17, 14, 19],
            low=[9, 11, 8, 13, 10, 15, 12, 17],
            index=pd.date_range("2026-01-01", periods=8, freq="5min"),
        )
        settings = [
            {"type": "STOCH", "period": 2, "k_smooth": 1, "d_smooth": 1},
            {"type": "CCI", "period": 3},
            {"type": "TSI", "long": 3, "short": 2, "signal": 2},
            {"type": "ULTIMATE", "short": 2, "medium": 3, "long": 4},
            {"type": "FISHER", "period": 3},
        ]
        expected = calculate_indicator_series(frame, settings, False)
        calculator = IndicatorCalculator(settings)
        calculator.update(frame.iloc[:4])
        calculator.update(frame.iloc[4:])
        for name, series in expected.items():
            pd.testing.assert_series_equal(calculator.values()[name], series)

        strategy = AlgoverseEngine({"cases": [], "indicator_config": settings})
        prepared = strategy._prepare_indicators(frame)
        for name, series in expected.items():
            column = strategy._indicator_value_columns[name.casefold()]
            np.testing.assert_allclose(
                prepared[column].to_numpy(),
                series.to_numpy(),
                equal_nan=True,
            )
        self.assertTrue(strategy._eval_condition(
            {"lhs": "CCI (3) [HLC3]", "op": ">", "rhs_value": 0},
            len(frame) - 1,
            prepared,
            frame.index[-1].to_pydatetime(),
        ))

    def test_new_indicators_are_prefix_causal_and_flat_safe(self):
        frame = candles(
            [10, 12, 9, 14, 11, 16, 13, 18, 15, 20],
            high=[11, 13, 10, 15, 12, 17, 14, 19, 16, 21],
            low=[9, 11, 8, 13, 10, 15, 12, 17, 14, 19],
        )
        settings = [
            {"type": "STOCH_RSI", "rsi_period": 2, "stoch_period": 2, "k_smooth": 1, "d_smooth": 1},
            {"type": "STOCH", "period": 2, "k_smooth": 1, "d_smooth": 1},
            {"type": "CCI", "period": 3},
            {"type": "WILLIAMS_R", "period": 3},
            {"type": "ROC", "period": 2},
            {"type": "MOMENTUM", "period": 2},
            {"type": "TSI", "long": 3, "short": 2, "signal": 2},
            {"type": "ULTIMATE", "short": 2, "medium": 3, "long": 4},
            {"type": "AWESOME", "fast": 2, "slow": 3},
            {"type": "TRIX", "period": 2, "signal": 2},
            {"type": "FISHER", "period": 3},
        ]
        complete = calculate_indicator_series(frame, settings, False)
        prefix = calculate_indicator_series(frame.iloc[:7], settings, False)
        for name, prefix_values in prefix.items():
            np.testing.assert_allclose(
                complete[name].iloc[:7].to_numpy(),
                prefix_values.to_numpy(),
                equal_nan=True,
            )

        flat = candles([0, 0, 0, 0, 0], high=[0] * 5, low=[0] * 5)
        flat_values = calculate_indicator_series(flat, [
            {"type": "ROC", "period": 1},
            {"type": "CCI", "period": 2},
            {"type": "STOCH", "period": 2, "k_smooth": 1, "d_smooth": 1},
            {"type": "ULTIMATE", "short": 1, "medium": 2, "long": 3},
            {"type": "TSI", "long": 2, "short": 1, "signal": 1},
        ], False)
        self.assertTrue(flat_values["ROC (1)"].isna().all())
        self.assertTrue(flat_values["CCI (2) [HLC3]"].isna().all())
        self.assertTrue(flat_values["Stochastic (2, 1, 1, SMA/SMA) %K"].isna().all())
        self.assertTrue(flat_values["Ultimate Oscillator (1, 2, 3)"].isna().all())
        self.assertTrue(flat_values["TSI (2, 1, 1)"].isna().all())

    def test_vwma_and_vwap_zero_volume_are_null(self):
        frame = candles([10, 11, 12], volume=[0, 0, 0], index=pd.date_range("2026-01-01", periods=3))
        values = calculate_indicator_series(frame, [
            {"type": "VWMA", "period": 2},
            {"type": "VWAP", "price_source": "HLC3"},
        ], False)
        self.assertTrue(values["VWMA 2"].isna().all())
        self.assertTrue(values["VWAP [HLC3]"].isna().all())

    def test_vwap_resets_by_session_and_missing_volume_is_null(self):
        index = pd.to_datetime([
            "2026-01-01 09:15",
            "2026-01-01 09:20",
            "2026-01-01 09:25",
            "2026-01-02 09:15",
        ])
        frame = candles([10, 20, 30, 40], volume=[1, np.nan, 0, 2], index=index)
        values = calculate_indicator_series(
            frame, [{"type": "VWAP", "price_source": "CLOSE"}], False
        )["VWAP"]
        self.assertEqual(values.iloc[0], 10)
        self.assertTrue(np.isnan(values.iloc[1]))
        self.assertEqual(values.iloc[2], 10)
        self.assertEqual(values.iloc[3], 40)

    def test_adx_uses_wilder_initialization(self):
        frame = candles(
            [1, 2, 3, 4, 5, 6],
            high=[2, 3, 4, 5, 6, 7],
            low=[0, 1, 2, 3, 4, 5],
        )
        values = calculate_indicator_series(frame, [{"type": "ADX", "period": 2}], False)
        self.assertEqual(values["ADX ADX (2)"].first_valid_index(), 3)
        self.assertAlmostEqual(values["ADX Plus DI (2)"].iloc[3], 50)
        self.assertAlmostEqual(values["ADX Minus DI (2)"].iloc[3], 0)
        self.assertAlmostEqual(values["ADX ADX (2)"].iloc[3], 100)

    def test_ichimoku_senkou_spans_are_forward_displaced(self):
        close = list(range(1, 60))
        frame = candles(close)
        values = calculate_indicator_series(frame, [
            {"type": "ICHIMOKU", "tenkan": 2, "kijun": 3, "senkou": 4, "displacement": 2},
        ], False)
        self.assertTrue(values["Ichimoku (2, 3, 4) Senkou B"].iloc[:5].isna().all())
        self.assertAlmostEqual(values["Ichimoku (2, 3, 4) Senkou B"].iloc[5], 2.5)
        self.assertAlmostEqual(values["Ichimoku (2, 3, 4) Senkou B"].iloc[12], 9.5)

    def test_parabolic_sar_aroon_chandelier_and_kama_outputs(self):
        frame = candles(
            list(range(1, 61)),
            high=list(range(2, 62)),
            low=list(range(60)),
        )
        values = calculate_indicator_series(frame, [
            {"type": "PSAR", "step": 0.02, "max_step": 0.2},
            {"type": "AROON", "period": 2},
            {"type": "CHANDELIER", "period": 2, "multiplier": 1},
            {"type": "KAMA", "period": 2, "fast": 2, "slow": 30},
        ], False)
        self.assertTrue(values["Parabolic SAR (0.02, 0.2) Direction"].dropna().eq(1).all())
        self.assertEqual(values["AROON Up (2)"].iloc[2], 100)
        self.assertEqual(values["AROON Down (2)"].iloc[2], 0)
        self.assertEqual(values["AROON Oscillator (2)"].iloc[2], 100)
        self.assertAlmostEqual(values["Chandelier (2, 1) Long"].iloc[1], 1)
        self.assertAlmostEqual(values["KAMA (2)"].iloc[2], 2 + 4 / 9)

    def test_supertrend_and_psar_reverse_on_adverse_move(self):
        frame = candles(
            [10, 11, 11, 8],
            high=[11, 12, 12, 9],
            low=[9, 10, 10, 7],
        )
        values = calculate_indicator_series(frame, [
            {"type": "SUPERTREND", "period": 1, "multiplier": 1},
            {"type": "PSAR", "step": 0.02, "max_step": 0.2},
        ], False)
        self.assertEqual(values["Supertrend (1, 1) Direction"].iloc[-1], -1)
        self.assertEqual(values["Parabolic SAR (0.02, 0.2) Direction"].iloc[-1], -1)
        self.assertEqual(values["Parabolic SAR (0.02, 0.2)"].iloc[-1], 12)

    def test_macd_and_bollinger_component_values(self):
        frame = candles([1, 3, 5])
        values = calculate_indicator_series(frame, [
            {"type": "MACD", "fast": 1, "slow": 2, "signal": 1},
            {"type": "BOLLINGER", "period": 2, "multiplier": 2},
        ], False)
        self.assertAlmostEqual(values["Bollinger Middle (2, 2)"].iloc[1], 2)
        self.assertAlmostEqual(values["Bollinger Upper (2, 2)"].iloc[1], 4)
        self.assertAlmostEqual(values["Bollinger Lower (2, 2)"].iloc[1], 0)
        self.assertAlmostEqual(values["MACD Line (1, 2, 1)"].iloc[-1], 1)
        self.assertAlmostEqual(values["MACD Histogram (1, 2, 1)"].iloc[-1], 0)

    def test_price_source_and_missing_values(self):
        frame = candles(
            [1, 2, np.nan, 4, 5],
            open_=[10, 20, 30, 40, 50],
        )
        values = calculate_indicator_series(frame, [
            {"type": "SMA", "period": 2, "price_source": "OPEN"},
            {"type": "EMA", "period": 2},
        ], False)
        self.assertEqual(values["SMA 2 [OPEN]"].iloc[1], 15)
        self.assertTrue(values["EMA 2"].iloc[:1].isna().all())
        self.assertTrue(values["EMA 2"].iloc[2:4].isna().all())
        self.assertEqual(values["EMA 2"].iloc[4], 4.5)

    def test_registry_validation_and_stateful_recalculation_match_batch(self):
        registry = indicator_registry()
        momentum_types = {
            "RSI", "MACD", "STOCH_RSI", "STOCH", "CCI", "WILLIAMS_R", "ROC",
            "MOMENTUM", "TSI", "ULTIMATE", "AWESOME", "TRIX", "FISHER",
        }
        self.assertTrue(momentum_types <= set(registry))
        self.assertTrue({"EMA", "ICHIMOKU", "PSAR", "ADX", "KAMA"} <= set(registry))
        self.assertEqual(registry["MACD"]["outputs"], ["line", "signal", "histogram"])
        self.assertIn("price_sources", registry["MACD"])
        self.assertEqual(registry["STOCH_RSI"]["defaults"]["rsi_period"], 14)
        self.assertIn("validation_rules", registry["TSI"])
        self.assertEqual(registry["AWESOME"]["defaults"]["price_source"], "HL2")
        for kind in momentum_types:
            self.assertTrue(registry[kind]["outputs"])
            self.assertIn("parameters", registry[kind])
            self.assertIn("defaults", registry[kind])
        with self.assertRaises(ValueError):
            normalize_indicator_settings([{"type": "MACD", "fast": 26, "slow": 12, "signal": 9}])
        with self.assertRaises(ValueError):
            normalize_indicator_settings([{"type": "EMA", "period": 2.5}])
        frame = candles([1, 2, 3, 4, 5], index=pd.date_range("2026-01-01", periods=5))
        settings = [{"type": "EMA", "period": 3}, {"type": "PSAR"}]
        calculator = IndicatorCalculator(settings)
        calculator.update(frame.iloc[:3])
        revised = frame.iloc[3:].copy()
        revised.iloc[0, revised.columns.get_loc("close")] = 20
        revised.iloc[0, revised.columns.get_loc("high")] = 21
        calculator.update(revised)
        batch_frame = pd.concat([frame.iloc[:3], revised])
        actual = calculator.values()
        expected = calculate_indicator_series(batch_frame, settings, False)
        for name in expected:
            pd.testing.assert_series_equal(actual[name], expected[name])


class VolumeAnalysisTests(unittest.TestCase):
    def test_vwap_reset_bands_and_anchored_vwap(self):
        index = pd.to_datetime([
            "2026-01-01 09:15",
            "2026-01-01 09:20",
            "2026-01-01 09:25",
            "2026-01-02 09:15",
        ])
        frame = candles([10, 20, 30, 40], volume=[2, 1, 3, 2], index=index)
        values = calculate_indicator_series(frame, [
            {"type": "VWAP", "price_source": "CLOSE", "band_multiplier": 1, "reset": "SESSION"},
            {"type": "ANCHORED_VWAP", "price_source": "CLOSE", "anchor_timestamp": "2026-01-01T09:20"},
        ], False)
        np.testing.assert_allclose(values["VWAP"].to_numpy(), [10, 40 / 3, 130 / 6, 40])
        self.assertAlmostEqual(values["VWAP Upper Band (1)"].iloc[2], (65 + np.sqrt(725)) / 3)
        self.assertAlmostEqual(values["VWAP Lower Band (1)"].iloc[2], (65 - np.sqrt(725)) / 3)
        self.assertTrue(np.isnan(values["Anchored VWAP (2026-01-01T09:20)"].iloc[0]))
        self.assertEqual(values["Anchored VWAP (2026-01-01T09:20)"].iloc[1], 20)
        self.assertAlmostEqual(values["Anchored VWAP (2026-01-01T09:20)"].iloc[2], 27.5)

    def test_obv_mfi_cmf_and_volume_averages(self):
        frame = candles(
            [11, 12, 12, 9],
            high=[12, 12, 13, 10],
            low=[8, 10, 9, 8],
            volume=[100, 5, 7, 3],
        )
        values = calculate_indicator_series(frame, [
            {"type": "OBV"},
            {"type": "MFI", "period": 2},
            {"type": "CMF", "period": 2},
            {"type": "VOLUME_ROC", "period": 1},
            {"type": "VOLUME_SMA", "period": 2},
            {"type": "VOLUME_EMA", "period": 2},
        ], False)
        np.testing.assert_allclose(values["OBV"], [0, 5, 5, 2])
        self.assertTrue(np.isnan(values["MFI (2)"].iloc[1]))
        self.assertEqual(values["MFI (2)"].iloc[2], 100)
        self.assertAlmostEqual(values["CMF (2)"].iloc[1], 55 / 105)
        self.assertAlmostEqual(values["Volume ROC (1)"].iloc[1], -95)
        self.assertAlmostEqual(values["Volume SMA (2)"].iloc[1], 52.5)
        self.assertAlmostEqual(values["Volume EMA (2)"].iloc[1], 52.5)

    def test_adl_and_rvol_use_supplied_volume_and_prior_matching_sessions(self):
        index = pd.to_datetime([
            "2026-01-01 09:15",
            "2026-01-02 09:15",
            "2026-01-05 09:15",
        ])
        frame = candles(
            [10, 10, 10],
            high=[12, 12, 12],
            low=[8, 8, 8],
            volume=[10, 20, 30],
            index=index,
        )
        values = calculate_indicator_series(frame, [
            {"type": "ADL"},
            {"type": "RVOL", "period": 2},
        ], False)
        np.testing.assert_allclose(values["Accumulation/Distribution"], [0, 0, 0])
        self.assertTrue(values["Relative Volume (2)"].iloc[:2].isna().all())
        self.assertEqual(values["Relative Volume (2)"].iloc[2], 2)

    def test_volume_profile_allocation_value_area_and_causality(self):
        index = pd.date_range("2026-01-01 09:15", periods=3, freq="5min")
        frame = candles(
            [100, 101, 102],
            high=[102, 101, 102],
            low=[100, 101, 102],
            volume=[60, 40, 0],
            index=index,
        )
        settings = [{
            "type": "VOLUME_PROFILE",
            "bin_size": 1,
            "value_area_pct": 70,
            "profile_mode": "SESSION",
        }]
        snapshots = {}
        values = calculate_indicator_series(frame, settings, False, profile_snapshots=snapshots)
        self.assertEqual(values["Volume Profile POC (SESSION, 1, 70%)"].iloc[0], 100.5)
        self.assertEqual(values["Volume Profile POC (SESSION, 1, 70%)"].iloc[1], 101.5)
        self.assertEqual(values["Volume Profile VAL (SESSION, 1, 70%)"].iloc[1], 101)
        self.assertEqual(values["Volume Profile VAH (SESSION, 1, 70%)"].iloc[1], 102)
        self.assertEqual(values["Volume Profile POC (SESSION, 1, 70%)"].iloc[2], 101.5)
        self.assertEqual(snapshots["volume_profile"]["poc"], 101.5)
        self.assertEqual(snapshots["volume_profile"]["data_quality"], "OHLCV_APPROXIMATION")
        self.assertEqual(sum(bin_item["volume"] for bin_item in snapshots["volume_profile"]["bins"]), 100)
        prefix = calculate_indicator_series(frame.iloc[:2], settings, False)
        for name, prefix_values in prefix.items():
            np.testing.assert_allclose(values[name].iloc[:2], prefix_values, equal_nan=True)

    def test_order_flow_is_explicitly_unsupported_from_ohlcv(self):
        frame = candles([10, 11, 12])
        settings = [{"type": "CVD"}, {"type": "BID_ASK_IMBALANCE"}]
        values = calculate_indicator_series(frame, settings, False)
        self.assertTrue(values["Cumulative Volume Delta"].isna().all())
        self.assertTrue(values["Bid-Ask Bid Volume"].isna().all())
        statuses = indicator_data_status(settings)
        self.assertEqual([item["status"] for item in statuses], ["unsupported", "unsupported"])
        self.assertTrue(all(item["source"] == "OHLCV" for item in statuses))

    def test_volume_parameter_validation_and_provenance_registry(self):
        with self.assertRaises(ValueError):
            normalize_indicator_settings([{"type": "MFI", "period": 14, "oversold": 80, "overbought": 20}])
        with self.assertRaises(ValueError):
            normalize_indicator_settings([{"type": "VOLUME_PROFILE", "profile_mode": "FIXED_RANGE"}])
        registry = indicator_registry()
        self.assertEqual(registry["VOLUME_PROFILE"]["data_quality"], "OHLCV_APPROXIMATION")
        self.assertEqual(registry["CVD"]["status"], "unsupported")
        self.assertEqual(registry["BID_ASK_IMBALANCE"]["status"], "live_only")
        self.assertEqual(registry["BID_ASK_IMBALANCE"]["data_quality"], "LIVE_ORDER_BOOK_ONLY")

    def test_upstox_depth_parser_aggregates_actual_bid_and_ask_quantities(self):
        payload = {
            "status": "success",
            "data": {
                "NSE_EQ|test": {
                    "timestamp": "2026-11-10T10:00:00+05:30",
                    "depth": {
                        "buy": [
                            {"price": 100, "quantity": 20},
                            {"price": 99.95, "quantity": 10},
                        ],
                        "sell": [
                            {"price": 100.05, "quantity": 5},
                            {"price": 100.1, "quantity": 5},
                        ],
                    },
                },
            },
        }
        snapshot = market_data._quote_depth_snapshot(payload, "TEST")
        self.assertEqual(snapshot["bid_volume"], 30)
        self.assertEqual(snapshot["ask_volume"], 10)
        self.assertEqual(snapshot["imbalance"], 0.5)
        self.assertEqual(snapshot["bid_ask_ratio"], 3)
        self.assertEqual(snapshot["data_provenance"]["source_type"], "ORDER_BOOK")
        self.assertFalse(snapshot["data_provenance"]["is_approximation"])

    def test_upstox_depth_parser_rejects_missing_depth_instead_of_fabricating(self):
        payload = {"status": "success", "data": {"NSE_EQ|test": {"last_price": 100}}}
        with self.assertRaises(Exception) as context:
            market_data._quote_depth_snapshot(payload, "TEST")
        self.assertEqual(context.exception.status_code, 503)


class StrategyConditionTests(unittest.TestCase):
    def test_indicator_preparation_batches_columns_without_fragmentation_warnings(self):
        index = pd.date_range(
            "2026-01-05 09:15",
            periods=80,
            freq="5min",
            tz="Asia/Kolkata",
        )
        frame = candles(np.linspace(100, 120, len(index)), index=index)
        engine = AlgoverseEngine({"cases": []})

        with warnings.catch_warnings(record=True) as captured:
            warnings.simplefilter("always", pd.errors.PerformanceWarning)
            engine._prepare_indicators(frame)

        self.assertFalse(any(
            issubclass(item.category, pd.errors.PerformanceWarning)
            for item in captured
        ))

    def test_plain_vwap_alias_resolves_to_session_vwap_not_close_or_vwma(self):
        index = pd.date_range(
            "2026-01-05 09:15",
            periods=40,
            freq="5min",
            tz="Asia/Kolkata",
        )
        close = pd.Series(np.linspace(100, 120, len(index)), index=index)
        frame = candles(close, volume=np.arange(1, len(index) + 1), index=index)
        engine = AlgoverseEngine({"cases": []})
        prepared = engine._prepare_indicators(frame)

        vwap_value = engine._resolve_indicator_val("VWAP", 30, prepared)
        vwap_column = engine._indicator_alias_columns["vwap"]
        vwma_value = engine._resolve_indicator_val("VWMA 20", 30, prepared)
        self.assertAlmostEqual(vwap_value, float(prepared[vwap_column].iloc[30]))
        self.assertNotAlmostEqual(vwap_value, float(prepared["close"].iloc[30]))
        self.assertNotEqual(vwap_column, engine._indicator_alias_columns["vwma 20"])
        self.assertNotAlmostEqual(vwap_value, vwma_value)

    def test_adx_condition_alias_resolves_to_adx_output_by_default(self):
        index = pd.date_range(
            "2026-01-05 09:15",
            periods=80,
            freq="5min",
            tz="Asia/Kolkata",
        )
        close = 100 + np.arange(len(index), dtype=float) * 0.1
        frame = candles(close, index=index)
        engine = AlgoverseEngine({"cases": []})
        prepared = engine._prepare_indicators(frame)

        adx_value = engine._resolve_indicator_val("ADX (14)", 50, prepared)
        self.assertTrue(np.isfinite(adx_value))
        self.assertEqual(
            engine._indicator_alias_columns["adx (14)"],
            "adx_adx_14",
        )

    def test_neutral_profile_diagnostics_do_not_report_ema_stages(self):
        index = pd.date_range(
            "2026-01-05 09:15",
            periods=100,
            freq="5min",
            tz="Asia/Kolkata",
        )
        close = 100 + np.arange(len(index), dtype=float) * 0.1
        frame = candles(close, index=index)
        engine = AlgoverseEngine({
            "instrument": "RELIANCE",
            "strategy_type": "swing",
            "cases": [{
                "case_id": 1,
                "name": "Neutral ADX condition",
                "entry_when": [
                    {
                        "lhs": "ADX (14)",
                        "op": "<",
                        "rhs_type": "value",
                        "rhs_value": 101,
                    },
                    {
                        "lhs": "RSI (14)",
                        "op": "BETWEEN",
                        "rhs_type": "value",
                        "rhs_value": 0,
                        "rhs_upper_value": 101,
                    },
                ],
                "legs": [{"segment": "Equity", "action": "Buy", "lots": 1}],
            }],
        })

        result = asyncio.run(engine.run(frame))
        diagnostics = result["condition_diagnostics"]["cases"][0]

        self.assertGreater(diagnostics["final_combined_matches"], 0)
        self.assertEqual(
            [test["applicable"] for test in diagnostics["isolation_tests"][:3]],
            [False, False, False],
        )
        self.assertNotIn(
            "No calculated indicator series is mapped to ADX (14).",
            diagnostics["conditions"][0]["invalid_reasons"],
        )

    def test_vwap_with_zero_volume_is_invalid_not_substituted_with_close(self):
        index = pd.date_range(
            "2026-01-05 09:15",
            periods=30,
            freq="5min",
            tz="Asia/Kolkata",
        )
        frame = candles(np.linspace(100, 120, len(index)), volume=np.zeros(len(index)), index=index)
        engine = AlgoverseEngine({"cases": []})
        prepared = engine._prepare_indicators(frame)

        self.assertTrue(np.isnan(engine._resolve_indicator_val("VWAP", 20, prepared)))

    def test_index_vwap_is_unavailable_without_futures_instead_of_using_index_volume(self):
        index = pd.date_range(
            "2026-01-05 09:15",
            periods=3,
            freq="5min",
            tz="Asia/Kolkata",
        )
        frame = candles(
            [100.0, 101.0, 102.0],
            volume=[1000.0, 1000.0, 1000.0],
            index=index,
        )
        frame = attach_index_futures_candles(frame, None)
        values = calculate_indicator_series(
            frame,
            [{"type": "VWAP"}],
            include_defaults=False,
        )

        vwap_values = next(
            series
            for name, series in values.items()
            if name.startswith("VWAP")
        )
        self.assertTrue(vwap_values.isna().all())
        self.assertTrue(frame["indicator_volume"].isna().all())

    def test_partial_futures_data_marks_whole_incomplete_session_unavailable(self):
        index = pd.date_range(
            "2026-01-05 09:15",
            periods=3,
            freq="5min",
            tz="Asia/Kolkata",
        )
        spot = candles([100.0, 101.0, 102.0], volume=[0.0] * 3, index=index)
        futures = candles(
            [2000.0, 2001.0, 2002.0],
            volume=[10.0, np.nan, 30.0],
            index=index,
        )

        attached = attach_index_futures_candles(spot, futures)
        values = calculate_indicator_series(
            attached,
            [{"type": "VWAP"}],
            include_defaults=False,
        )

        self.assertEqual(attached.attrs["indicator_volume_missing_bars"], 3)
        self.assertFalse(attached["indicator_volume_available"].any())
        vwap_values = next(
            series
            for name, series in values.items()
            if name.startswith("VWAP")
        )
        self.assertTrue(vwap_values.isna().all())

    def test_index_futures_ohlcv_drives_vwap_and_uses_futures_close_for_comparison(self):
        index = pd.date_range(
            "2026-01-05 09:15",
            periods=40,
            freq="5min",
            tz="Asia/Kolkata",
        )
        spot_close = np.linspace(100, 120, len(index))
        frame = candles(spot_close, volume=np.zeros(len(index)), index=index)
        futures_close = np.linspace(2000, 2020, len(index))
        futures = candles(
            futures_close,
            high=futures_close + 1,
            low=futures_close - 1,
            volume=np.arange(1, len(index) + 1, dtype=float),
            index=index,
        )
        frame = attach_index_futures_candles(frame, futures)
        engine = AlgoverseEngine({
            "instrument": "NIFTY 50",
            "strategy_type": "swing",
            "indicator_config": [{"type": "VWAP"}],
            "cases": [{
                "case_id": 1,
                "name": "Close above VWAP",
                "entry_when": [{
                    "lhs": "Current Candle Close",
                    "op": ">",
                    "rhs_type": "indicator",
                    "rhs_indicator": "VWAP",
                }],
                "legs": [{"segment": "Equity", "action": "Buy", "lots": 1}],
            }],
        })

        result = asyncio.run(engine.run(frame))
        diagnostics = result["condition_diagnostics"]
        prepared = engine._prepare_indicators(frame)
        vwap = engine._resolve_indicator_val("VWAP", len(index) - 1, prepared)

        self.assertEqual(diagnostics["volume"]["positive_candles"], 0)
        self.assertEqual(diagnostics["indicator_volume"]["positive_candles"], len(index))
        self.assertIn(
            "Upstox nearest monthly index futures",
            diagnostics["indicator_volume"]["source"],
        )
        self.assertGreater(diagnostics["first_valid_vwap_timestamp"], "")
        self.assertGreater(futures_close[-1], vwap)
        self.assertLess(spot_close[-1], vwap)
        self.assertGreater(
            diagnostics["cases"][0]["final_combined_matches"],
            0,
        )

    def test_all_volume_indicators_use_index_futures_volume_and_stock_volume_stays_native(self):
        sessions = [
            pd.date_range(
                f"2026-01-{day:02d} 09:15",
                periods=4,
                freq="5min",
                tz="Asia/Kolkata",
            )
            for day in (5, 6, 7)
        ]
        index = sessions[0].append(sessions[1:])
        spot_close = np.linspace(100, 114, len(index))
        future_close = np.linspace(2000, 2042, len(index))
        spot = candles(
            spot_close,
            volume=np.zeros(len(index)),
            index=index,
        )
        futures = candles(
            future_close,
            high=future_close + 1,
            low=future_close - 1,
            volume=np.arange(100, 100 + len(index), dtype=float),
            index=index,
        )
        index_bars = attach_index_futures_candles(spot, futures)
        configurations = normalize_indicator_settings([
            {"type": "VWMA", "period": 3},
            {"type": "VWAP", "price_source": "HLC3"},
            {
                "type": "ANCHORED_VWAP",
                "price_source": "HLC3",
                "anchor_timestamp": index[0].isoformat(),
            },
            {"type": "OBV"},
            {"type": "MFI", "period": 3},
            {"type": "CMF", "period": 3},
            {"type": "ADL"},
            {"type": "VOLUME_ROC", "period": 1},
            {"type": "VOLUME_SMA", "period": 3},
            {"type": "VOLUME_EMA", "period": 3},
            {"type": "RVOL", "period": 2},
            {"type": "VOLUME_PROFILE", "profile_mode": "SESSION"},
        ])

        index_values = calculate_indicator_series(
            index_bars,
            configurations,
            include_defaults=False,
        )
        stock_bars = candles(
            spot_close,
            volume=np.ones(len(index)),
            index=index,
        )
        stock_values = calculate_indicator_series(
            stock_bars,
            [{"type": "VOLUME_SMA", "period": 3}],
            include_defaults=False,
        )

        for configuration in configurations:
            label = indicator_output_labels(configuration)[0]
            assert label in index_values
            assert np.isfinite(index_values[label].iloc[-1]), configuration["type"]
        volume_sma_label = indicator_output_labels(
            normalize_indicator_settings([{"type": "VOLUME_SMA", "period": 3}])[0]
        )[0]
        assert index_values[volume_sma_label].iloc[-1] == 110.0
        assert stock_values[volume_sma_label].iloc[-1] == 1.0

    def test_flagship_isolation_stages_for_index_futures_and_reliance_volume(self):
        index = pd.date_range(
            "2026-01-05 09:15",
            periods=300,
            freq="min",
            tz="Asia/Kolkata",
        )
        positions = np.arange(len(index))
        close = 100 + 0.05 * positions + 2 * np.sin(positions / 8)
        flagship = next(
            item for item in backtest.ALGOVERSE_TEMPLATES
            if "flagship" in item["id"]
        )

        for symbol, underlying_volume, use_futures in (
            ("NIFTY 50", np.zeros(len(index)), True),
            ("RELIANCE", np.full(len(index), 1000.0), False),
        ):
            with self.subTest(symbol=symbol):
                frame = candles(
                    close,
                    volume=underlying_volume,
                    index=index,
                )
                if use_futures:
                    futures_close = close + 1000
                    futures = candles(
                        futures_close,
                        high=futures_close + 1,
                        low=futures_close - 1,
                        volume=np.full(len(index), 1000.0),
                        index=index,
                    )
                    frame = attach_index_futures_candles(frame, futures)
                config = copy.deepcopy(flagship)
                config["instrument"] = symbol
                config["strategy_type"] = "swing"
                config["cases"] = config["cases"][:1]
                config["cases"][0]["legs"] = [{
                    "segment": "Equity",
                    "action": "Buy",
                    "lots": 1,
                }]

                result = asyncio.run(AlgoverseEngine(config).run(frame))
                diagnostics = result["condition_diagnostics"]["cases"][0]

                self.assertEqual(
                    [item["matches"] for item in diagnostics["isolation_tests"]],
                    [6, 6, 6, 6],
                )
                self.assertEqual(diagnostics["final_combined_matches"], 6)

    def test_algoverse_backtest_records_time_rule_entry_signal_and_trade(self):
        index = pd.date_range(
            "2026-01-05 09:15",
            periods=3,
            freq="5min",
            tz="Asia/Kolkata",
        )
        frame = candles([100.0, 101.0, 102.0], index=index)
        engine = AlgoverseEngine({
            "instrument": "RELIANCE",
            "strategy_type": "intraday",
            "transaction_costs": {"exchange": "NSE"},
            "trading_window": {"start_time": "09:15", "end_time": "15:14"},
            "risk_management": {"max_transactions_per_day": 1},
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
                    "value": "09:25",
                }],
                "legs": [{
                    "segment": "Equity",
                    "action": "Buy",
                    "lots": 1,
                }],
            }],
        })

        result = asyncio.run(engine.run(frame))

        self.assertEqual(result["entry_signal_count"], 1)
        self.assertEqual(result["total_trades"], 1)

    def test_algoverse_live_mode_can_enter_on_latest_completed_candle(self):
        index = pd.date_range(
            "2026-01-05 09:15",
            periods=2,
            freq="5min",
            tz="Asia/Kolkata",
        )
        frame = candles([100.0, 101.0], index=index)
        engine = AlgoverseEngine({
            "instrument": "RELIANCE",
            "strategy_type": "intraday",
            "_live_mode": True,
            "_live_start_time": "2026-01-05T09:20:00+05:30",
            "trading_window": {"start_time": "09:15", "end_time": "15:14"},
            "cases": [{
                "case_id": 1,
                "entry_when": [{
                    "lhs": "Current Candle Close",
                    "op": ">=",
                    "rhs_value": 0,
                }],
                "exit_when": [],
                "legs": [{
                    "segment": "Equity",
                    "action": "Buy",
                    "lots": 1,
                }],
            }],
        })

        result = asyncio.run(engine.run(frame))

        self.assertEqual(result["entry_signal_count"], 1)
        self.assertIsNotNone(result["open_position"])

    def test_extended_operators_and_candle_offsets(self):
        engine = AlgoverseEngine({"cases": []})
        frame = pd.DataFrame({
            "close": [10.0, 20.0, 30.0],
            "open": [10.0, 20.0, 30.0],
            "high": [11.0, 21.0, 31.0],
            "low": [9.0, 19.0, 29.0],
            "volume": [1.0, 1.0, 1.0],
            "rsi_7": [20.0, 40.0, 60.0],
        })
        t = pd.Timestamp("2026-01-01").to_pydatetime()
        self.assertTrue(engine._eval_condition({"lhs": "RSI (7)", "op": "RISING"}, 2, frame, t))
        trend_frame = pd.DataFrame({"roc_1": [0.0, 1.0, 0.0, 2.0]})
        self.assertFalse(engine._eval_condition(
            {"lhs": "ROC (1)", "op": "RISING", "lookback": 2}, 3, trend_frame, t
        ))
        trend_frame["roc_1"] = [0.0, 1.0, 2.0, 3.0]
        self.assertTrue(engine._eval_condition(
            {"lhs": "ROC (1)", "op": "INCREASING", "lookback": 3}, 3, trend_frame, t
        ))
        self.assertTrue(engine._eval_condition({"lhs": "RSI (7)", "op": "BETWEEN", "rhs_value": 50, "rhs_upper_value": 70}, 2, frame, t))
        self.assertTrue(engine._eval_condition({"lhs": "RSI (7)", "op": "OUTSIDE", "rhs_value": 0, "rhs_upper_value": 50}, 2, frame, t))
        self.assertTrue(engine._eval_condition({"lhs": "RSI (7)", "op": "!=", "rhs_value": 50}, 2, frame, t))
        self.assertEqual(engine._resolve_indicator_val("Current Candle Close", 2, frame), 30)
        self.assertEqual(engine._resolve_indicator_val("Current Candle Close", 1, frame), 20)
        self.assertTrue(engine._eval_condition({"lhs": "Current Candle Close", "op": ">", "rhs_value": 10, "lhs_offset": 1}, 2, frame, t))
        self.assertFalse(engine._eval_condition(
            {"lhs": "Current Candle Close", "op": "DOES_NOT_EXIST", "rhs_value": 10},
            2,
            frame,
            t,
        ))


class UpstoxFuturesVolumeTests(unittest.TestCase):
    def test_future_volume_is_resampled_and_aligned_to_underlying_candle_end(self):
        provider = UpstoxDerivativesData(
            access_token="test-token",
            symbol="NIFTY 50",
            from_date="2026-01-05",
            to_date="2026-01-05",
            timeframe="5m",
        )
        timestamps = pd.date_range(
            "2026-01-05 03:45:00",
            periods=5,
            freq="min",
            tz="UTC",
        )
        futures_candles = [
            [timestamp.isoformat(), 100 + i, 102 + i, 99 + i, 101 + i, volume, 0]
            for i, (timestamp, volume) in enumerate(
                zip(timestamps, [10, 20, 30, 40, 50])
            )
        ]
        underlying_index = pd.DatetimeIndex([
            pd.Timestamp("2026-01-05 09:20", tz="Asia/Kolkata"),
        ])

        async def list_contracts(kind, expiry):
            if kind == "option":
                return [{
                    "expiry": expiry.isoformat(),
                    "instrument_key": f"NSE_FO|NIFTY-{expiry}-CE",
                    "underlying_key": "NSE_INDEX|Nifty 50",
                    "instrument_type": "CE",
                    "strike_price": 23000,
                    "lot_size": 75,
                    "weekly": False,
                }]
            return [{
                "instrument_type": "FUT",
                "instrument_key": "NSE_FO|NIFTY26JANFUT",
                "expiry": expiry.isoformat(),
            }]

        with (
            patch.object(
                provider,
                "_expiries",
                new_callable=AsyncMock,
                return_value=[date(2026, 1, 8)],
            ),
            patch.object(
                provider,
                "_contract_list",
                new_callable=AsyncMock,
                side_effect=list_contracts,
            ),
            patch.object(
                provider,
                "_get_candles",
                new_callable=AsyncMock,
                return_value=futures_candles,
            ),
        ):
            aligned = asyncio.run(provider.get_futures_candles(underlying_index))

        self.assertEqual(aligned.index[0], underlying_index[0])
        self.assertEqual(
            aligned.iloc[0].to_dict(),
            {"open": 100, "high": 106, "low": 99, "close": 105, "volume": 150},
        )

    def test_partial_future_volume_keeps_available_periods_for_backtests(self):
        provider = UpstoxDerivativesData(
            access_token="test-token",
            symbol="NIFTY 50",
            from_date="2026-01-05",
            to_date="2026-02-05",
            timeframe="5m",
        )
        january_expiry = date(2026, 1, 29)
        february_expiry = date(2026, 2, 26)
        futures_index = pd.date_range(
            "2026-02-05 09:15",
            periods=5,
            freq="min",
            tz="Asia/Kolkata",
        )
        available_candles = pd.DataFrame(
            {
                "open": [2000.0] * 5,
                "high": [2001.0] * 5,
                "low": [1999.0] * 5,
                "close": [2000.0] * 5,
                "volume": [10.0] * 5,
            },
            index=futures_index,
        )
        underlying_index = pd.DatetimeIndex([
            pd.Timestamp("2026-01-05 09:20", tz="Asia/Kolkata"),
            pd.Timestamp("2026-02-05 09:20", tz="Asia/Kolkata"),
        ])

        async def list_contracts(kind, expiry):
            if kind == "option":
                return [{
                    "expiry": expiry.isoformat(),
                    "instrument_key": f"NSE_FO|NIFTY-{expiry}-CE",
                    "underlying_key": "NSE_INDEX|Nifty 50",
                    "instrument_type": "CE",
                    "strike_price": 23000,
                    "lot_size": 75,
                    "weekly": False,
                }]
            return [{
                "instrument_type": "FUT",
                "instrument_key": f"NSE_FO|NIFTY-{expiry}-FUT",
                "expiry": expiry.isoformat(),
            }]

        async def load_candles(instrument_key, *_args, **_kwargs):
            if january_expiry.isoformat() in instrument_key:
                raise HistoricalMarketDataError(
                    f"Upstox returned no historical candles for contract {instrument_key}."
                )
            return available_candles

        with (
            patch.object(
                provider,
                "_expiries",
                new_callable=AsyncMock,
                return_value=[january_expiry, february_expiry],
            ),
            patch.object(
                provider,
                "_contract_list",
                new_callable=AsyncMock,
                side_effect=list_contracts,
            ),
            patch.object(
                provider,
                "_load_raw_candles",
                new_callable=AsyncMock,
                side_effect=load_candles,
            ),
        ):
            aligned = asyncio.run(
                provider.get_futures_candles(
                    underlying_index,
                    allow_partial=True,
                )
            )

        self.assertTrue(pd.isna(aligned.iloc[0]["volume"]))
        self.assertEqual(aligned.iloc[1]["volume"], 50.0)

    def test_future_volume_skips_weekly_option_expiries(self):
        provider = UpstoxDerivativesData(
            access_token="test-token",
            symbol="NIFTY 50",
            from_date="2026-01-05",
            to_date="2026-01-05",
            timeframe="5m",
        )
        weekly_expiry = date(2026, 1, 8)
        monthly_expiry = date(2026, 1, 29)
        timestamps = pd.date_range(
            "2026-01-05 03:45:00",
            periods=5,
            freq="min",
            tz="UTC",
        )
        futures_candles = [
            [timestamp.isoformat(), 100, 101, 99, 100, volume, 0]
            for timestamp, volume in zip(timestamps, [10, 20, 30, 40, 50])
        ]
        underlying_index = pd.DatetimeIndex([
            pd.Timestamp("2026-01-05 09:20", tz="Asia/Kolkata"),
        ])
        contract_requests = []

        async def list_contracts(kind, expiry):
            contract_requests.append((kind, expiry))
            if kind == "option":
                return [{
                    "expiry": expiry.isoformat(),
                    "instrument_key": f"NSE_FO|NIFTY-{expiry}-CE",
                    "underlying_key": "NSE_INDEX|Nifty 50",
                    "instrument_type": "CE",
                    "strike_price": 23000,
                    "lot_size": 75,
                    "weekly": expiry == weekly_expiry,
                }]
            if expiry == weekly_expiry:
                raise HistoricalMarketDataError(
                    "Upstox returned malformed future contract metadata"
                )
            return [{
                "instrument_type": "FUT",
                "instrument_key": "NSE_FO|NIFTY26JANFUT",
                "expiry": expiry.isoformat(),
            }]

        with (
            patch.object(
                provider,
                "_expiries",
                new_callable=AsyncMock,
                return_value=[weekly_expiry, monthly_expiry],
            ),
            patch.object(
                provider,
                "_contract_list",
                new_callable=AsyncMock,
                side_effect=list_contracts,
            ),
            patch.object(
                provider,
                "_get_candles",
                new_callable=AsyncMock,
                return_value=futures_candles,
            ),
        ):
            aligned = asyncio.run(
                provider.get_futures_volume_series(underlying_index)
            )

        self.assertNotIn(("future", weekly_expiry), contract_requests)
        self.assertIn(("future", monthly_expiry), contract_requests)
        self.assertEqual(aligned.iloc[0], 150)


def test_group2_hand_calculated_indicator_outputs_and_warmup():
    index = pd.date_range("2026-01-05 09:15", periods=5, freq="5min", tz="Asia/Kolkata")
    frame = candles([10, 11, 12, 11, 13], index=index)
    settings = [
        {"type": "SMA", "period": 3},
        {"type": "EMA", "period": 3},
        {"type": "RSI", "period": 3},
        {"type": "ATR", "period": 3},
        {"type": "MACD", "fast": 2, "slow": 3, "signal": 2},
        {"type": "BOLLINGER", "period": 3, "multiplier": 2},
    ]

    values = calculate_indicator_series(frame, settings, include_defaults=False)

    np.testing.assert_allclose(
        values["SMA 3"].to_numpy(),
        [np.nan, np.nan, 11.0, 11.3333333333, 12.0],
        equal_nan=True,
    )
    np.testing.assert_allclose(
        values["EMA 3"].to_numpy(),
        [np.nan, np.nan, 11.0, 11.0, 12.0],
        equal_nan=True,
    )
    assert values["RSI (3)"].iloc[:3].isna().all()
    assert values["RSI (3)"].iloc[3] == pytest.approx(66.6666666667)
    assert values["RSI (3)"].iloc[4] == pytest.approx(83.3333333333)
    np.testing.assert_allclose(
        values["ATR (3)"].to_numpy(),
        [np.nan, np.nan, 2.0, 2.0, 7 / 3],
        equal_nan=True,
    )
    assert values["MACD Histogram (2, 3, 2)"].iloc[4] == pytest.approx(0.0185185185)
    assert values["Bollinger Upper (3, 2)"].iloc[2] == pytest.approx(
        11 + 2 * np.sqrt(2 / 3)
    )


def test_group2_ichimoku_cloud_is_forward_displaced_and_chikou_is_rejected():
    from backend.app.strategies.conditions.validation import validate_conditions

    index = pd.date_range("2026-01-05 09:15", periods=12, freq="5min", tz="Asia/Kolkata")
    frame = candles(np.arange(100.0, 112.0), index=index)
    config = {
        "type": "ICHIMOKU",
        "tenkan": 2,
        "kijun": 3,
        "senkou": 4,
        "displacement": 2,
    }
    values = calculate_indicator_series(frame, [config], include_defaults=False)
    span_a = (
        (frame["high"].rolling(2, min_periods=2).max()
         + frame["low"].rolling(2, min_periods=2).min()) / 2
        + (frame["high"].rolling(3, min_periods=3).max()
           + frame["low"].rolling(3, min_periods=3).min()) / 2
    ) / 2
    span_b = (
        frame["high"].rolling(4, min_periods=4).max()
        + frame["low"].rolling(4, min_periods=4).min()
    ) / 2
    np.testing.assert_allclose(
        values["Ichimoku (2, 3, 4) Senkou A"],
        span_a.shift(2),
        equal_nan=True,
    )
    np.testing.assert_allclose(
        values["Ichimoku (2, 3, 4) Senkou B"],
        span_b.shift(2),
        equal_nan=True,
    )

    issues = validate_conditions(
        [{"entry_when": [
            {
                "lhs": "Ichimoku (2, 3, 4) Chikou",
                "op": ">",
                "rhs_value": 0,
            },
            {
                "lhs": "Ichimoku (2, 3, 4) Chikou Slope",
                "op": ">",
                "rhs_value": 0,
            },
        ]}],
        available_columns=set(values),
    )
    assert sum(issue["code"] == "LOOKAHEAD_INDICATOR" for issue in issues) == 2


def test_group2_supertrend_pine_direction_alias_and_future_independence():
    rng = np.random.default_rng(42)
    index = pd.date_range("2026-01-05 09:15", periods=80, freq="5min", tz="Asia/Kolkata")
    close = 100 + np.cumsum(rng.normal(0, 1, len(index)))
    high = close + rng.uniform(0.1, 2, len(index))
    low = close - rng.uniform(0.1, 2, len(index))
    volume = rng.integers(10, 1000, len(index))
    frame = candles(close, high=high, low=low, volume=volume, index=index)
    configs = [
        {"type": "EMA", "period": 5},
        {"type": "RSI", "period": 5},
        {"type": "ATR", "period": 5},
        {"type": "MACD", "fast": 3, "slow": 5, "signal": 2},
        {"type": "BOLLINGER", "period": 5},
        {"type": "SUPERTREND", "period": 3, "multiplier": 2},
        {"type": "PSAR"},
        {"type": "CHANDELIER", "period": 5},
        {"type": "FISHER", "period": 5},
        {"type": "ADX", "period": 5},
        {"type": "CCI", "period": 5},
        {"type": "MFI", "period": 5},
        {"type": "ICHIMOKU", "tenkan": 3, "kijun": 5, "senkou": 8, "displacement": 2},
    ]

    values = calculate_indicator_series(frame, configs, include_defaults=False)
    direction = values["Supertrend (3, 2) Direction"]
    pine_direction = values["Supertrend (3, 2) Direction (Pine)"]

    np.testing.assert_allclose(pine_direction, -direction, equal_nan=True)
    cutoff = 50
    altered = frame.copy()
    altered_close = close[cutoff:] + rng.normal(50, 5, len(index) - cutoff)
    altered.loc[index[cutoff:], "close"] = altered_close
    altered.loc[index[cutoff:], "high"] = altered_close + rng.uniform(
        0.1, 2, len(index) - cutoff
    )
    altered.loc[index[cutoff:], "low"] = altered_close - rng.uniform(
        0.1, 2, len(index) - cutoff
    )
    altered.loc[index[cutoff:], "volume"] *= 3
    future_changed = calculate_indicator_series(
        altered,
        configs,
        include_defaults=False,
    )
    for name in values:
        if "chikou" in name.casefold().split():
            continue
        np.testing.assert_allclose(
            values[name].iloc[:cutoff],
            future_changed[name].iloc[:cutoff],
            equal_nan=True,
            err_msg=name,
        )


def test_group2_supertrend_and_adx_match_hand_computed_trend_fixture():
    close = np.arange(100.0, 130.0)
    frame = candles(close, high=close + 1, low=close - 1)

    values = calculate_indicator_series(
        frame,
        [
            {"type": "SUPERTREND", "period": 1, "multiplier": 1},
            {"type": "ADX", "period": 1},
        ],
        include_defaults=False,
    )

    np.testing.assert_allclose(values["Supertrend (1, 1)"], close - 2)
    assert values["Supertrend (1, 1) Direction"].dropna().eq(1).all()
    assert values["ADX Plus DI (1)"].iloc[1:].eq(50).all()
    assert values["ADX Minus DI (1)"].iloc[1:].eq(0).all()
    assert values["ADX ADX (1)"].iloc[1:].eq(100).all()


def test_D15_rsi_legacy_alias_matches_wilder_output():
    from backend.app.indicators import legacy_aliases

    frame = candles([100 + value for value in range(14)] + [112])
    values = calculate_indicator_series(
        frame,
        [{"type": "RSI", "period": 14}],
        include_defaults=False,
    )
    alias = legacy_aliases()["rsi"]

    assert alias == "RSI (14)"
    assert values[alias].iloc[:14].isna().all()
    # 13 gains and one loss seed Wilder averages: RSI = 100 * 13 / 14.
    assert values[alias].iloc[14] == pytest.approx(100 * 13 / 14)


def test_group2_incremental_indicator_updates_match_full_recompute(monkeypatch):
    from backend.app.indicators import engine as indicator_engine

    index = pd.date_range("2026-01-05 09:15", periods=100, freq="5min", tz="UTC")
    close = 100 + np.sin(np.arange(100) / 4) * 3 + np.arange(100) * 0.1
    frame = candles(close, index=index)
    settings = [
        {"type": "EMA", "period": 9},
        {"type": "SMA", "period": 10},
        {"type": "RSI", "period": 14},
        {"type": "ATR", "period": 14},
        {"type": "MACD", "fast": 12, "slow": 26, "signal": 9},
        {"type": "BOLLINGER", "period": 20, "multiplier": 2},
    ]
    calculator = IndicatorCalculator(settings)
    calculator.update(frame.iloc[:50])
    original = indicator_engine.calculate_indicator_series
    calculated_lengths = []

    def bounded_calculation(candles_frame, *args, **kwargs):
        calculated_lengths.append(len(candles_frame))
        assert len(candles_frame) <= 50
        return original(candles_frame, *args, **kwargs)

    monkeypatch.setattr(
        indicator_engine,
        "calculate_indicator_series",
        bounded_calculation,
    )
    updated = calculator.update(frame.iloc[50:])
    monkeypatch.setattr(indicator_engine, "calculate_indicator_series", original)
    expected = original(frame, settings, include_defaults=False)

    assert calculated_lengths
    assert all(len(values) == len(frame) for values in updated.values())
    for name in expected:
        np.testing.assert_allclose(updated[name], expected[name], equal_nan=True)


def test_group2_incremental_update_recalculates_historical_corrections():
    index = pd.date_range("2026-01-05 09:15", periods=100, freq="5min", tz="UTC")
    close = 100 + np.sin(np.arange(100) / 4) * 3 + np.arange(100) * 0.1
    frame = candles(close, index=index)
    settings = [
        {"type": "EMA", "period": 9},
        {"type": "SMA", "period": 10},
        {"type": "RSI", "period": 14},
    ]
    calculator = IndicatorCalculator(settings)
    calculator.update(frame.iloc[:50])

    corrected = frame.copy()
    corrected.iloc[49, corrected.columns.get_loc("close")] += 5
    updated = calculator.update(corrected.iloc[40:80])
    expected = calculate_indicator_series(
        corrected.iloc[:80],
        settings,
        include_defaults=False,
    )

    for name in expected:
        np.testing.assert_allclose(updated[name], expected[name], equal_nan=True)


def test_group2_htf_indicator_appears_only_after_higher_timeframe_close():
    index = pd.date_range("2026-01-05 09:15", periods=8, freq="5min", tz="Asia/Kolkata")
    frame = candles(np.arange(100.0, 108.0), index=index)
    config = {"type": "EMA", "period": 1, "timeframe": "15m"}

    values = calculate_indicator_series(frame, [config], include_defaults=False)
    series = values["EMA 1 [15m]"]

    assert series.iloc[:3].isna().all()
    assert series.loc[pd.Timestamp("2026-01-05 09:30", tz="Asia/Kolkata")] == 102.0
    assert series.loc[pd.Timestamp("2026-01-05 09:45", tz="Asia/Kolkata")] == 105.0


def test_group2_candle_index_contract_and_explicit_legacy_aliases():
    from backend.app.indicators import legacy_aliases
    from backend.app.indicators.engine import (
        assert_open_time_index,
        normalize_candle_index,
    )

    index = pd.date_range("2026-01-05 09:20", periods=3, freq="5min", tz="UTC")
    frame = candles([100.0, 101.0, 102.0], index=index)
    frame.attrs["timeframe"] = "5m"
    normalized = normalize_candle_index(frame, convention="close_time")

    assert normalized.index[0] == pd.Timestamp("2026-01-05 09:15", tz="UTC")
    assert_open_time_index(normalized)
    aliases = legacy_aliases()
    assert aliases["rsi"] == "RSI (14)"
    assert aliases["atr"] == "ATR (14)"
    assert aliases["ema9"] == "EMA 9 (Fast)"

    with pytest.raises(ValueError, match="timezone-aware"):
        assert_open_time_index(frame.set_axis(frame.index.tz_localize(None)))


if __name__ == "__main__":
    unittest.main()
