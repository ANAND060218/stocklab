import asyncio
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from zoneinfo import ZoneInfo

import pandas as pd
import numpy as np

from backend.app.execution import strategy_runtime as runtime_module
from backend.app.execution.strategy_runtime import (
    StrategyRuntimeService,
    _algoverse_position_continues,
    _matching_algoverse_entry_order,
    _fresh_option_quote,
    _gate_paper_result_for_market_hours,
    _paper_order_leg_fills,
    _paper_trade_counts_toward_realized,
    _trade_time,
    _normalize_quote_backed_entry_fills,
    _quote_backed_paper_stats,
    _merge_candle_frames,
    _rebuild_quote_backed_engine_state,
    _run_algoverse_strategy_worker,
    _run_pine_strategy_worker,
)
from backend.app.models import OrderSideEnum, PaperOrder, PositionStatusEnum
from algoverse_unified_engine import AlgoverseEngine
from pine_strategy_engine import _live_signal_is_eligible
from pine_strategy_engine import PineBacktester


def test_merge_candle_frames_keeps_intraday_candle_for_duplicate_timestamp():
    timestamp = pd.Timestamp("2026-11-12 09:15", tz="Asia/Kolkata")
    historical = pd.DataFrame(
        [{"open": 100, "high": 101, "low": 99, "close": 100, "volume": 10}],
        index=pd.DatetimeIndex([timestamp]),
    )
    intraday = pd.DataFrame(
        [{"open": 100, "high": 103, "low": 99, "close": 102, "volume": 25}],
        index=pd.DatetimeIndex([timestamp]),
    )

    merged = _merge_candle_frames(historical, intraday)

    assert len(merged) == 1
    assert merged.iloc[0]["close"] == 102
    assert merged.iloc[0]["volume"] == 25


def test_trade_time_treats_engine_formatted_local_exit_as_ist():
    assert _trade_time(
        {"exit_time": "20 Nov 2026 11:56"},
        "exit_time",
    ) == datetime(2026, 11, 20, 6, 26, tzinfo=timezone.utc)


def test_pine_runtime_uses_deployed_execution_mode_for_legacy_config():
    captured = {}

    class FakePineBacktester:
        def __init__(self, **kwargs):
            captured.update(kwargs)
            self.open_position = None

        def run(self, bars):
            return [], [], [], [], [], [], [], [], []

    with patch(
        "backend.app.execution.strategy_runtime.PineBacktester",
        FakePineBacktester,
    ):
        _run_pine_strategy_worker(
            {
                "strategy": "pine_ema_supertrend",
                "execution_mode": "options_atm",
                "parameters": {
                    "slippage_pct": 0.1,
                    "days_of_week": [0, 2],
                },
            },
            pd.DataFrame(),
        )

    assert captured["execution_mode"] == "options_atm"
    assert "slippage_pct" not in captured
    assert captured["days_of_week"] == [0, 2]


def test_pine_vwap_uses_futures_ohlcv_when_attached_to_index_bars():
    times = pd.date_range(
        "2026-11-18 09:15",
        periods=3,
        freq="5min",
        tz="Asia/Kolkata",
    )
    bars = pd.DataFrame(
        {
            "open": [100.0, 101.0, 102.0],
            "high": [101.0, 102.0, 103.0],
            "low": [99.0, 100.0, 101.0],
            "close": [100.0, 101.0, 102.0],
            "volume": [0.0, 0.0, 0.0],
            "futures_open": [2000.0, 2001.0, 2002.0],
            "futures_high": [2001.0, 2002.0, 2003.0],
            "futures_low": [1999.0, 2000.0, 2001.0],
            "futures_close": [2000.0, 2001.0, 2002.0],
            "futures_volume": [1.0, 2.0, 3.0],
        },
        index=times,
    )
    bars.attrs["vwap_requires_futures"] = True

    *_, vwap_values, _ = PineBacktester(use_vwap=True).run(bars)

    expected = ((2000.0 * 1.0) + (2001.0 * 2.0) + (2002.0 * 3.0)) / 6.0
    assert vwap_values[-1]["value"] == round(expected, 2)


def test_index_market_snapshot_enriches_spot_bars_with_aligned_futures_ohlcv():
    times = pd.date_range(
        "2026-11-20 09:15",
        periods=2,
        freq="5min",
        tz="Asia/Kolkata",
    )
    spot_bars = pd.DataFrame(
        {
            "open": [100.0, 101.0],
            "high": [101.0, 102.0],
            "low": [99.0, 100.0],
            "close": [100.0, 101.0],
            "volume": [0.0, 0.0],
        },
        index=times,
    )
    futures_bars = pd.DataFrame(
        {
            "open": [2000.0, 2001.0],
            "high": [2001.0, 2002.0],
            "low": [1999.0, 2000.0],
            "close": [2000.0, 2001.0],
            "volume": [100.0, 200.0],
        },
        index=times,
    )
    calls = {}

    class FakeFuturesData:
        def __init__(self, **kwargs):
            calls["config"] = kwargs

        async def get_futures_candles(self, candle_index):
            calls["index"] = candle_index
            return futures_bars

        async def close(self):
            calls["closed"] = True

    runtime = StrategyRuntimeService()
    runtime._provider.get_quote = AsyncMock(return_value={
        "status": "success",
        "data": {"NIFTY": {"last_price": 101.0}},
    })
    with (
        patch.object(
            runtime_module,
            "get_historical_candles",
            new_callable=AsyncMock,
            return_value=spot_bars,
        ),
        patch.object(
            runtime_module,
            "get_intraday_candles",
            new_callable=AsyncMock,
            return_value=spot_bars.iloc[0:0],
        ),
        patch.object(runtime_module.settings, "UPSTOX_ACCESS_TOKEN", "test-token"),
        patch.object(runtime_module, "UpstoxDerivativesData", FakeFuturesData),
        patch.object(
            runtime_module.upstox_market_feed,
            "get_quote",
            new_callable=AsyncMock,
            return_value=None,
        ),
    ):
        snapshot = asyncio.run(runtime._load_market_snapshot("NIFTY 50", "5m"))

    assert snapshot["bars"]["close"].tolist() == [100.0, 101.0]
    assert snapshot["bars"]["futures_close"].tolist() == [2000.0, 2001.0]
    assert snapshot["bars"]["indicator_volume"].tolist() == [100.0, 200.0]
    assert "futures_close" not in snapshot["raw_bars"].columns
    assert calls["closed"] is True
    assert calls["config"]["symbol"] == "NIFTY 50"


