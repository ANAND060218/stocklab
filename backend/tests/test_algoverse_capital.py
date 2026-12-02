import asyncio
import unittest
from unittest.mock import patch

import pandas as pd
from fastapi import HTTPException

from algoverse_unified_engine import AlgoverseEngine
from backend.app.api import backtest
from backend.app.market_data.upstox_derivatives import HistoricalMarketDataError


class FakeDerivativeData:
    async def resolve_contract(self, leg, timestamp, spot):
        return {
            "entry_price": 125.0,
            "lot_size": 50,
            "strike": 25250.0,
            "instrument_key": "fake-contract",
            "trading_symbol": "NIFTY-FAKE-PE",
            "expiry": "2026-11-19",
        }

    async def price_at(self, instrument_key, timestamp):
        return 125.0


class LosingDerivativeData(FakeDerivativeData):
    async def price_at(self, instrument_key, timestamp):
        return 113.0


class MarginQuoteDerivativeData(FakeDerivativeData):
    async def quote_current_basket_margin(self, legs, *, product):
        assert len(legs) == 1
        assert product == "I"
        return {
            "status": "current_provider_quote",
            "required_margin": 1250.0,
            "final_margin": 1000.0,
            "historical": False,
        }


def _long_put_config(capital):
    return {
        "instrument": "NIFTY 50",
        "timeframe": "5m",
        "capital": capital,
        "slippage": 0.05,
        "strategy_type": "intraday",
        "trading_window": {"start_time": "09:15", "end_time": "15:14"},
        "risk_management": {"max_transactions_per_day": 1},
        "cases": [
            {
                "case_id": 1,
                "name": "Long Put",
                "entry_when": [
                    {
                        "lhs": "Time",
                        "op": ">=",
                        "rhs_type": "value",
                        "rhs_value": "09:20",
                    }
                ],
                "exit_when": [],
                "legs": [
                    {
                        "action": "Buy",
                        "segment": "Option",
                        "option_type": "PE",
                        "strike_selection": "ATM",
                        "lots": 1,
                    }
                ],
            }
        ],
    }


def _candles():
    index = pd.date_range(
        "2026-11-10 09:15",
        periods=3,
        freq="5min",
        tz="Asia/Kolkata",
    )
    return pd.DataFrame(
        {
            "open": [25200.0, 25200.0, 25200.0],
            "high": [25210.0, 25210.0, 25210.0],
            "low": [25190.0, 25190.0, 25190.0],
            "close": [25200.0, 25200.0, 25200.0],
            "volume": [10.0, 10.0, 10.0],
        },
        index=index,
    )


class AlgoverseCapitalTests(unittest.TestCase):
    def test_long_option_trade_is_rejected_when_premium_exceeds_capital(self):
        result = asyncio.run(
            AlgoverseEngine(_long_put_config(150)).run(
                _candles(),
                FakeDerivativeData(),
            )
        )

        self.assertEqual(result["trades"], [])
        self.assertTrue(
            any(
                item["reason"].startswith("Insufficient capital:")
                for item in result["entry_rejections"]
            )
        )

    def test_affordable_long_option_records_the_entry_capital_requirement(self):
        result = asyncio.run(
            AlgoverseEngine(_long_put_config(7000)).run(
                _candles(),
                FakeDerivativeData(),
            )
        )

        self.assertEqual(len(result["trades"]), 1)
        # 50 contracts fill at ₹125.05 = ₹6,252.50; entry charges are ₹26.42.
        self.assertAlmostEqual(result["trades"][0]["capital_required"], 6278.92)
        self.assertEqual(result["cost_basis"], "UNCONFIGURED")
        self.assertEqual(result["initial_capital"], 7000)
        leg = result["trades"][0]["legs"][0]
        self.assertEqual(leg["lot_size"], 50)
        self.assertEqual(leg["qty"], 50)

    def test_upstox_basket_margin_quote_is_saved_with_trade(self):
        result = asyncio.run(
            AlgoverseEngine(_long_put_config(7000)).run(
                _candles(),
                MarginQuoteDerivativeData(),
            )
        )

        quote = result["trades"][0]["margin_requirement"]["upstox_current_quote"]
        self.assertEqual(quote["required_margin"], 1250.0)
        self.assertFalse(quote["historical"])

    def test_daily_loss_limit_closes_an_open_position(self):
        config = _long_put_config(7000)
        config["risk_management"]["daily_max_loss"] = 500
        result = asyncio.run(
            AlgoverseEngine(config).run(
                _candles(),
                LosingDerivativeData(),
            )
        )

        self.assertEqual(len(result["trades"]), 1)
        self.assertEqual(result["trades"][0]["exit_reason"], "Max Daily Loss Hit")
        self.assertLessEqual(result["trades"][0]["profit"], -500)

    def test_max_drawdown_is_relative_to_the_high_water_mark(self):
        engine = AlgoverseEngine({"capital": 150, "cases": []})
        metrics = engine._compile_analytics(
            [],
            [
                {"date": "2026-10-14 09:00", "equity": 4592.15},
                {"date": "2026-10-14 10:00", "equity": 4423.28},
            ],
            4423.28,
        )

        self.assertEqual(
            metrics["max_drawdown"],
            round((4592.15 - 4423.28) / 4592.15 * 100, 2),
        )
        self.assertEqual(metrics["drawdown_days"], 1)

    def test_missing_historical_contract_prices_stop_without_estimates(self):
        now = pd.Timestamp.now(tz="Asia/Kolkata").normalize() - pd.Timedelta(days=2)
        index = pd.DatetimeIndex(
            [now + pd.Timedelta(hours=9, minutes=15 + 5 * i) for i in range(3)]
        )
        candles = pd.DataFrame(
            {
                "open": [100.0, 100.0, 100.0],
                "high": [101.0, 101.0, 101.0],
                "low": [99.0, 99.0, 99.0],
                "close": [100.0, 100.0, 100.0],
                "volume": [10.0, 10.0, 10.0],
            },
            index=index,
        )

        class NoHistoricalContracts:
            async def close(self):
                return None

        class FailingEngine:
            def __init__(self, config):
                pass

            async def run(self, dataframe, derivative_data=None):
                raise HistoricalMarketDataError("No historical contract candles.")

        async def fake_run_io_task(function, *args, **kwargs):
            return candles

        config = {
            "instrument": "RELIANCE",
            "timeframe": "5m",
            "capital": 10000,
            "from_date": str(index[0].date()),
            "to_date": str(index[-1].date()),
            "indicator_config": [],
            "cases": [
                {
                    "legs": [
                        {
                            "action": "Buy",
                            "segment": "Option",
                            "option_type": "CE",
                            "strike_selection": "ATM",
                            "lots": 1,
                        }
                    ]
                }
            ],
        }

        with (
            patch.object(backtest, "run_io_task", fake_run_io_task),
            patch.object(backtest, "UpstoxDerivativesData", return_value=NoHistoricalContracts()),
            patch.object(backtest, "AlgoverseEngine", FailingEngine),
            patch.object(backtest, "run_cpu_task") as run_cpu_task,
        ):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(backtest.run_algoverse_strategy(config))

        self.assertEqual(raised.exception.status_code, 422)
        self.assertIn("without estimated pricing", raised.exception.detail)
        run_cpu_task.assert_not_called()


if __name__ == "__main__":
    unittest.main()