def test_index_market_snapshot_skips_futures_for_volume_independent_strategy():
    times = pd.date_range(
        "2026-11-20 09:15",
        periods=2,
        freq="5min",
        tz="Asia/Kolkata",
    )
    bars = pd.DataFrame(
        {
            "open": [100.0, 101.0],
            "high": [101.0, 102.0],
            "low": [99.0, 100.0],
            "close": [100.0, 101.0],
            "volume": [0.0, 0.0],
        },
        index=times,
    )
    runtime = StrategyRuntimeService()
    runtime._provider.get_quote = AsyncMock(return_value={
        "status": "success",
        "data": {"NIFTY": {"last_price": 101.0}},
    })
    with (
        patch.object(
            runtime_module,
            "get_historical_candles",
            new_callable=AsyncMock,
            return_value=bars,
        ),
        patch.object(
            runtime_module,
            "get_intraday_candles",
            new_callable=AsyncMock,
            return_value=bars.iloc[0:0],
        ),
        patch.object(
            runtime_module,
            "UpstoxDerivativesData",
        ) as futures_provider,
        patch.object(
            runtime_module.upstox_market_feed,
            "get_quote",
            new_callable=AsyncMock,
            return_value=None,
        ),
    ):
        snapshot = asyncio.run(
            runtime._load_market_snapshot(
                "NIFTY 50",
                "5m",
                require_index_futures=False,
            )
        )

    futures_provider.assert_not_called()
    assert snapshot["bars"]["volume"].tolist() == [0.0, 0.0]
    assert snapshot["bars"]["indicator_volume"].isna().all()
    assert snapshot["bars"].attrs["indicator_volume_source"] == (
        "Not requested by strategy conditions"
    )


def test_live_strategy_volume_requirement_tracks_actual_conditions():
    config = {
        "source": "algoverse",
        "strategy_config": {
            "cases": [{
                "entry_when": [{"lhs": "RSI (14)", "op": ">", "rhs_value": 50}],
                "exit_when": [],
            }],
        },
    }
    assert runtime_module._strategy_requires_index_volume(config) is False
    config["strategy_config"]["cases"][0]["entry_when"].append({
        "lhs": "Current Candle Close",
        "op": ">",
        "rhs_type": "indicator",
        "rhs_indicator": "VWAP",
    })
    assert runtime_module._strategy_requires_index_volume(config) is True


def test_pine_backtest_filters_entries_by_selected_ist_weekday():
    times = pd.date_range(
        "2026-11-18 09:15",
        periods=30,
        freq="5min",
        tz="Asia/Kolkata",
    )
    close = np.array([100.0] * 20 + [
        100.5, 101, 101.5, 102, 102.5, 103, 103.5, 104, 104.5, 105,
    ])
    candles = pd.DataFrame({
        "open": close,
        "high": close + 0.1,
        "low": close - 0.1,
        "close": close,
        "volume": np.full(len(close), 100.0),
    }, index=times)

    def fake_supertrend(high, low, close, length=10, factor=3):
        return (
            pd.Series(np.full(len(close), 90.0), index=close.index),
            np.full(len(close), -1),
        )

    with (
        patch("pine_strategy_engine.pine_supertrend", fake_supertrend),
        patch(
            "pine_strategy_engine.pine_rsi",
            lambda close, length=14: pd.Series(np.full(len(close), 60.0), index=close.index),
        ),
        patch(
            "pine_strategy_engine.pine_atr",
            lambda high, low, close, length=14: pd.Series(
                np.full(len(close), 0.5),
                index=close.index,
            ),
        ),
        patch(
            "pine_strategy_engine.pine_vwap",
            lambda frame: pd.Series(np.full(len(frame), 90.0), index=frame.index),
        ),
    ):
        blocked_trades, _, _, blocked_markers, *_ = PineBacktester(
            days_of_week=[0],
        ).run(candles)
        allowed_trades, _, _, allowed_markers, *_ = PineBacktester(
            days_of_week=[2],
        ).run(candles)

    assert blocked_trades.empty
    assert not any(marker["text"].startswith("CE +") for marker in blocked_markers)
    assert len(allowed_trades) == 1
    assert any(marker["text"].startswith("CE +") for marker in allowed_markers)


def test_algoverse_paper_worker_preserves_selected_weekdays_for_engine():
    captured = {}

    class FakeAlgoverseEngine:
        def __init__(self, config):
            captured.update(config)

        async def run(self, bars, **kwargs):
            return {
                "trades": [],
                "open_position": None,
                "candles": [],
                "markers": [],
                "indicator_values": {},
            }

    config = {
        "runtime": {"trading_windows": []},
        "strategy_config": {
            "trading_window": {
                "start_time": "09:20",
                "end_time": "15:14",
                "days_of_week": [0, 2],
            },
        },
    }
    with patch(
        "backend.app.execution.strategy_runtime.AlgoverseEngine",
        FakeAlgoverseEngine,
    ):
        _run_algoverse_strategy_worker(config, pd.DataFrame())

    assert captured["_live_mode"] is True
    assert captured["trading_window"]["days_of_week"] == [0, 2]


def test_algoverse_paper_worker_blocks_entry_on_unselected_ist_weekday():
    def run_for(day: str):
        times = pd.date_range(
            f"{day} 09:15",
            periods=2,
            freq="5min",
            tz="Asia/Kolkata",
        )
        bars = pd.DataFrame(
            {
                "open": [100.0, 101.0],
                "high": [101.0, 102.0],
                "low": [99.0, 100.0],
                "close": [100.0, 101.0],
                "volume": [10.0, 10.0],
            },
            index=times,
        )
        config = {
            "runtime": {
                "started_at": f"{day}T09:00:00+05:30",
                "trading_windows": [],
            },
            "strategy_config": {
                "instrument": "RELIANCE",
                "timeframe": "5m",
                "capital": 100_000,
                "strategy_type": "intraday",
                "trading_window": {
                    "start_time": "09:15",
                    "end_time": "15:14",
                    "days_of_week": [2],
                },
                "risk_management": {
                    "max_transactions_per_day": 1,
                    "transaction_sl_pct": 0,
                    "transaction_tp_pct": 0,
                },
                "cases": [{
                    "case_id": 1,
                    "entry_when": [{
                        "lhs": "Current Candle Close",
                        "op": ">=",
                        "rhs_value": 100,
                    }],
                    "exit_when": [],
                    "legs": [{
                        "segment": "Equity",
                        "action": "Buy",
                        "lots": 1,
                    }],
                }],
            },
        }
        return _run_algoverse_strategy_worker(config, bars)

    tuesday = run_for("2026-10-20")
    wednesday = run_for("2026-10-21")

    assert tuesday["open_position"] is None
    assert wednesday["open_position"] is not None


def test_merge_candle_frames_keeps_both_sorted_candle_sources():
    historical_time = pd.Timestamp("2026-11-11 15:25", tz="Asia/Kolkata")
    intraday_time = pd.Timestamp("2026-11-12 09:15", tz="Asia/Kolkata")
    historical = pd.DataFrame(
        [{"open": 100, "high": 101, "low": 99, "close": 100, "volume": 10}],
        index=pd.DatetimeIndex([historical_time]),
    )
    intraday = pd.DataFrame(
        [{"open": 102, "high": 103, "low": 101, "close": 102, "volume": 25}],
        index=pd.DatetimeIndex([intraday_time]),
    )

    merged = _merge_candle_frames(historical, intraday)

    assert merged.index.is_monotonic_increasing
    assert list(merged.index) == [historical_time, intraday_time]


def test_strategy_result_is_cached_for_unchanged_completed_candle():
    async def verify():
        runtime = StrategyRuntimeService()
        config = {
            "source": "pine",
            "strategy": "pine_ema_supertrend",
            "symbol": "NIFTY 50",
            "timeframe": "5m",
            "runtime": {"started_at": "2026-11-12T09:15:00+05:30", "trading_windows": []},
        }
        bars = pd.DataFrame(
            [{"open": 100, "high": 101, "low": 99, "close": 100, "volume": 5}],
            index=pd.DatetimeIndex(
                [pd.Timestamp("2026-11-12 09:15", tz="Asia/Kolkata")]
            ),
        )
        result = {"trades": [], "open_position": None}

        with patch.object(
            runtime, "_run_strategy", new_callable=AsyncMock, return_value=result
        ) as run_strategy:
            first = await runtime._cached_strategy_result(7, config, bars)
            second = await runtime._cached_strategy_result(7, config, bars)

        assert first is second
        run_strategy.assert_awaited_once_with(config, bars)

    asyncio.run(verify())


def test_pine_live_start_uses_completed_candle_close_time():
    candle_start = pd.Timestamp("2026-11-20 09:15", tz="Asia/Kolkata")
    deployed_during_candle = pd.Timestamp("2026-11-20 09:17", tz="Asia/Kolkata")
    deployed_after_candle = pd.Timestamp("2026-11-20 09:21", tz="Asia/Kolkata")

    assert _live_signal_is_eligible(
        candle_start, "5m", deployed_during_candle, []
    )
    assert not _live_signal_is_eligible(
        candle_start, "5m", deployed_after_candle, []
    )


def test_pine_live_window_end_uses_completed_candle_close_time():
    candle_start = pd.Timestamp("2026-11-20 09:15", tz="Asia/Kolkata")
    window_ends_during_candle = pd.Timestamp("2026-11-20 09:19", tz="Asia/Kolkata")

    assert not _live_signal_is_eligible(
        candle_start,
        "5m",
        None,
        [(pd.Timestamp("2026-11-20 09:00", tz="Asia/Kolkata"), window_ends_during_candle)],
    )


def test_paper_result_does_not_execute_or_clear_positions_after_market_close():
    existing_position = {"entry_time": "2026-11-19T10:00:00+05:30"}
    calculated_result = {
        "trades": [{"manual_exit": True}],
        "open_position": None,
        "candles": [],
    }

    gated_result, deferred = _gate_paper_result_for_market_hours(
        calculated_result,
        existing_position,
        datetime(2026, 11, 19, 17, 57, tzinfo=ZoneInfo("Asia/Kolkata")),
    )

    assert deferred is True
    assert gated_result["trades"] == []
    assert gated_result["open_position"] == existing_position
    assert calculated_result["trades"]


def test_strategy_result_cache_is_invalidated_by_paper_history_revision():
    async def verify():
        runtime = StrategyRuntimeService()
        config = {
            "source": "algoverse",
            "mode": "paper",
            "strategy_config": {"cases": []},
            "runtime": {
                "started_at": "2026-11-12T09:15:00+05:30",
                "trading_windows": [],
                "history_revision": 1,
            },
        }
        bars = pd.DataFrame(
            [{"open": 100, "high": 101, "low": 99, "close": 100, "volume": 5}],
            index=pd.DatetimeIndex(
                [pd.Timestamp("2026-11-12 09:15", tz="Asia/Kolkata")]
            ),
        )
        results = [
            {"trades": [], "open_position": {"entry_time": "first"}},
            {"trades": [], "open_position": None},
        ]

        with patch.object(
            runtime, "_run_strategy", new_callable=AsyncMock, side_effect=results
        ) as run_strategy:
            first = await runtime._cached_strategy_result(7, config, bars)
            config["runtime"]["history_revision"] = 2
            second = await runtime._cached_strategy_result(7, config, bars)

        assert first["open_position"] is not None
        assert second["open_position"] is None
        assert run_strategy.await_count == 2

    asyncio.run(verify())


def test_pending_algoverse_entry_is_reused_instead_of_recomputed_on_new_candles():
    async def verify():
        runtime = StrategyRuntimeService()
        pending = {
            "case_id": 1,
            "entry_time": "20 Nov 2026 10:25",
            "entry_timestamp": 1_795_150_500,
            "legs": [{"instrument_key": "NSE_FO|contract-1"}],
        }
        config = {
            "source": "algoverse",
            "mode": "paper",
            "strategy_config": {"cases": []},
            "runtime": {"pending_option_position": pending},
        }
        bars = pd.DataFrame(
            [{"open": 100, "high": 101, "low": 99, "close": 100, "volume": 5}],
            index=pd.DatetimeIndex(
                [pd.Timestamp("2026-11-20 10:40", tz="Asia/Kolkata")]
            ),
        )

        with patch.object(
            runtime, "_run_strategy", new_callable=AsyncMock
        ) as run_strategy:
            result = await runtime._cached_strategy_result(11, config, bars)

        assert result["open_position"]["entry_timestamp"] == pending["entry_timestamp"]
        assert result["entry_signal_count"] == 1
        run_strategy.assert_not_awaited()

    asyncio.run(verify())


def test_paper_entry_sync_uses_strategy_daily_loss_limit():
    async def verify():
        runtime = StrategyRuntimeService()
        db = SimpleNamespace(
            execute=AsyncMock(
                return_value=SimpleNamespace(
                    scalars=lambda: SimpleNamespace(all=lambda: [])
                )
            )
        )
        strategy = SimpleNamespace(
            id=3,
            name="Entry sync regression",
            config_json={
                "source": "pine",
                "mode": "paper",
                "max_daily_loss": 1250,
            },
            status="RUNNING",
        )
        instance = SimpleNamespace(
            id=4,
            current_position="FLAT",
            position_qty=0,
            avg_entry_price=0,
            unrealized_pnl=0,
            current_sl=None,
            current_tp=None,
            status="RUNNING",
            realized_pnl=0,
            total_trades=0,
            winning_trades=0,
        )
        instrument = SimpleNamespace(id=5, symbol="NIFTY 50")
        open_position = {
            "side": "LONG",
            "premium_quantity": 1,
            "premium_entry_price": 100,
            "legs": [],
        }
        execution_result = SimpleNamespace(is_basket_complete=True)

        with patch.object(
            runtime.paper_execution,
            "execute_entry",
            new_callable=AsyncMock,
            return_value=execution_result,
        ) as execute_entry, patch.object(
            runtime,
            "_add_signal",
            new_callable=AsyncMock,
        ), patch.object(
            runtime,
            "_mark_paper_position",
            return_value=0,
        ):
            await runtime._sync_paper(
                db,
                strategy,
                instance,
                instrument,
                open_position,
                100,
                [],
                {},
            )

        assert execute_entry.await_args.kwargs["max_daily_loss"] == 1250

    asyncio.run(verify())


def test_algoverse_partial_exit_keeps_the_existing_basket_and_closes_only_the_selected_leg():
    async def verify():
        runtime = StrategyRuntimeService()
        positions = [
            SimpleNamespace(
                position_id=f"position-{leg_id}",
                leg_id=str(leg_id),
                instrument_key=f"contract-{leg_id}",
                instrument_id=5,
                side=OrderSideEnum.BUY if leg_id in (1, 4) else OrderSideEnum.SELL,
                quantity=260.0,
                entry_price=100.0,
                current_price=100.0,
                unrealized_pnl=0.0,
                unrealized_pnl_pct=0.0,
                status=PositionStatusEnum.OPEN,
                pricing_provenance="ACTUAL_BID_ASK",
                opened_at=datetime(2026, 11, 20, 5, 39, tzinfo=timezone.utc),
                meta={},
            )
            for leg_id in range(1, 5)
        ]
        remaining_legs = [
            {
                "leg_id": str(leg_id),
                "instrument_key": f"contract-{leg_id}",
                "action": "BUY" if leg_id in (1, 4) else "SELL",
                "qty": 65,
                "current_premium": 105.0,
                "entry_market_quote_timestamp": "2026-11-20T05:39:28.479684+00:00",
            }
            for leg_id in (1, 3, 4)
        ]
        open_position = {
            "side": "LONG",
            "entry_time": "20 Nov 2026 11:00",
            "entry_timestamp": 1795152600,
            "premium_quantity": 195,
            "legs": remaining_legs,
        }
        exit_trade = {
            "reason": "Manual Exit",
            "manual_exit": True,
            "pnl": 100.0,
            "legs": [{
                "leg_id": "2",
                "instrument_key": "contract-2",
                "qty": 65,
                "exit_reason": "Manual Exit",
            }],
            "remaining_legs": remaining_legs,
        }
        quote_time = datetime.now(timezone.utc).isoformat()
        db = SimpleNamespace(
            execute=AsyncMock(side_effect=[
                SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: positions)),
                SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [])),
                SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [])),
            ])
        )
        strategy = SimpleNamespace(
            config_json={"source": "algoverse", "mode": "paper"},
            status="RUNNING",
            name="Iron Condor",
        )
        instance = SimpleNamespace(
            id=12,
            current_position="LONG",
            position_qty=260,
            avg_entry_price=-21.0,
            unrealized_pnl=0.0,
            current_sl=None,
            current_tp=None,
            status="RUNNING",
            realized_pnl=0.0,
            total_trades=0,
            winning_trades=0,
        )
        instrument = SimpleNamespace(id=5, symbol="NIFTY 50")

        async def close_selected_position(*args, **kwargs):
            position_id = args[1]
            close_quantity = kwargs["close_quantity"]
            position = next(item for item in positions if item.position_id == position_id)
            position.quantity -= close_quantity
            position.status = PositionStatusEnum.CLOSED
            return (
                position,
                SimpleNamespace(net_pnl=-100.0, meta={}),
                SimpleNamespace(fill_quantity=close_quantity, rejection_reason=None),
            )

        with patch.object(
            runtime.paper_execution,
            "execute_exit",
            new_callable=AsyncMock,
            side_effect=close_selected_position,
        ) as execute_exit, patch.object(
            runtime.paper_execution,
            "execute_entry",
            new_callable=AsyncMock,
        ) as execute_entry:
            await runtime._sync_paper(
                db,
                strategy,
                instance,
                instrument,
                open_position,
                25500.0,
                [exit_trade],
                {"paper_trade_accounting_version": 3},
                live_option_quotes={
                    "contract-2": {
                        "instrument_key": "contract-2",
                        "ltp": 110.0,
                        "bid": 109.9,
                        "ask": 110.1,
                        "received_at": quote_time,
                    }
                },
            )

        execute_exit.assert_awaited_once()
        assert execute_exit.await_args.args[1] == "position-2"
        assert execute_exit.await_args.kwargs["close_quantity"] == 65
        assert execute_exit.await_args.kwargs["quote"].instrument_key == "contract-2"
        execute_entry.assert_not_awaited()
        assert positions[1].status == PositionStatusEnum.CLOSED
        assert [position.quantity for position in positions if position.status == PositionStatusEnum.OPEN] == [65, 65, 65]
        assert instance.position_qty == 195

    asyncio.run(verify())


def test_algoverse_open_leg_marks_restore_original_quote_backed_fill_and_leg_quantity():
    async def verify():
        runtime = StrategyRuntimeService()
        position = SimpleNamespace(
            position_id="position-1",
            leg_id="1",
            instrument_key="contract-1",
            instrument_id=5,
            side=OrderSideEnum.BUY,
            quantity=130.0,
            entry_price=72.75,
            current_price=72.75,
            unrealized_pnl=0.0,
            unrealized_pnl_pct=0.0,
            status=PositionStatusEnum.OPEN,
            pricing_provenance="ACTUAL_BID_ASK",
            entry_order_id=53,
            parent_position_id="PAPER-GRP-LATE",
            opened_at=datetime(2026, 11, 20, 6, 7, tzinfo=timezone.utc),
            meta={},
        )
        initial_order = SimpleNamespace(
            id=43,
            leg_id="1",
            instrument_key="contract-1",
            side=OrderSideEnum.BUY,
            avg_fill_price=66.9,
            filled_at=datetime(2026, 11, 20, 5, 39, 28, 678000, tzinfo=timezone.utc),
            parent_order_id="PAPER-GRP-INITIAL",
            pricing_provenance="ACTUAL_BID_ASK",
        )
        later_duplicate_order = SimpleNamespace(
            id=53,
            leg_id="1",
            instrument_key="contract-1",
            side=OrderSideEnum.BUY,
            avg_fill_price=72.75,
            filled_at=datetime(2026, 11, 20, 6, 7, 11, tzinfo=timezone.utc),
            parent_order_id="PAPER-GRP-LATE",
            pricing_provenance="ACTUAL_BID_ASK",
        )
        open_position = {
            "side": "LONG",
            "entry_time": "20 Nov 2026 11:00",
            "entry_timestamp": 1795152600,
            "premium_quantity": 65,
            "legs": [{
                "leg_id": "1",
                "instrument_key": "contract-1",
                "action": "BUY",
                "qty": 65,
                "entry_market_quote_timestamp": "2026-11-20T05:39:28.479684+00:00",
                "current_premium": 72.4,
                "current_premium_provenance": "Upstox Market Data Feed V3",
            }],
        }
        db = SimpleNamespace(
            execute=AsyncMock(side_effect=[
                SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [position])),
                SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [initial_order])),
                # Third call: PaperTrade query for paper_trade_accounting_version upgrade
                SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [])),
            ])
        )
        strategy = SimpleNamespace(
            config_json={"source": "algoverse", "mode": "paper"},
            status="RUNNING",
        )
        instance = SimpleNamespace(
            id=12,
            current_position="LONG",
            position_qty=130.0,
            avg_entry_price=-43.0,
            unrealized_pnl=0.0,
            current_sl=None,
            current_tp=None,
            status="RUNNING",
            realized_pnl=0.0,
            total_trades=0,
            winning_trades=0,
        )
        instrument = SimpleNamespace(id=5, symbol="NIFTY 50")

        assert _algoverse_position_continues(
            open_position,
            [position],
            [{"remaining_legs": open_position["legs"]}],
        )
        assert _matching_algoverse_entry_order(
            [later_duplicate_order, initial_order], open_position["legs"][0]
        ) is initial_order

        await runtime._sync_paper(
            db,
            strategy,
            instance,
            instrument,
            open_position,
            25500.0,
            [],
            {"paper_trade_accounting_version": 3},
        )

        assert position.quantity == 65
        assert position.entry_price == 66.9
        assert position.entry_order_id == 43
        assert position.parent_position_id == "PAPER-GRP-INITIAL"
        assert position.current_price == 72.4
        assert position.unrealized_pnl == 357.5
        assert instance.position_qty == 65
        assert instance.unrealized_pnl == 357.5

    asyncio.run(verify())


def test_algoverse_child_execution_records_do_not_double_count_realized_strategy_pnl():
    legacy_execution_record = SimpleNamespace(
        entry_indicators=None,
        exit_indicators={},
        parent_trade_id="PAPER-GRP-1",
        leg_id="1",
        net_pnl=12000.0,
    )
    paper_execution_record = SimpleNamespace(
        entry_indicators=None,
        exit_indicators={},
        parent_trade_id="PAPER-GRP-2",
        leg_id="1",
        meta={
            "algoverse_paper_execution": True,
            "entry_pricing_provenance": "ACTUAL_BID_ASK",
        },
        price_provenance="ACTUAL_BID_ASK",
        net_pnl=-125.0,
    )
    aggregate_engine_record = SimpleNamespace(
        entry_indicators=[{
            "segment": "Option",
            "entry_market_price_provenance": "ACTUAL_UPSTOX_QUOTE",
            "exit_market_price_provenance": "ACTUAL_UPSTOX_QUOTE",
        }],
        exit_indicators={
            "price_provenance": "ACTUAL_UPSTOX_QUOTE",
            "realized_pnl_source": "paper_execution",
        },
        net_pnl=-120.0,
    )

    assert not _paper_trade_counts_toward_realized(legacy_execution_record)
    assert _paper_trade_counts_toward_realized(paper_execution_record)
    assert not _paper_trade_counts_toward_realized(aggregate_engine_record)


def test_candle_notifications_coalesce_by_symbol_and_timeframe():
    runtime = StrategyRuntimeService()
    runtime._event_wake = asyncio.Event()
    runtime.notify_strategy_change("NIFTY 50", "5m")
    runtime._queue_candle_event({
        "symbol": "NIFTY 50",
        "timeframe": "5m",
        "candle": {"time": 1},
    })

    assert len(runtime._pending_candles) == 1
    assert runtime._pending_candles[("NIFTY 50", "5m")]["candle"]["time"] == 1
    assert runtime._event_wake.is_set()


def test_option_quote_tick_wakes_only_its_strategy_timeframe():
    runtime = StrategyRuntimeService()
    runtime._event_wake = asyncio.Event()
    runtime._option_key_targets["NSE_FO|contract-1"].add(("NIFTY 50", "5m"))

    asyncio.run(
        runtime._on_tick_event(
            None,
            {
                "instrument_key": "NSE_FO|contract-1",
                "tick": {"ltp": 100.0},
            },
        )
    )

    assert runtime._pending_option_targets == {("NIFTY 50", "5m")}
    assert runtime._event_wake.is_set()


def test_stale_option_quote_is_rejected_for_exit_evaluation():
    now = datetime(2026, 11, 17, 10, 0, tzinfo=timezone.utc)
    stale_quote = {
        "ltp": 100.0,
        "received_at": (now - timedelta(seconds=31)).isoformat(),
    }

    assert _fresh_option_quote(stale_quote, now=now) is None


def test_legacy_actual_quote_position_rebuilds_and_honors_its_time_exit():
    entry_stamp = pd.Timestamp("2026-11-17 11:30", tz="Asia/Kolkata")
    exit_stamp = pd.Timestamp("2026-11-17 15:15", tz="Asia/Kolkata")
    bars = pd.DataFrame(
        {
            "open": [25440, 25440],
            "high": [25450, 25450],
            "low": [25430, 25430],
            "close": [25444, 25444],
            "volume": [10, 10],
        },
        index=pd.DatetimeIndex([
            entry_stamp - pd.Timedelta(minutes=5),
            entry_stamp,
        ]),
    )
    leg_defs = [
        ("BUY", "CE", 25550, 13.95, 0.15),
        ("SELL", "CE", 25450, 49.45, 9.90),
        ("SELL", "PE", 25450, 49.75, 13.25),
        ("BUY", "PE", 25350, 17.65, 0.15),
    ]
    legs = []
    configured_legs = []
    for index, (action, option_type, strike, entry_price, current_price) in enumerate(leg_defs, 1):
        instrument_key = f"NSE_FO|contract-{index}"
        legs.append({
            "leg_id": index,
            "segment": "Option",
            "action": action,
            "option_type": option_type,
            "strike": strike,
            "lots": 1,
            "lot_size": 65,
            "qty": 65,
            "instrument_key": instrument_key,
            "entry_premium": entry_price,
            "entry_market_price": entry_price,
            "entry_market_price_provenance": "ACTUAL_UPSTOX_QUOTE",
            "entry_market_quote_timestamp": entry_stamp.isoformat(),
            "entry_fill_price": entry_price,
            "entry_timestamp": int(entry_stamp.timestamp()),
            "current_premium": current_price,
        })
        configured_legs.append({
            "leg_id": index,
            "action": action,
            "option_type": option_type,
            "strike_selection": "ATM",
            "lots": 1,
        })
    snapshot = {
        "case_id": 1,
        "case_name": "Market Open Condor Entry",
        "entry_time": entry_stamp.strftime("%d %b %Y %H:%M"),
        "entry_timestamp": int(entry_stamp.timestamp()),
        "entry_price": 25444.25,
        "premium_entry_price": -16.9,
        "premium_quantity": 260,
        "legs": legs,
    }
    strategy_config = {
        "strategy_type": "intraday",
        "trading_window": {"start_time": "11:30", "end_time": "15:14"},
        "risk_management": {
            "max_transactions_per_day": 1,
            "transaction_sl_pct": 25,
            "transaction_tp_pct": 50,
        },
        "cases": [{
            "case_id": 1,
            "name": "Market Open Condor Entry",
            "entry_when": [],
            "exit_when": [{
                "lhs": "Time",
                "op": ">=",
                "rhs_value": "15:14",
            }],
            "legs": configured_legs,
        }],
    }
    runtime = {
        "daily_pnl_date": "2026-11-17",
        "daily_pnl": 0.0,
    }
    state, error = _rebuild_quote_backed_engine_state(
        snapshot,
        strategy_config,
        runtime,
        bars,
    )
    assert error is None
    assert state is not None
    assert state["entry_index"] == 1
    assert state["legs"][0]["entry_market_price_provenance"] == "ACTUAL_UPSTOX_QUOTE"
    assert state["legs"][0]["entry_fill"]["market_price"] == 13.95
    assert (
        state["legs"][0]["entry_fill"]["market_price_provenance"]
        == "ACTUAL_UPSTOX_QUOTE"
    )

    engine_config = {
        **strategy_config,
        "instrument": "NIFTY 50",
        "capital": 100_000,
        "_live_mode": True,
        "slippage": 0,
    }
    option_quotes = {
        leg["instrument_key"]: {
            "ltp": leg["current_premium"],
            "received_at": exit_stamp.isoformat(),
        }
        for leg in legs
    }
    result = asyncio.run(
        AlgoverseEngine(engine_config).run(
            bars,
            live_position_state=state,
            live_option_quotes=option_quotes,
            live_evaluation_time=exit_stamp,
        )
    )

    assert len(result["trades"]) == 1
    assert result["trades"][0]["price_provenance"] == "ACTUAL_UPSTOX_QUOTE"
    assert result["trades"][0]["exit_reason"] == "Case Exit Rules Met"


def test_legacy_theoretical_position_is_not_rebuilt_for_quote_exit():
    snapshot = {
        "case_id": 1,
        "entry_timestamp": int(
            pd.Timestamp("2026-11-17 09:15", tz="Asia/Kolkata").timestamp()
        ),
        "entry_price": 100.0,
        "legs": [{
            "leg_id": 1,
            "segment": "Option",
            "action": "BUY",
            "instrument_key": "NSE_FO|contract-1",
            "entry_market_price": 100.0,
            "entry_market_price_provenance": "THEORETICAL",
            "entry_market_quote_timestamp": None,
            "entry_fill_price": 100.0,
            "qty": 1,
        }],
    }
    strategy_config = {
        "cases": [{"case_id": 1, "legs": [{"leg_id": 1}]}],
    }
    bars = pd.DataFrame(
        [
            {"open": 100, "high": 100, "low": 100, "close": 100, "volume": 1},
            {"open": 100, "high": 100, "low": 100, "close": 100, "volume": 1},
        ],
        index=pd.DatetimeIndex([
            pd.Timestamp("2026-11-17 09:10", tz="Asia/Kolkata"),
            pd.Timestamp("2026-11-17 09:15", tz="Asia/Kolkata"),
        ]),
    )

    state, error = _rebuild_quote_backed_engine_state(
        snapshot,
        strategy_config,
        {},
        bars,
    )

    assert state is None
    assert "actual quote-backed" in error


def test_paper_order_leg_fills_keep_individual_contract_execution_details():
    order = PaperOrder(id=12)
    legs = [
        {
            "leg_id": 1,
            "segment": "Option",
            "action": "Buy",
            "option_type": "CE",
            "strike": 25400,
            "instrument_key": "NSE_FO|contract-1",
            "qty": 65,
            "entry_market_price": 100.0,
            "entry_market_price_provenance": "THEORETICAL",
            "entry_fill_price": 100.05,
            "entry_fill_price_provenance": "CONFIGURED_MODEL",
        },
        {
            "leg_id": 2,
            "segment": "Option",
            "action": "Sell",
            "option_type": "PE",
            "strike": 25200,
            "instrument_key": "NSE_FO|contract-2",
            "qty": 65,
            "entry_market_price": 80.0,
            "entry_market_price_provenance": "THEORETICAL",
            "entry_fill_price": 79.96,
            "entry_fill_price_provenance": "CONFIGURED_MODEL",
        },
    ]
    filled_at = pd.Timestamp("2026-11-17 10:00", tz="Asia/Kolkata").to_pydatetime()

    fills = _paper_order_leg_fills(order, legs, filled_at)

    assert len(fills) == 2
    assert [(fill.fill_quantity, fill.fill_price) for fill in fills] == [
        (65.0, 100.05),
        (65.0, 79.96),
    ]
    assert '"instrument_key":"NSE_FO|contract-1"' in fills[0].notes
    assert '"fill_price_provenance":"CONFIGURED_MODEL"' in fills[0].notes


def test_algoverse_paper_trade_persistence_skips_modeled_option_replays():
    async def verify():
        runtime = StrategyRuntimeService()
        db = SimpleNamespace(
            scalar=AsyncMock(return_value=None),
            add=Mock(),
            flush=AsyncMock(),
        )
        strategy = SimpleNamespace(
            id=8,
            config_json={"source": "algoverse", "mode": "paper"},
        )
        instance = SimpleNamespace(id=8)
        instrument = SimpleNamespace(id=1)
        legs = [{
            "segment": "Option",
            "entry_market_price_provenance": "ACTUAL_UPSTOX_QUOTE",
            "exit_market_price_provenance": "ACTUAL_UPSTOX_QUOTE",
        }]
        actual_trade = {
            "entry_time": datetime(2026, 11, 17, 11, 30, tzinfo=timezone.utc),
            "exit_time": datetime(2026, 11, 17, 15, 28, tzinfo=timezone.utc),
            "entry_price": 100.0,
            "exit_price": 110.0,
            "pnl": 10.0,
            "price_provenance": "ACTUAL_UPSTOX_QUOTE",
            "legs": deepcopy(legs),
        }
        modeled_trade = {
            **actual_trade,
            "price_provenance": "THEORETICAL",
            "legs": [{
                **legs[0],
                "entry_market_price_provenance": "THEORETICAL",
                "exit_market_price_provenance": "THEORETICAL",
            }],
        }

        created = await runtime._persist_paper_trades(
            db,
            strategy,
            instance,
            instrument,
            [actual_trade, modeled_trade],
        )

        assert len(created) == 1
        assert created[0]["price_provenance"] == "ACTUAL_UPSTOX_QUOTE"
        assert db.add.call_count == 1
        db.flush.assert_awaited_once()

    asyncio.run(verify())


def test_modeled_option_replay_is_excluded_from_realized_paper_stats():
    actual = SimpleNamespace(
        entry_indicators=[{
            "segment": "Option",
            "entry_market_price_provenance": "ACTUAL_UPSTOX_QUOTE",
            "exit_market_price_provenance": "ACTUAL_UPSTOX_QUOTE",
        }],
        exit_indicators={"price_provenance": "ACTUAL_UPSTOX_QUOTE"},
        net_pnl=91.98,
    )
    modeled = SimpleNamespace(
        entry_indicators=[{
            "segment": "Option",
            "entry_market_price_provenance": "THEORETICAL",
            "exit_market_price_provenance": "THEORETICAL",
        }],
        exit_indicators={"price_provenance": "THEORETICAL"},
        net_pnl=-2098.19,
    )

    assert _paper_trade_counts_toward_realized(actual)
    assert not _paper_trade_counts_toward_realized(modeled)
    assert _quote_backed_paper_stats([actual, modeled]) == (91.98, 1, 1)


def test_quote_backed_legacy_trade_replaces_stale_nested_theoretical_entry_fill():
    trade = SimpleNamespace(
        entry_indicators=[{
            "segment": "Option",
            "action": "Buy",
            "entry_timestamp": 1_794_895_200,
            "entry_time": "17 Nov 2026 11:30",
            "entry_market_price": 13.95,
            "entry_market_price_provenance": "ACTUAL_UPSTOX_QUOTE",
            "entry_market_quote_timestamp": "2026-11-17T06:05:24+00:00",
            "entry_fill_price": 13.96,
            "entry_fill_price_provenance": "CONFIGURED_MODEL",
            "entry_fill": {
                "market_price": 83.50,
                "market_price_provenance": "THEORETICAL",
            },
        }]
    )

    assert _normalize_quote_backed_entry_fills(trade)
    fill = trade.entry_indicators[0]["entry_fill"]
    assert fill["market_price"] == 13.95
    assert fill["market_price_provenance"] == "ACTUAL_UPSTOX_QUOTE"
    assert fill["fill_price"] == 13.96
    assert fill["fill_price_provenance"] == "CONFIGURED_MODEL"


def test_algoverse_paper_entry_waits_for_live_option_quotes_and_never_uses_theoretical_prices():
    async def verify():
        runtime = StrategyRuntimeService()
        service_runtime = {}
        position = {
            "case_id": 1,
            "entry_time": "17 Nov 2026 10:00",
            "entry_timestamp": 1_794_899_000,
            "side": "LONG",
            "legs": [
                {
                    "leg_id": 1,
                    "segment": "Option",
                    "action": "Buy",
                    "option_type": "CE",
                    "strike": 25400,
                    "lots": 1,
                    "qty": 65,
                },
                {
                    "leg_id": 2,
                    "segment": "Option",
                    "action": "Sell",
                    "option_type": "PE",
                    "strike": 25200,
                    "lots": 1,
                    "qty": 65,
                },
            ],
        }
        position["engine_state"] = {
            "legs": deepcopy(position["legs"]),
            "all_legs": deepcopy(position["legs"]),
        }
        config = {
            "source": "algoverse",
            "strategy_config": {
                "slippage": 0.05,
                "cases": [{
                    "case_id": 1,
                    "legs": [
                        {"leg_id": 1, "expiry": "NEAREST_EXPIRY", "lots": 1},
                        {"leg_id": 2, "expiry": "NEAREST_EXPIRY", "lots": 1},
                    ],
                }],
            },
        }
        expiry = (date.today() + timedelta(days=3)).isoformat()
        contracts = [
            {
                "expiry": expiry,
                "weekly": True,
                "instrument_type": "CE",
                "strike_price": 25400,
                "instrument_key": "NSE_FO|contract-1",
                "trading_symbol": "NIFTY-CE",
                "lot_size": 65,
            },
            {
                "expiry": expiry,
                "weekly": True,
                "instrument_type": "PE",
                "strike_price": 25200,
                "instrument_key": "NSE_FO|contract-2",
                "trading_symbol": "NIFTY-PE",
                "lot_size": 65,
            },
        ]
        instance = SimpleNamespace(current_position="FLAT")
        with patch(
            "backend.app.execution.strategy_runtime.get_option_contracts",
            new_callable=AsyncMock,
            return_value=contracts,
        ) as get_contracts:
            waiting, error = await runtime._prepare_algoverse_option_position(
                7, "NIFTY 50", config, position, service_runtime, instance
            )
            assert waiting is None
            assert "no theoretical-price fallback" in error
            assert service_runtime["pending_option_position"]["legs"][0]["instrument_key"] == "NSE_FO|contract-1"

            await runtime_module.upstox_market_feed._cache_quote_update({
                "instrument_key": "NSE_FO|contract-1",
                "ltp": 100.0,
            })
            await runtime_module.upstox_market_feed._cache_quote_update({
                "instrument_key": "NSE_FO|contract-2",
                "ltp": 80.0,
            })
            ready, error = await runtime._prepare_algoverse_option_position(
                7, "NIFTY 50", config, position, service_runtime, instance
            )

        assert error is None
        assert ready["pricing_source"] == "Actual Upstox option quotes"
        assert ready["legs"][0]["entry_market_price"] == 100.0
        assert ready["legs"][0]["entry_market_price_provenance"] == "ACTUAL_UPSTOX_QUOTE"
        assert ready["legs"][0]["entry_fill_price"] == 100.05
        assert ready["legs"][1]["entry_market_price"] == 80.0
        assert ready["legs"][1]["entry_fill_price"] == 79.96
        assert ready["premium_entry_price"] == 10.0
        assert (
            ready["engine_state"]["legs"][0]["entry_market_price_provenance"]
            == "ACTUAL_UPSTOX_QUOTE"
        )
        get_contracts.assert_awaited_once_with("NIFTY 50")

    import backend.app.execution.strategy_runtime as runtime_module

    asyncio.run(verify())


def test_prepare_algoverse_same_entry_preserves_persisted_contract_keys():
    async def verify():
        runtime = StrategyRuntimeService()
        raw_engine_position = {
            "case_id": 1,
            "entry_time": "25 Nov 2026 11:37",
            "entry_timestamp": 1795586820,
            "side": "LONG",
            "legs": [{
                "leg_id": 1,
                "segment": "Option",
                "action": "Buy",
                "option_type": "CE",
                "strike": 25900.0,
                "lots": 1,
                "qty": 50,
                "entry_premium": 107.98,
            }],
            "engine_state": {
                "peak_pnl": 250.0,
                "legs": [{
                    "leg_id": 1,
                    "segment": "Option",
                    "action": "Buy",
                    "option_type": "CE",
                    "strike": 25900.0,
                    "lots": 1,
                    "qty": 50,
                    "entry_premium": 107.98,
                }],
            },
        }
        persisted_snapshot = {
            "case_id": 1,
            "entry_time": "25 Nov 2026 11:37",
            "entry_timestamp": 1795586820,
            "side": "LONG",
            "premium_entry_price": 280.0,
            "legs": [{
                "leg_id": 1,
                "segment": "Option",
                "action": "Buy",
                "option_type": "CE",
                "strike": 25900.0,
                "lots": 1,
                "lot_size": 65,
                "qty": 65,
                "instrument_key": "NSE_FO|47855",
                "trading_symbol": "NIFTY 25900 CE 01 DEC 26",
                "expiry": "2026-12-01",
                "entry_premium": 280.0,
                "entry_market_price": 280.0,
                "entry_market_price_provenance": "ACTUAL_UPSTOX_QUOTE",
                "entry_fill_price": 280.35,
            }],
            "engine_state": {
                "peak_pnl": 0.0,
                "legs": [{
                    "leg_id": 1,
                    "instrument_key": "NSE_FO|47855",
                    "qty": 65,
                    "entry_market_price": 280.0,
                    "entry_market_price_provenance": "ACTUAL_UPSTOX_QUOTE",
                    "entry_fill_price": 280.35,
                }],
            },
        }
        service_runtime = {"paper_position_snapshot": persisted_snapshot}
        config = {
            "symbol": "NIFTY 50",
            "timeframe": "1m",
            "strategy_config": {"slippage": 0.05, "cases": [{"case_id": 1, "legs": [{"leg_id": 1}]}]},
        }
        instance = SimpleNamespace(current_position="LONG")
        await runtime_module.upstox_market_feed._cache_quote_update({
            "instrument_key": "NSE_FO|47855",
            "ltp": 295.0,
        })
        prepared, error = await runtime._prepare_algoverse_option_position(
            20, "NIFTY 50", config, raw_engine_position, service_runtime, instance
        )
        assert error is None
        assert prepared["legs"][0]["instrument_key"] == "NSE_FO|47855"
        assert prepared["legs"][0]["qty"] == 65
        assert prepared["legs"][0]["entry_fill_price"] == 280.35
        assert prepared["legs"][0]["current_premium"] == 295.0
        assert prepared["engine_state"]["peak_pnl"] == 250.0
        assert prepared["engine_state"]["legs"][0]["instrument_key"] == "NSE_FO|47855"

    import backend.app.execution.strategy_runtime as runtime_module

    asyncio.run(verify())
