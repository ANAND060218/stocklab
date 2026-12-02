"""Runs deployed strategies on completed Upstox candles and publishes live state."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import time
import uuid
from collections import defaultdict
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
from sqlalchemy import func, select

from algoverse_unified_engine import AlgoverseEngine, condition_uses_volume_data
from backend.app.core.config import settings
from backend.app.core.db import AsyncSessionLocal
from backend.app.core.events import EventType, event_bus
from backend.app.core.performance import performance_metrics
from backend.app.core.websocket import ws_manager
from backend.app.core.workers import WorkPriority, run_cpu_task
from backend.app.execution.upstox_orders import (
    UpstoxOrderError,
    get_order_status,
    place_market_order,
)
from backend.app.execution.broker_execution_service import (
    BrokerExecutionService,
    BrokerOrderIntent,
    BrokerExecutionError,
)
from backend.app.market_data.providers import UpstoxProvider
from backend.app.market_data.upstox_feed import upstox_market_feed
from backend.app.market_data.live_candles import (
    is_market_session_open,
    keep_completed_candles,
)
from backend.app.market_data.upstox_derivatives import (
    INDEX_SYMBOLS,
    HistoricalMarketDataError,
    UpstoxDerivativesData,
    attach_index_futures_candles,
)
from backend.app.market_data.upstox_options import (
    UpstoxOptionsError,
    get_option_contracts,
)
from backend.app.market_data.upstox_history import (
    get_historical_candles,
    get_intraday_candles,
)
from backend.app.models import (
    BrokerOrder,
    BrokerTrade,
    Candle,
    DataSourceEnum,
    ExchangeEnum,
    ExitReasonEnum,
    Instrument,
    InstrumentTypeEnum,
    OrderSideEnum,
    OrderStatusEnum,
    OrderTypeEnum,
    PaperOrder,
    PaperOrderFill,
    PaperPosition,
    PaperTrade,
    PositionStatusEnum,
    SignalTypeEnum,
    StrategyConfig,
    StrategyInstance,
    StrategySignal,
    StrategyStatusEnum,
    TimeframeEnum,
    MultiLegExecutionPolicyEnum,
)
from pine_strategy_engine import PineBacktester
from backend.app.execution.paper_execution import (
    LegOrderSpec,
    OrderCreationRequest,
    PaperExecutionService,
)
from backend.app.execution.paper_pricing import MarketQuote
from backend.app.risk import ChargeCalculator

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")

TIMEFRAME_DURATION = {
    "1m": timedelta(minutes=1),
    "3m": timedelta(minutes=3),
    "5m": timedelta(minutes=5),
    "10m": timedelta(minutes=10),
    "15m": timedelta(minutes=15),
    "30m": timedelta(minutes=30),
    "1h": timedelta(hours=1),
    "1d": timedelta(days=1),
}


def _read_price(quote: dict[str, Any] | None) -> tuple[float, str | None]:
    if not quote or quote.get("status") != "success":
        raise RuntimeError("Upstox did not return a successful live quote.")
    for value in (quote.get("data") or {}).values():
        if not isinstance(value, dict):
            continue
        try:
            price = float(value.get("last_price", 0))
        except (TypeError, ValueError):
            continue
        if math.isfinite(price) and price > 0:
            return price, value.get("timestamp")
    raise RuntimeError("Upstox live quote did not contain a valid last price.")


def _complete_candles(frame: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    try:
        return keep_completed_candles(frame, timeframe)
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc


def _gate_paper_result_for_market_hours(
    strategy_result: dict[str, Any],
    existing_position: dict[str, Any] | None,
    as_of: datetime,
) -> tuple[dict[str, Any], bool]:
    if is_market_session_open(as_of):
        return strategy_result, False
    return {
        **strategy_result,
        "trades": [],
        "open_position": existing_position,
    }, True


def _merge_candle_frames(historical: pd.DataFrame, intraday: pd.DataFrame) -> pd.DataFrame:
    if historical.empty:
        return intraday.sort_index()
    if intraday.empty:
        return historical.sort_index()
    return (
        pd.concat([historical, intraday])
        .loc[lambda frame: ~frame.index.duplicated(keep="last")]
        .sort_index()
    )


def _aware_ist(value: Any) -> datetime:
    stamp = pd.Timestamp(value)
    stamp = stamp.tz_localize(IST) if stamp.tzinfo is None else stamp.tz_convert(IST)
    return stamp.to_pydatetime()


def _aware_utc(value: Any) -> datetime:
    """Convert any timestamp value to a UTC-aware datetime.

    If the input has no timezone info it is assumed to be UTC.
    If it carries a timezone, it is converted to UTC.
    This ensures consistent UTC storage in the database so that the
    API serialiser (_ist_iso) can apply a single IST conversion.
    """
    stamp = pd.Timestamp(value)
    stamp = stamp.tz_localize(timezone.utc) if stamp.tzinfo is None else stamp.tz_convert(timezone.utc)
    return stamp.to_pydatetime()


def _exit_reason(value: str | None) -> ExitReasonEnum:
    text = (value or "").lower()
    if "manual" in text:
        return ExitReasonEnum.MANUAL
    if "stop" in text or "trail" in text:
        return ExitReasonEnum.STOP_LOSS
    if "target" in text or "profit" in text:
        return ExitReasonEnum.TAKE_PROFIT
    if "intraday" in text or "square" in text or "time" in text:
        return ExitReasonEnum.TIME_EXIT
    return ExitReasonEnum.SIGNAL


def _trade_time(trade: dict[str, Any], key: str) -> datetime:
    """Return a UTC-aware datetime for a trade timestamp field.

    All trade times must be stored as UTC so that the API serialiser
    ``_ist_iso`` can apply a single, consistent IST conversion.
    """
    if key == "exit_time" and trade.get("exit_timestamp"):
        return datetime.fromtimestamp(int(trade["exit_timestamp"]), timezone.utc)
    value = trade.get(key)
    if isinstance(value, str):
        try:
            local_time = datetime.strptime(value, "%d %b %Y %H:%M")
        except ValueError:
            pass
        else:
            return local_time.replace(tzinfo=IST).astimezone(timezone.utc)
    if isinstance(value, pd.Timestamp):
        dt = value.to_pydatetime()
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    return _aware_utc(value)


def _close_price_for_trade(trade: dict[str, Any]) -> tuple[float, float, float]:
    entry_price = float(trade.get("entry_price") or trade.get("entry_spot") or 0)
    exit_price = float(trade.get("exit_price") or 0)
    pnl = float(trade.get("pnl", trade.get("profit", 0)) or 0)
    return entry_price, exit_price, pnl


def _select_live_option_expiry(
    selection: Any,
    contracts: list[dict[str, Any]],
    trade_date: date,
) -> date:
    value = str(selection or "Current Week").strip()
    normalized = value.replace("_", " ").lower()
    aliases = {
        "nearest": "nearest_expiry",
        "nearest expiry": "nearest_expiry",
        "current week": "current_week",
        "next week": "next_week",
        "monthly": "monthly",
        "current month": "monthly",
        "next month": "next_month",
        "next monthly": "next_month",
    }
    if normalized.upper().startswith("EXACT EXPIRY:"):
        try:
            requested = date.fromisoformat(value.split(":", 1)[1])
        except ValueError as exc:
            raise UpstoxOptionsError(
                f"Invalid exact option expiry selection: {value}."
            ) from exc
        if not any(
            str(contract.get("expiry")) == requested.isoformat()
            for contract in contracts
        ):
            raise UpstoxOptionsError(
                f"Exact option expiry {requested} is not listed by Upstox."
            )
        return requested

    selection_key = aliases.get(normalized)
    if selection_key is None:
        raise UpstoxOptionsError(
            f"Unsupported live option expiry selection: {value}."
        )
    grouped: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for contract in contracts:
        try:
            expiry = date.fromisoformat(str(contract.get("expiry")))
        except ValueError:
            continue
        if expiry >= trade_date:
            grouped[expiry].append(contract)
    available = sorted(grouped)
    if not available:
        raise UpstoxOptionsError(
            f"Upstox returned no option expiry on or after {trade_date}."
        )
    if selection_key == "nearest_expiry":
        return available[0]

    if selection_key in {"current_week", "next_week"}:
        eligible = [
            expiry
            for expiry in available
            if (expiry - trade_date).days <= (21 if selection_key == "next_week" else 14)
            and all(
                contract.get("weekly") is not None
                for contract in grouped[expiry]
            )
            and any(contract.get("weekly") is True for contract in grouped[expiry])
        ]
    else:
        eligible = [
            expiry
            for expiry in available
            if (expiry - trade_date).days <= (90 if selection_key == "next_month" else 45)
            and any(contract.get("weekly") is False for contract in grouped[expiry])
        ]
    wanted_index = 1 if selection_key in {"next_week", "next_month"} else 0
    if len(eligible) <= wanted_index:
        raise UpstoxOptionsError(
            f"Upstox returned no eligible {selection_key.replace('_', ' ')} expiry."
        )
    return eligible[wanted_index]


def _fresh_option_quote(
    quote: dict[str, Any] | None,
    now: datetime | None = None,
    max_age_seconds: int = 30,
) -> dict[str, Any] | None:
    if not quote:
        return None
    try:
        price = float(quote.get("ltp"))
        received_at = datetime.fromisoformat(
            str(quote.get("received_at")).replace("Z", "+00:00")
        )
    except (TypeError, ValueError):
        return None
    if not math.isfinite(price) or price <= 0:
        return None
    if received_at.tzinfo is None:
        received_at = received_at.replace(tzinfo=timezone.utc)
    age = ((now or datetime.now(timezone.utc)) - received_at.astimezone(timezone.utc)).total_seconds()
    if age < -5 or age > max_age_seconds:
        return None
    return {**quote, "ltp": price}


def _resolve_live_option_legs(
    position: dict[str, Any],
    strategy_config: dict[str, Any],
    contracts: list[dict[str, Any]],
) -> dict[str, Any]:
    result = deepcopy(position)
    case_id = str(result.get("case_id", ""))
    cases = strategy_config.get("cases") or []
    case = next(
        (
            item
            for index, item in enumerate(cases)
            if str(item.get("case_id", index + 1)) == case_id
        ),
        None,
    )
    if case is None:
        raise UpstoxOptionsError(
            f"Live option quote blocked: strategy case {case_id or 'unknown'} was not found."
        )
    configured_legs = case.get("legs") or []
    resolved_legs = []
    for index, leg in enumerate(result.get("legs") or []):
        leg_id = str(leg.get("leg_id", index + 1))
        definition = next(
            (
                item
                for item_index, item in enumerate(configured_legs)
                if str(item.get("leg_id", item_index + 1)) == leg_id
            ),
            None,
        )
        if definition is None:
            raise UpstoxOptionsError(
                f"Live option quote blocked: configured leg {leg_id} was not found."
            )
        if str(leg.get("segment", "")).lower() != "option":
            raise UpstoxOptionsError(
                "Live option quotes are currently supported only for option legs."
            )
        expiry = _select_live_option_expiry(
            definition.get("expiry"),
            contracts,
            datetime.now(IST).date(),
        )
        option_type = str(leg.get("option_type") or "").upper()
        try:
            strike = float(leg.get("strike"))
        except (TypeError, ValueError) as exc:
            raise UpstoxOptionsError(
                f"Live option quote blocked: leg {leg_id} has no resolved strike."
            ) from exc
        matches = [
            item
            for item in contracts
            if str(item.get("expiry")) == expiry.isoformat()
            and str(item.get("instrument_type") or "").upper() == option_type
            and math.isclose(
                float(item.get("strike_price") or 0),
                strike,
                abs_tol=0.01,
            )
        ]
        if len(matches) != 1:
            raise UpstoxOptionsError(
                f"Live option quote blocked: Upstox returned {len(matches)} contracts "
                f"for {expiry} {strike:g} {option_type}."
            )
        contract = matches[0]
        instrument_key = str(contract.get("instrument_key") or "")
        if not instrument_key.startswith(("NSE_FO|", "BSE_FO|")):
            raise UpstoxOptionsError(
                f"Live option quote blocked: invalid instrument key for leg {leg_id}."
            )
        lot_size = int(contract.get("lot_size") or leg.get("lot_size") or 0)
        lots = int(leg.get("lots") or definition.get("lots") or 1)
        if lot_size <= 0 or lots <= 0:
            raise UpstoxOptionsError(
                f"Live option quote blocked: invalid lot size for leg {leg_id}."
            )
        leg.update({
            "instrument_key": instrument_key,
            "expiry": expiry.isoformat(),
            "trading_symbol": str(contract.get("trading_symbol") or ""),
            "lot_size": lot_size,
            "qty": lots * lot_size,
        })
        resolved_legs.append(leg)
    result["legs"] = resolved_legs
    return result


def _reset_daily_pnl(runtime: dict[str, Any], now: datetime | None = None) -> None:
    today = (now or datetime.now(IST)).astimezone(IST).date().isoformat()
    if runtime.get("daily_pnl_date") != today:
        runtime["daily_pnl_date"] = today
        runtime["daily_pnl"] = 0.0
        runtime["daily_trans_count"] = 0


def _close_runtime_window(runtime: dict[str, Any], now: datetime) -> None:
    windows = list(runtime.get("trading_windows") or [])
    if windows and windows[-1].get("end") is None:
        windows[-1] = {**windows[-1], "end": now.isoformat()}
    runtime["trading_windows"] = windows


def _strategy_version(config: dict[str, Any]) -> str:
    stable = {
        key: config.get(key)
        for key in (
            "source",
            "mode",
            "strategy",
            "symbol",
            "timeframe",
            "capital",
            "backtest_execution",
            "parameters",
            "strategy_config",
        )
    }
    encoded = json.dumps(stable, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


def _rebuild_quote_backed_engine_state(
    position: dict[str, Any],
    strategy_config: dict[str, Any],
    runtime: dict[str, Any],
    bars: pd.DataFrame,
) -> tuple[dict[str, Any] | None, str | None]:
    legs = position.get("legs")
    if not isinstance(legs, list) or not legs:
        return None, "Saved paper position has no option legs to resume."
    if position.get("partial_exits"):
        return None, (
            "Saved paper position has partial exits but no engine state; "
            "automatic reconstruction is unsafe."
        )

    case_id = str(position.get("case_id", ""))
    cases = strategy_config.get("cases") or []
    case = next(
        (
            item
            for index, item in enumerate(cases)
            if str(item.get("case_id", index + 1)) == case_id
        ),
        None,
    )
    if case is None:
        return None, f"Saved paper position references missing strategy case {case_id or 'unknown'}."
    configured_legs = case.get("legs") or []
    if len(legs) != len(configured_legs):
        return None, (
            "Saved paper position leg count does not match its strategy case; "
            "automatic reconstruction is unsafe."
        )

    try:
        entry_timestamp = int(position["entry_timestamp"])
        entry_stamp = pd.Timestamp(entry_timestamp, unit="s", tz="UTC").tz_convert(IST)
    except (KeyError, TypeError, ValueError, OverflowError):
        return None, "Saved paper position has no valid entry timestamp."
    if bars.empty:
        return None, "Completed candles are unavailable to reconstruct the position entry index."
    entry_index = int(bars.index.get_indexer([entry_stamp], method="pad")[0])
    if entry_index < 1:
        return None, "Saved position entry is outside the available completed-candle history."

    normalized_legs = []
    for index, leg in enumerate(legs):
        leg_id = str(leg.get("leg_id", index + 1))
        definition = next(
            (
                item
                for configured_index, item in enumerate(configured_legs)
                if str(item.get("leg_id", configured_index + 1)) == leg_id
            ),
            None,
        )
        if definition is None:
            return None, f"Saved paper position leg {leg_id} is not in its strategy case."
        instrument_key = str(leg.get("instrument_key") or "")
        action = str(leg.get("action") or "").upper()
        if (
            str(leg.get("segment", "")).lower() != "option"
            or action not in {"BUY", "SELL"}
            or str(leg.get("entry_market_price_provenance") or "")
            != "ACTUAL_UPSTOX_QUOTE"
            or not instrument_key.startswith(("NSE_FO|", "BSE_FO|"))
        ):
            return None, (
                "Saved paper position is missing actual quote-backed option entry "
                "provenance or a valid contract key."
            )
        try:
            market_price = float(leg["entry_market_price"])
            fill_price = float(leg["entry_fill_price"])
            quantity = float(leg["qty"])
            leg_entry_timestamp = int(
                leg.get("entry_timestamp") or entry_timestamp
            )
            quote_timestamp = datetime.fromisoformat(
                str(leg["entry_market_quote_timestamp"]).replace("Z", "+00:00")
            )
        except (KeyError, TypeError, ValueError, OverflowError):
            return None, f"Saved paper position leg {leg_id} has incomplete fill details."
        if (
            not all(math.isfinite(value) for value in (market_price, fill_price, quantity))
            or market_price <= 0
            or fill_price <= 0
            or quantity <= 0
            or not quantity.is_integer()
            or leg_entry_timestamp != entry_timestamp
            or quote_timestamp.tzinfo is None
        ):
            return None, f"Saved paper position leg {leg_id} has invalid fill details."
        normalized_leg = deepcopy(leg)
        normalized_leg["qty"] = int(quantity)
        normalized_leg["entry_premium"] = market_price
        normalized_leg["entry_timestamp"] = entry_timestamp
        normalized_leg["entry_time"] = position.get("entry_time") or entry_stamp.strftime(
            "%d %b %Y %H:%M"
        )
        normalized_leg["entry_fill"] = {
            "timestamp": leg_entry_timestamp,
            "time": normalized_leg["entry_time"],
            "side": action,
            "market_price": round(market_price, 2),
            "market_price_provenance": "ACTUAL_UPSTOX_QUOTE",
            "market_quote_timestamp": quote_timestamp.isoformat(),
            "fill_price": round(fill_price, 2),
            "fill_price_provenance": leg.get(
                "entry_fill_price_provenance",
                "ACTUAL_UPSTOX_QUOTE" if math.isclose(fill_price, market_price) else "CONFIGURED_MODEL",
            ),
        }
        normalized_legs.append(normalized_leg)

    risk_management = strategy_config.get("risk_management") or {}
    signed_entry_value = sum(
        float(leg["entry_market_price"])
        * int(leg["qty"])
        * (1 if str(leg.get("action") or "BUY").upper() == "BUY" else -1)
        for leg in normalized_legs
    )
    total_cost = sum(
        abs(float(leg["entry_market_price"]) * int(leg["qty"]))
        for leg in normalized_legs
    )
    today = datetime.now(IST).date().isoformat()
    try:
        daily_pnl = (
            float(runtime.get("daily_pnl") or 0)
            if runtime.get("daily_pnl_date") == today
            else 0.0
        )
        entry_spot = float(
            position.get("entry_price") or position.get("current_price") or 0
        )
        premium_entry_price = float(
            position.get("premium_entry_price")
            if position.get("premium_entry_price") is not None
            else signed_entry_value / sum(int(leg["qty"]) for leg in normalized_legs)
        )
    except (TypeError, ValueError, ZeroDivisionError):
        return None, "Saved paper position contains invalid pricing or daily P&L values."
    if not math.isfinite(daily_pnl):
        return None, "Saved daily P&L is invalid; automatic position reconstruction is unsafe."

    state = {
        "case_id": position["case_id"],
        "case_name": position.get("case_name") or case.get("name", f"Case {case_id}"),
        "entry_time": position.get("entry_time") or entry_stamp.strftime("%d %b %Y %H:%M"),
        "entry_timestamp": entry_timestamp,
        "entry_index": entry_index,
        "entry_spot": entry_spot,
        "legs": normalized_legs,
        "all_legs": deepcopy(normalized_legs),
        "total_cost": total_cost,
        "initial_total_cost": total_cost,
        "capital_required": float(position.get("capital_required") or 0),
        "entry_charges": 0.0,
        "charge_basis_labels": [],
        "margin_requirement": position.get("margin_requirement") or {},
        "sl_pct": float(
            case.get("stop_loss_pct")
            or risk_management.get("transaction_sl_pct", 25.0)
        ),
        "tp_pct": float(
            case.get("take_profit_pct")
            or risk_management.get("transaction_tp_pct", 50.0)
        ),
        "exit_when": deepcopy(case.get("exit_when") or []),
        "peak_pnl": max(0.0, float(position.get("unrealized_pnl") or 0)),
        "day_of_week": entry_stamp.strftime("%A"),
        "year": str(entry_stamp.year),
        "month": entry_stamp.strftime("%b"),
        "premium_entry_price": premium_entry_price,
        "premium_value": signed_entry_value,
        "premium_quantity": sum(int(leg["qty"]) for leg in normalized_legs),
        "daily_trans_count": max(
            int(runtime.get("daily_trans_count", 0) or 0),
            int(entry_stamp.astimezone(IST).date() == datetime.now(IST).date()),
        ),
        "daily_pnl": daily_pnl,
        "partial_exits": [],
        "realized_partial_pnl": 0.0,
        "realized_partial_gross": 0.0,
        "realized_partial_slippage": 0.0,
        "realized_partial_exit_charges": 0.0,
    }
    if state["entry_spot"] <= 0 or not math.isfinite(state["entry_spot"]):
        return None, "Saved paper position has no valid underlying entry price."
    return state, None


def _run_pine_strategy_worker(
    config: dict[str, Any], bars: pd.DataFrame
) -> dict[str, Any]:
    runtime = config.get("runtime") or {}
    parameters = dict(config.get("parameters") or {})
    parameters.pop("slippage_pct", None)
    backtester = PineBacktester(
        strategy_type=config["strategy"],
        execution_mode=config.get(
            "backtest_execution",
            config.get("execution_mode", "underlying"),
        ),
        initial_capital=float(config.get("capital", 100_000)),
        live_start_time=runtime.get("started_at"),
        live_windows=runtime.get("trading_windows") or [],
        live_timeframe=config.get("timeframe", "5m"),
        **parameters,
    )
    (
        trades,
        _equity,
        candles,
        markers,
        ema_fast,
        ema_slow,
        supertrend,
        vwap,
        rsi,
    ) = backtester.run(bars)
    indicator_values = {}
    for name, points in (
        ("ema_fast", ema_fast),
        ("ema_slow", ema_slow),
        ("supertrend", supertrend),
        ("vwap", vwap),
        ("rsi", rsi),
    ):
        if points:
            value = points[-1].get("value")
            if isinstance(value, (int, float)) and math.isfinite(float(value)):
                indicator_values[name] = float(value)
    return {
        "trades": trades,
        "open_position": backtester.open_position,
        "candles": candles[-500:],
        "markers": markers[-200:],
        "indicator_values": indicator_values,
    }


def _run_algoverse_strategy_worker(
    config: dict[str, Any],
    bars: pd.DataFrame,
    live_position_state: dict[str, Any] | None = None,
    live_option_quotes: dict[str, dict[str, Any]] | None = None,
    live_evaluation_time: datetime | None = None,
    initial_daily_pnl: float | None = None,
) -> dict[str, Any]:
    runtime = config.get("runtime") or {}
    algoverse_config = dict(config["strategy_config"])
    algoverse_config["_live_mode"] = True
    algoverse_config["_live_start_time"] = runtime.get("started_at")
    algoverse_config["_live_windows"] = runtime.get("trading_windows") or []
    algoverse_config["_live_daily_trans_count"] = int(
        runtime.get("daily_trans_count", 0) or 0
    )
    algoverse_config["_live_daily_pnl"] = float(runtime.get("daily_pnl", 0.0) or 0.0)
    algoverse_config["_live_last_exit_candle_time"] = runtime.get(
        "last_exit_candle_time"
    )
    manual_exit_blocked_date = runtime.get("manual_exit_blocked_date")
    algoverse_config["_live_manual_exit_blocked"] = bool(
        manual_exit_blocked_date
        and manual_exit_blocked_date == runtime.get("daily_pnl_date")
    )
    algoverse_config["pricing_mode"] = "theoretical"
    result = asyncio.run(
        AlgoverseEngine(algoverse_config).run(
            bars,
            live_position_state=live_position_state,
            live_option_quotes=live_option_quotes,
            live_evaluation_time=live_evaluation_time,
            initial_daily_pnl=initial_daily_pnl,
        )
    )
    return {
        "trades": result.get("trades", []),
        "open_position": result.get("open_position"),
        "candles": result.get("candles", []),
        "markers": result.get("markers", []),
        "indicator_values": result.get("indicator_values", {}),
    }


def _strategy_requires_index_volume(config: dict[str, Any]) -> bool:
    if config.get("source") != "algoverse":
        return bool((config.get("parameters") or {}).get("use_vwap", True))

    strategy_config = config.get("strategy_config") or {}

    def conditions_use_volume(node: Any) -> bool:
        if isinstance(node, list):
            return any(conditions_use_volume(item) for item in node)
        if not isinstance(node, dict):
            return False
        if condition_uses_volume_data(node):
            return True
        return any(
            conditions_use_volume(node.get(key))
            for key in ("conditions", "children", "entry_when", "exit_when")
        )

    return any(
        conditions_use_volume(case)
        for case in strategy_config.get("cases", [])
    )


def _is_live_quote_provenance(provenance: Any) -> bool:
    if not provenance:
        return False
    s = str(provenance).strip()
    return (
        s in {
            "ACTUAL_UPSTOX_QUOTE",
            "ACTUAL_BID_ASK",
            "ACTUAL_LTP_ESTIMATE",
            "Upstox Market Data Feed V3",
            "Upstox REST quote (WebSocket fallback)",
            "CONFIGURED_MODEL",
        }
        or "upstox" in s.lower()
        or s.startswith("ACTUAL_")
    )


def _is_actual_quote_backed_option_trade(
    price_provenance: str | None,
    legs: list[dict[str, Any]] | None,
) -> bool:
    option_legs = [
        leg for leg in legs or []
        if str(leg.get("segment") or "").lower() == "option"
    ]
    if not option_legs:
        return True
    return _is_live_quote_provenance(price_provenance) and all(
        _is_live_quote_provenance(leg.get("entry_market_price_provenance"))
        and _is_live_quote_provenance(leg.get("exit_market_price_provenance"))
        for leg in option_legs
    )


def _paper_trade_counts_toward_realized(trade: PaperTrade) -> bool:
    exit_indicators = getattr(trade, "exit_indicators", None) or {}
    if exit_indicators.get("realized_pnl_source") == "paper_execution":
        return False
    meta = getattr(trade, "meta", None) or {}
    if meta.get("algoverse_paper_execution"):
        entry_prov = meta.get("entry_pricing_provenance")
        exit_prov = getattr(trade, "price_provenance", None)
        return _is_live_quote_provenance(entry_prov) and _is_live_quote_provenance(exit_prov)
    if (
        not isinstance(trade.entry_indicators, list)
        and (
            getattr(trade, "parent_trade_id", None)
            or getattr(trade, "leg_id", None) is not None
        )
    ):
        return False
    return _is_actual_quote_backed_option_trade(
        (trade.exit_indicators or {}).get("price_provenance"),
        trade.entry_indicators if isinstance(trade.entry_indicators, list) else [],
    )


def _quote_backed_paper_stats(
    trades: list[PaperTrade],
) -> tuple[float, int, int]:
    realized_trades = [
        trade for trade in trades if _paper_trade_counts_toward_realized(trade)
    ]
    return (
        round(sum(float(trade.net_pnl or 0) for trade in realized_trades), 2),
        len(realized_trades),
        sum(1 for trade in realized_trades if float(trade.net_pnl or 0) > 0),
    )


def _normalize_quote_backed_entry_fills(trade: PaperTrade) -> bool:
    if not isinstance(trade.entry_indicators, list):
        return False
    legs = deepcopy(trade.entry_indicators)
    changed = False
    for leg in legs:
        if (
            str(leg.get("segment") or "").lower() != "option"
            or leg.get("entry_market_price_provenance") != "ACTUAL_UPSTOX_QUOTE"
        ):
            continue
        try:
            market_price = float(leg["entry_market_price"])
            fill_price = float(leg["entry_fill_price"])
        except (KeyError, TypeError, ValueError):
            logger.warning(
                "Skipping malformed entry-fill normalization for paper trade %s leg %s",
                trade.trade_id,
                leg.get("leg_id"),
            )
            continue
        if not math.isfinite(market_price) or not math.isfinite(fill_price):
            logger.warning(
                "Skipping non-finite entry-fill normalization for paper trade %s leg %s",
                trade.trade_id,
                leg.get("leg_id"),
            )
            continue
        expected_fill = {
            "timestamp": leg.get("entry_timestamp"),
            "time": leg.get("entry_time"),
            "side": str(leg.get("action") or "BUY").upper(),
            "market_price": round(market_price, 2),
            "market_price_provenance": "ACTUAL_UPSTOX_QUOTE",
            "market_quote_timestamp": leg.get("entry_market_quote_timestamp"),
            "fill_price": round(fill_price, 2),
            "fill_price_provenance": leg.get(
                "entry_fill_price_provenance",
                "ACTUAL_UPSTOX_QUOTE"
                if math.isclose(fill_price, market_price)
                else "CONFIGURED_MODEL",
            ),
        }
        if leg.get("entry_fill") != expected_fill:
            leg["entry_fill"] = expected_fill
            changed = True
    if changed:
        trade.entry_indicators = legs
    return changed


def _paper_order_leg_fills(
    order: PaperOrder,
    legs: list[dict[str, Any]],
    fill_timestamp: datetime,
) -> list[PaperOrderFill]:
    fills = []
    for index, leg in enumerate(legs):
        try:
            quantity = float(leg.get("qty") or 0)
            fill_price = float(
                leg.get("entry_fill_price")
                or leg.get("entry_market_price")
                or leg.get("entry_premium")
                or 0
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("Paper strategy leg has an invalid fill quantity or price.") from exc
        if (
            not math.isfinite(quantity)
            or quantity <= 0
            or not math.isfinite(fill_price)
            or fill_price <= 0
        ):
            raise ValueError("Paper strategy leg has an invalid fill quantity or price.")
        details = {
            "leg_index": index,
            "leg_id": leg.get("leg_id", index + 1),
            "segment": leg.get("segment"),
            "action": str(leg.get("action") or "BUY").upper(),
            "option_type": leg.get("option_type"),
            "strike": leg.get("strike"),
            "strike_selection": leg.get("strike_selection"),
            "instrument_key": leg.get("instrument_key"),
            "trading_symbol": leg.get("trading_symbol"),
            "expiry": leg.get("expiry"),
            "lots": leg.get("lots"),
            "lot_size": leg.get("lot_size"),
            "market_price": leg.get("entry_market_price", leg.get("entry_premium")),
            "market_price_provenance": leg.get("entry_market_price_provenance"),
            "market_quote_timestamp": leg.get("entry_market_quote_timestamp"),
            "fill_price_provenance": leg.get("entry_fill_price_provenance"),
        }
        fills.append(
            PaperOrderFill(
                order_id=order.id,
                fill_quantity=quantity,
                fill_price=fill_price,
                fill_timestamp=fill_timestamp,
                notes=json.dumps(details, separators=(",", ":"), default=str),
            )
        )
    return fills


def _algoverse_leg_identity(leg: dict[str, Any]) -> tuple[str, str] | None:
    leg_id = leg.get("leg_id")
    instrument_key = leg.get("instrument_key")
    if leg_id is None or not instrument_key:
        return None
    return str(leg_id), str(instrument_key)


def _algoverse_position_continues(
    open_position: dict[str, Any] | None,
    open_positions: list[PaperPosition],
    new_trades: list[dict[str, Any]],
) -> bool:
    if not open_position:
        return False
    remaining = {
        identity
        for leg in open_position.get("legs") or []
        if (identity := _algoverse_leg_identity(leg)) is not None
    }
    existing = {
        (str(position.leg_id), str(position.instrument_key or ""))
        for position in open_positions
        if position.leg_id is not None and position.instrument_key
    }
    if not remaining or not remaining.issubset(existing):
        return False
    entry_timestamp = open_position.get("entry_timestamp")
    existing_entry_timestamps = {
        str((position.meta or {}).get("engine_entry_timestamp"))
        for position in open_positions
        if (position.meta or {}).get("engine_entry_timestamp") is not None
    }
    if (
        entry_timestamp is not None
        and existing_entry_timestamps
        and str(entry_timestamp) not in existing_entry_timestamps
    ):
        return False
    if new_trades:
        return any(
            {
                identity
                for leg in trade.get("remaining_legs") or []
                if (identity := _algoverse_leg_identity(leg)) is not None
            }
            == remaining
            for trade in new_trades
        )
    return True


def _matching_algoverse_entry_order(
    orders: list[PaperOrder],
    leg: dict[str, Any],
) -> PaperOrder | None:
    identity = _algoverse_leg_identity(leg)
    quote_timestamp = leg.get("entry_market_quote_timestamp")
    if identity is None or not quote_timestamp:
        return None
    try:
        quote_time = _aware_utc(quote_timestamp)
    except (TypeError, ValueError):
        return None
    action = str(leg.get("action") or "BUY").upper()
    candidates = []
    for order in orders:
        if (
            str(order.leg_id) != identity[0]
            or str(order.instrument_key or "") != identity[1]
            or str(getattr(order.side, "value", order.side)).upper() != action
            or order.avg_fill_price is None
            or not order.filled_at
        ):
            continue
        try:
            seconds_apart = abs(
                (_aware_utc(order.filled_at) - quote_time).total_seconds()
            )
        except (TypeError, ValueError):
            continue
        if seconds_apart <= 60:
            candidates.append((seconds_apart, order))
    return min(candidates, key=lambda item: item[0])[1] if candidates else None


class StrategyRuntimeService:
    """Processes active strategy instances without placing orders unless armed."""

    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._provider = UpstoxProvider()
        self.paper_execution = PaperExecutionService()
        self._stopping = False
        self._strategy_locks: dict[int, asyncio.Lock] = {}
        self._strategy_results: dict[tuple[int, str, str], dict[str, Any]] = {}
        self._event_wake: asyncio.Event | None = None
        self._pending_candles: dict[tuple[str, str], dict[str, Any]] = {}
        self._pending_tick_symbols: set[str] = set()
        self._pending_option_targets: set[tuple[str, str]] = set()
        self._option_key_targets: dict[str, set[tuple[str, str]]] = defaultdict(set)
        self._reconcile_requested = False
        self._event_subscription: int | None = None
        self._tick_subscription: int | None = None

    def strategy_lock(self, strategy_id: int) -> asyncio.Lock:
        lock = self._strategy_locks.get(strategy_id)
        if lock is None:
            lock = asyncio.Lock()
            self._strategy_locks[strategy_id] = lock
        return lock

    async def _prepare_algoverse_option_position(
        self,
        strategy_id: int,
        symbol: str,
        config: dict[str, Any],
        position: dict[str, Any],
        runtime: dict[str, Any],
        instance: StrategyInstance,
    ) -> tuple[dict[str, Any] | None, str | None]:
        existing = runtime.get("paper_position_snapshot")
        same_entry = bool(
            isinstance(existing, dict)
            and existing.get("legs")
            and (
                (
                    existing.get("entry_timestamp") is not None
                    and existing.get("entry_timestamp") == position.get("entry_timestamp")
                )
                or (
                    existing.get("entry_time") is not None
                    and existing.get("entry_time") == position.get("entry_time")
                )
            )
        )
        pending = runtime.get("pending_option_position")
        same_pending = bool(
            isinstance(pending, dict)
            and pending.get("entry_timestamp") == position.get("entry_timestamp")
        )

        if same_entry:
            position_has_keys = bool(position.get("legs")) and all(
                leg.get("instrument_key") for leg in position.get("legs") or []
            )
            candidate = deepcopy(position if position_has_keys else existing)
            # Merge non-pricing updates from the engine position (e.g. engine_state,
            # partial_exits, peak_pnl) while preserving the persisted instrument_key,
            # entry_fill_price, and pricing provenance from the existing snapshot.
            if not position_has_keys:
                engine_state = position.get("engine_state")
                if isinstance(engine_state, dict):
                    existing_engine = candidate.get("engine_state")
                    if isinstance(existing_engine, dict):
                        for key in ("peak_pnl", "partial_exits", "realized_partial_pnl",
                                    "daily_trans_count", "day_of_week", "year", "month",
                                    "cost_protected", "trailing_sl", "trailing_sl_active",
                                    "trailing_sl_pnl"):
                            if key in engine_state:
                                existing_engine[key] = engine_state[key]
                    else:
                        candidate["engine_state"] = deepcopy(engine_state)
        elif same_pending:
            candidate = deepcopy(pending)
        elif instance.current_position != "FLAT" and not (
            isinstance(existing, dict) and existing.get("legs")
        ):
            # A pre-existing paper position has no trustworthy option contract/fill
            # metadata. Do not bind it to a new expiry or invent a replacement fill.
            candidate = deepcopy(position)
            for leg in candidate.get("legs") or []:
                leg["current_premium"] = None
                leg["current_premium_provenance"] = (
                    "Unavailable: this position predates live option quote fills"
                )
            candidate["pricing_source"] = "Live option quote unavailable"
            candidate["pricing_status"] = "legacy_position_without_quote_fills"
            return candidate, (
                "Existing position has no persisted live option contract/fill metadata; "
                "no theoretical mark was substituted."
            )
        else:
            try:
                contracts = await get_option_contracts(symbol)
                candidate = _resolve_live_option_legs(
                    position,
                    config.get("strategy_config") or {},
                    contracts,
                )
            except UpstoxOptionsError as exc:
                return None, str(exc)

        option_keys = {
            str(leg.get("instrument_key") or "")
            for leg in candidate.get("legs") or []
            if leg.get("instrument_key")
        }
        if not option_keys:
            if same_entry or instance.current_position != "FLAT":
                for leg in candidate.get("legs") or []:
                    leg["current_premium"] = None
                    leg["current_premium_provenance"] = (
                        "Unavailable: no persisted live option contract"
                    )
                candidate["premium_current_price"] = None
                candidate["premium_value"] = None
                candidate["pricing_source"] = "Live option quote unavailable"
                candidate["pricing_status"] = "missing_persisted_option_contract"
                return candidate, (
                    "Current option mark unavailable: the open position has no persisted "
                    "Upstox option contract key."
                )
            return None, "Live option quote blocked: no resolved option contracts are available."
        await upstox_market_feed.set_client_instrument_keys(
            f"strategy-paper:{strategy_id}",
            option_keys,
        )
        target = (
            str(config.get("symbol", symbol)).strip().upper(),
            str(config.get("timeframe", "5m")),
        )
        for instrument_key in option_keys:
            self._option_key_targets[instrument_key].add(target)
        quote_by_key = {}
        for instrument_key in option_keys:
            quote = _fresh_option_quote(
                await upstox_market_feed.get_instrument_quote(instrument_key)
            )
            if quote:
                quote_by_key[instrument_key] = quote

        if not same_entry and len(quote_by_key) != len(option_keys):
            runtime["pending_option_position"] = candidate
            return None, (
                "Paper entry pending: waiting for fresh Upstox option quotes; "
                "no theoretical-price fallback was used."
            )

        slippage = float(
            (config.get("strategy_config") or {}).get("slippage", 0.05)
        ) / 100.0
        for leg in candidate.get("legs") or []:
            quote = quote_by_key.get(str(leg.get("instrument_key") or ""))
            if quote is None:
                leg["current_premium"] = None
                leg["current_premium_provenance"] = (
                    "Unavailable: no fresh Upstox option quote"
                )
                continue
            market_price = float(quote["ltp"])
            leg["current_premium"] = market_price
            leg["current_premium_provenance"] = quote.get(
                "source", "Upstox Market Data Feed V3"
            )
            leg["current_quote_timestamp"] = quote.get("received_at")
            if not same_entry:
                is_buy = str(leg.get("action") or "BUY").upper() == "BUY"
                leg.update({
                    "entry_premium": market_price,
                    "entry_market_price": market_price,
                    "entry_market_price_provenance": "ACTUAL_UPSTOX_QUOTE",
                    "entry_market_quote_timestamp": quote.get("received_at"),
                    "entry_fill_price": round(
                        market_price * (1.0 + slippage if is_buy else 1.0 - slippage),
                        2,
                    ),
                    "entry_fill_price_provenance": (
                        "CONFIGURED_MODEL" if slippage else "ACTUAL_UPSTOX_QUOTE"
                    ),
                })
        engine_state = candidate.get("engine_state")
        if isinstance(engine_state, dict):
            engine_state["legs"] = deepcopy(candidate.get("legs") or [])
            if not engine_state.get("all_legs"):
                engine_state["all_legs"] = deepcopy(candidate.get("legs") or [])
            else:
                updated_legs = {
                    leg.get("leg_id"): leg
                    for leg in candidate.get("legs") or []
                }
                engine_state["all_legs"] = [
                    deepcopy(updated_legs.get(leg.get("leg_id"), leg))
                    for leg in engine_state["all_legs"]
                ]

        legs = candidate.get("legs") or []
        quantity = sum(int(leg.get("qty") or 0) for leg in legs)
        if not same_entry:
            signed_entry_value = sum(
                float(leg["entry_market_price"])
                * int(leg["qty"])
                * (1 if str(leg.get("action") or "BUY").upper() == "BUY" else -1)
                for leg in legs
            )
            candidate["premium_entry_price"] = (
                round(signed_entry_value / quantity, 4) if quantity else 0.0
            )
            runtime.pop("pending_option_position", None)
        engine_state = candidate.get("engine_state")
        if isinstance(engine_state, dict):
            engine_state["premium_entry_price"] = candidate.get(
                "premium_entry_price", engine_state.get("premium_entry_price")
            )
            engine_state["premium_quantity"] = quantity
            engine_state["total_cost"] = sum(
                abs(float(leg.get("entry_market_price") or 0) * int(leg.get("qty") or 0))
                for leg in legs
            )
        current_prices_available = bool(legs) and all(
            leg.get("current_premium") is not None for leg in legs
        )
        if current_prices_available and quantity:
            signed_current_value = sum(
                float(leg["current_premium"])
                * int(leg["qty"])
                * (1 if str(leg.get("action") or "BUY").upper() == "BUY" else -1)
                for leg in legs
            )
            candidate["premium_current_price"] = round(
                signed_current_value / quantity, 4
            )
            candidate["premium_value"] = round(signed_current_value, 2)
        else:
            candidate["premium_current_price"] = None
            candidate["premium_value"] = None
        candidate["premium_quantity"] = quantity
        if isinstance(engine_state, dict):
            engine_state["premium_value"] = candidate.get(
                "premium_value", engine_state.get("premium_value")
            )
        candidate["pricing_source"] = "Actual Upstox option quotes"
        candidate["pricing_status"] = (
            "live" if current_prices_available else "waiting_for_fresh_option_quotes"
        )
        return candidate, (
            None
            if current_prices_available
            else "Current option mark unavailable: waiting for fresh Upstox option quotes."
        )

    async def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stopping = False
        await self._pause_live_strategies_after_restart()
        await upstox_market_feed.start()
        self._event_wake = asyncio.Event()
        self._event_subscription = event_bus.subscribe(
            EventType.CANDLE, self._on_candle_event
        )
        self._tick_subscription = event_bus.subscribe(
            EventType.TICK, self._on_tick_event
        )
        self._task = asyncio.create_task(self._run_loop(), name="stocklab-strategy-runtime")

    async def stop(self) -> None:
        self._stopping = True
        if self._event_subscription is not None:
            event_bus.unsubscribe(EventType.CANDLE, self._event_subscription)
            self._event_subscription = None
        if getattr(self, "_tick_subscription", None) is not None:
            event_bus.unsubscribe(EventType.TICK, self._tick_subscription)
            self._tick_subscription = None
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        await upstox_market_feed.stop()
        await self._provider.close()

    def _queue_candle_event(self, event: dict[str, Any]) -> None:
        symbol = str(event.get("symbol", "")).strip().upper()
        timeframe = str(event.get("timeframe", ""))
        if not symbol or timeframe not in TIMEFRAME_DURATION:
            return
        key = (symbol, timeframe)
        if key not in self._pending_candles and len(self._pending_candles) >= 512:
            self._reconcile_requested = True
            performance_metrics.increment("strategy.candle_events.reconcile_fallback")
        else:
            self._pending_candles[key] = event
            performance_metrics.increment("strategy.candle_events.queued")
        if self._event_wake is not None:
            self._event_wake.set()

    async def _on_candle_event(self, _event_type: EventType, event: Any) -> None:
        if isinstance(event, dict):
            self._queue_candle_event(event)

    async def _on_tick_event(self, _event_type: EventType, event: Any) -> None:
        if not isinstance(event, dict):
            return
        symbol = str(event.get("symbol", "")).strip().upper()
        if symbol:
            self._pending_tick_symbols.add(symbol)
        tick = event.get("tick") if isinstance(event.get("tick"), dict) else {}
        instrument_key = str(
            event.get("instrument_key") or tick.get("instrument_key") or ""
        )
        if instrument_key:
            self._pending_option_targets.update(
                self._option_key_targets.get(instrument_key, set())
            )
        if (symbol or instrument_key) and self._event_wake is not None:
            self._event_wake.set()

    def notify_strategy_change(self, symbol: str, timeframe: str) -> None:
        self._queue_candle_event(
            {"symbol": symbol, "timeframe": timeframe, "source": "strategy_lifecycle"}
        )

    def get_status(self) -> dict[str, Any]:
        return {
            "running": bool(self._task and not self._task.done()),
            "pending_candle_events": len(self._pending_candles),
            "reconcile_requested": self._reconcile_requested,
            "cached_strategy_results": len(self._strategy_results),
        }

    async def _pause_live_strategies_after_restart(self) -> None:
        async with AsyncSessionLocal() as db:
            rows = (
                await db.execute(
                    select(StrategyConfig).where(
                        StrategyConfig.status == StrategyStatusEnum.RUNNING
                    )
                )
            ).scalars().all()
            for strategy in rows:
                config = dict(strategy.config_json or {})
                if config.get("mode") != "live":
                    continue
                runtime = dict(config.get("runtime") or {})
                runtime["live_armed_at"] = None
                windows = list(runtime.get("trading_windows") or [])
                if windows and windows[-1].get("end") is None:
                    windows[-1] = {**windows[-1], "end": datetime.now(timezone.utc).isoformat()}
                runtime["trading_windows"] = windows
                runtime["last_error"] = (
                    "Live strategy was disarmed after backend restart. Resume it explicitly "
                    "to allow new entries."
                )
                config["runtime"] = runtime
                strategy.config_json = config
                strategy.status = StrategyStatusEnum.PAUSED
                instances = (
                    await db.execute(
                        select(StrategyInstance).where(
                            StrategyInstance.strategy_id == strategy.id
                        )
                    )
                ).scalars().all()
                for instance in instances:
                    instance.status = StrategyStatusEnum.PAUSED
            await db.commit()

    async def _run_loop(self) -> None:
        try:
            await self._process_cycle()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Initial strategy runtime cycle failed")
        while not self._stopping:
            try:
                if self._event_wake is None:
                    return
                try:
                    await asyncio.wait_for(
                        self._event_wake.wait(),
                        timeout=max(30, settings.STRATEGY_POLL_INTERVAL_SEC),
                    )
                except asyncio.TimeoutError:
                    await self._process_cycle()
                    continue
                self._event_wake.clear()
                pending = set(self._pending_candles)
                self._pending_candles.clear()
                tick_symbols = set(self._pending_tick_symbols)
                self._pending_tick_symbols.clear()
                option_targets = set(self._pending_option_targets)
                self._pending_option_targets.clear()
                reconcile = self._reconcile_requested
                self._reconcile_requested = False
                await self._process_cycle(
                    None
                    if reconcile or tick_symbols
                    else pending | option_targets
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Strategy runtime cycle failed")
                await asyncio.sleep(1)

    async def _process_cycle(
        self, targets: set[tuple[str, str]] | None = None
    ) -> None:
        async with AsyncSessionLocal() as db:
            strategies = (
                await db.execute(
                    select(StrategyConfig).where(
                        StrategyConfig.status.in_(
                            [StrategyStatusEnum.RUNNING, StrategyStatusEnum.PAUSED]
                        )
                    )
                )
            ).scalars().all()

        grouped_strategy_ids: dict[tuple[str, str, bool], list[int]] = defaultdict(list)
        symbols = set()
        for strategy in strategies:
            config = dict(strategy.config_json or {})
            runtime = config.get("runtime") or {}
            if not runtime.get("deployed"):
                continue
            symbol = str(config.get("symbol", "")).upper()
            timeframe = str(config.get("timeframe", "5m"))
            if not symbol:
                continue
            symbols.add(symbol)
            if targets is None or (symbol, timeframe) in targets:
                require_index_volume = (
                    symbol in INDEX_SYMBOLS
                    and _strategy_requires_index_volume(config)
                )
                grouped_strategy_ids[
                    (symbol, timeframe, require_index_volume)
                ].append(strategy.id)
        await upstox_market_feed.set_symbols(symbols)

        if not grouped_strategy_ids:
            return

        group_semaphore = asyncio.Semaphore(max(1, settings.STRATEGY_MAX_CONCURRENCY))

        async def load_group(
            key: tuple[str, str, bool], strategy_ids: list[int]
        ) -> tuple[tuple[str, str, bool], list[int], dict[str, Any] | None, Exception | None]:
            async with group_semaphore:
                try:
                    snapshot = await self._load_market_snapshot(
                        key[0],
                        key[1],
                        require_index_futures=key[2],
                    )
                    return key, strategy_ids, snapshot, None
                except Exception as exc:
                    return key, strategy_ids, None, exc

        snapshots = await asyncio.gather(
            *(load_group(key, ids) for key, ids in grouped_strategy_ids.items())
        )
        strategy_semaphore = asyncio.Semaphore(
            max(1, settings.STRATEGY_MAX_CONCURRENCY)
        )

        async def process_strategy(
            strategy_id: int,
            snapshot: dict[str, Any] | None,
            error: Exception | None,
        ) -> None:
            if error is not None:
                logger.error("Market snapshot failed for strategy %s: %s", strategy_id, error)
                await self._set_runtime_error(strategy_id, str(error))
                return
            async with strategy_semaphore:
                started = time.perf_counter()
                try:
                    await self._process_strategy(strategy_id, snapshot)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.exception("Strategy %s runtime failed", strategy_id)
                    await self._set_runtime_error(strategy_id, str(exc))
                finally:
                    performance_metrics.record_latency(
                        "strategy.evaluation",
                        (time.perf_counter() - started) * 1000,
                    )
                    performance_metrics.increment("strategy.evaluations")

        await asyncio.gather(
            *(
                process_strategy(strategy_id, snapshot, error)
                for _, strategy_ids, snapshot, error in snapshots
                for strategy_id in strategy_ids
            )
        )

    async def _load_market_snapshot(
        self,
        symbol: str,
        timeframe: str,
        *,
        require_index_futures: bool = True,
    ) -> dict[str, Any]:
        raw_bars = await get_historical_candles(symbol, timeframe, 30)
        intraday_bars = await get_intraday_candles(symbol, timeframe)
        raw_bars = _merge_candle_frames(raw_bars, intraday_bars)
        bars = _complete_candles(raw_bars, timeframe)
        if bars.empty:
            raise RuntimeError(f"Upstox has no completed {timeframe} candles for {symbol}.")
        if symbol in INDEX_SYMBOLS and require_index_futures:
            if not settings.UPSTOX_ACCESS_TOKEN:
                raise RuntimeError(
                    "Upstox index futures OHLCV is required to evaluate index VWAP."
                )
            futures_data = UpstoxDerivativesData(
                access_token=settings.UPSTOX_ACCESS_TOKEN,
                symbol=symbol,
                from_date=str(bars.index[0].date()),
                to_date=str(bars.index[-1].date()),
                timeframe=timeframe,
            )
            try:
                futures_candles = await futures_data.get_futures_candles(bars.index)
            except HistoricalMarketDataError as exc:
                raise RuntimeError(
                    f"Upstox index futures OHLCV is required to evaluate index VWAP: {exc}"
                ) from exc
            finally:
                await futures_data.close()
            bars = attach_index_futures_candles(bars, futures_candles)
        elif symbol in INDEX_SYMBOLS:
            bars = attach_index_futures_candles(bars, None)
            bars.attrs["indicator_volume_source"] = (
                "Not requested by strategy conditions"
            )
        feed_quote = await upstox_market_feed.get_quote(symbol)
        feed_is_fresh = False
        if feed_quote:
            received_at = pd.Timestamp(feed_quote["received_at"])
            feed_is_fresh = (
                datetime.now(timezone.utc) - received_at.to_pydatetime()
            ).total_seconds() <= 30
        if feed_quote and feed_is_fresh:
            price = float(feed_quote["ltp"])
            quote_time = feed_quote["received_at"]
            quote_source = "Upstox Market Data Feed V3"
        else:
            quote = await self._provider.get_quote(symbol)
            price, quote_time = _read_price(quote)
            quote_source = "Upstox REST quote (WebSocket fallback)"
        return {
            "raw_bars": raw_bars,
            "bars": bars,
            "price": price,
            "quote_time": quote_time,
            "quote_source": quote_source,
            "feed_is_fresh": feed_is_fresh,
        }

    async def _process_strategy(
        self, strategy_id: int, market_snapshot: dict[str, Any] | None = None
    ) -> None:
        async with self.strategy_lock(strategy_id):
            await self._process_strategy_locked(strategy_id, market_snapshot)

    async def _process_strategy_locked(
        self, strategy_id: int, market_snapshot: dict[str, Any] | None = None
    ) -> None:
        async with AsyncSessionLocal() as db:
            strategy = await db.get(StrategyConfig, strategy_id)
            if not strategy:
                return
            config = dict(strategy.config_json or {})
            runtime = dict(config.get("runtime") or {})
            _reset_daily_pnl(runtime)
            config["runtime"] = runtime
            existing_paper_position = deepcopy(
                runtime.get("paper_position_snapshot")
            )
            instance = (
                await db.execute(
                    select(StrategyInstance)
                    .where(StrategyInstance.strategy_id == strategy_id)
                    .order_by(StrategyInstance.id.desc())
                )
            ).scalars().first()
            if not instance:
                return
            engine_state = (
                existing_paper_position.get("engine_state")
                if isinstance(existing_paper_position, dict)
                else None
            )
            if (
                isinstance(engine_state, dict)
                and engine_state.get("realized_partial_pnl") is None
            ):
                entry_timestamp = engine_state.get("entry_timestamp")
                prior_realized_pnl = None
                if entry_timestamp is not None:
                    try:
                        entry_timestamp_key = str(int(entry_timestamp))
                    except (TypeError, ValueError, OverflowError):
                        entry_timestamp_key = None
                    if entry_timestamp_key is not None:
                        persisted_positions = (
                            await db.execute(
                                select(PaperPosition.meta, PaperPosition.realized_pnl).where(
                                    PaperPosition.strategy_instance_id == instance.id,
                                )
                            )
                        ).all()
                        matching_positions = [
                            realized_pnl
                            for meta, realized_pnl in persisted_positions
                            if isinstance(meta, dict)
                            and str(meta.get("engine_entry_timestamp"))
                            == entry_timestamp_key
                        ]
                        if matching_positions:
                            prior_realized_pnl = sum(
                                float(value or 0) for value in matching_positions
                            )
                if prior_realized_pnl is None:
                    prior_realized_pnl = sum(
                        float(item.get("pnl") or 0)
                        for item in engine_state.get("partial_exits", [])
                        if isinstance(item, dict)
                    )
                engine_state["realized_partial_pnl"] = prior_realized_pnl
            signal_time_before = instance.last_signal_time
            if (
                strategy.status == StrategyStatusEnum.PAUSED
                and instance.current_position == "FLAT"
                and not runtime.get("pending_order")
            ):
                return

        symbol = str(config.get("symbol", "")).upper()
        timeframe = str(config.get("timeframe", "5m"))
        snapshot = market_snapshot or await self._load_market_snapshot(
            symbol,
            timeframe,
            require_index_futures=(
                symbol in INDEX_SYMBOLS
                and _strategy_requires_index_volume(config)
            ),
        )
        raw_bars = snapshot["raw_bars"].copy(deep=True)
        bars = snapshot["bars"].copy(deep=True)
        price = snapshot["price"]
        quote_time = snapshot["quote_time"]
        quote_source = snapshot["quote_source"]
        feed_is_fresh = snapshot["feed_is_fresh"]
        strategy_result = None
        live_position_state = None
        live_option_quotes = None
        resume_blocked_error = None
        if (
            config.get("source") == "algoverse"
            and config.get("mode") != "live"
            and isinstance(existing_paper_position, dict)
        ):
            engine_state = existing_paper_position.get("engine_state")
            if not isinstance(engine_state, dict):
                engine_state, rebuild_error = _rebuild_quote_backed_engine_state(
                    existing_paper_position,
                    config.get("strategy_config") or {},
                    config.get("runtime") or {},
                    bars,
                )
                if engine_state is not None:
                    existing_paper_position["engine_state"] = engine_state
                else:
                    resume_blocked_error = rebuild_error
            state_legs = (
                engine_state.get("legs")
                if isinstance(engine_state, dict)
                else None
            )
            has_actual_entries = bool(state_legs) and all(
                leg.get("entry_market_price_provenance") == "ACTUAL_UPSTOX_QUOTE"
                for leg in state_legs
            )
            if has_actual_entries:
                option_keys = {
                    str(leg.get("instrument_key") or "")
                    for leg in state_legs
                    if leg.get("instrument_key")
                }
                await upstox_market_feed.set_client_instrument_keys(
                    f"strategy-paper:{strategy_id}",
                    option_keys,
                )
                target = (
                    symbol,
                    timeframe,
                )
                for instrument_key in option_keys:
                    self._option_key_targets[instrument_key].add(target)
                live_option_quotes = {}
                for instrument_key in option_keys:
                    fresh_quote = _fresh_option_quote(
                        await upstox_market_feed.get_instrument_quote(instrument_key)
                    )
                    if fresh_quote:
                        live_option_quotes[instrument_key] = fresh_quote
                if option_keys and len(live_option_quotes) == len(option_keys):
                    live_position_state = engine_state
                else:
                    resume_blocked_error = (
                        "Quote-backed paper exit is waiting for fresh Upstox quotes "
                        "for every open option leg."
                    )
            else:
                resume_blocked_error = resume_blocked_error or (
                    "Quote-backed paper exit is blocked: the saved position lacks "
                    "a resumable engine state with actual Upstox entry prices."
                )
            if live_position_state is None:
                display_result = await self._cached_strategy_result(
                    strategy_id, config, bars
                )
                strategy_result = {
                    **display_result,
                    "trades": [],
                    "open_position": existing_paper_position,
                }

        if strategy_result is None:
            if live_position_state is not None:
                strategy_result = await self._run_strategy(
                    config,
                    bars,
                    live_position_state=live_position_state,
                    live_option_quotes=live_option_quotes,
                    live_evaluation_time=datetime.now(IST),
                    initial_daily_pnl=float(runtime.get("daily_pnl", 0.0) or 0.0),
                )
            else:
                strategy_result = await self._cached_strategy_result(
                    strategy_id, config, bars
                )

        async with AsyncSessionLocal() as db:
            strategy = await db.get(StrategyConfig, strategy_id)
            if not strategy:
                return
            config = dict(strategy.config_json or {})
            runtime = dict(config.get("runtime") or {})
            _reset_daily_pnl(runtime)
            pending_order_before = dict(runtime.get("pending_order") or {})
            instance = (
                await db.execute(
                    select(StrategyInstance)
                    .where(StrategyInstance.strategy_id == strategy_id)
                    .order_by(StrategyInstance.id.desc())
                )
            ).scalars().first()
            if not instance:
                return
            runtime["last_quote"] = {
                "price": round(price, 2),
                "timestamp": quote_time or datetime.now(timezone.utc).isoformat(),
                "source": quote_source,
            }
            runtime["last_error"] = None
            runtime["signal_provenance"] = {
                "source_candle_time": bars.index[-1].isoformat(),
                "strategy_version": _strategy_version(config),
                "evaluation_mode": "completed_candle",
                "indicator_values": strategy_result.get("indicator_values", {}),
                "indicator_volume_source": bars.attrs.get(
                    "indicator_volume_source", "Underlying candle volume"
                ),
                "vwap_source": bars.attrs.get("vwap_source", "Underlying OHLCV"),
            }
            instrument = await self._ensure_instrument(db, symbol)
            await self._persist_candles(db, instrument.id, timeframe, bars)

            open_position = strategy_result.get("open_position")
            completed = strategy_result.get("trades", [])
            if isinstance(completed, pd.DataFrame):
                completed = completed.to_dict(orient="records")
            execution_time = datetime.now(IST)
            paper_session_open = is_market_session_open(execution_time)
            defer_paper_sync = False
            if config.get("mode") != "live":
                was_position_pending = bool(open_position or existing_paper_position)
                strategy_result, defer_paper_sync = _gate_paper_result_for_market_hours(
                    strategy_result,
                    existing_paper_position,
                    execution_time,
                )
                open_position = strategy_result.get("open_position")
                completed = strategy_result.get("trades", [])
                if defer_paper_sync:
                    completed = []
                if was_position_pending or runtime.get("pending_order"):
                    if defer_paper_sync:
                        runtime["last_error"] = (
                            "Paper execution is paused outside NSE market hours "
                            "(weekdays 09:15-15:30 IST); queued actions remain pending."
                        )
            if config.get("mode") != "live" and config.get("source") == "pine":
                if paper_session_open:
                    strategy_result = self._apply_manual_paper_controls(
                        strategy_result,
                        config,
                        runtime,
                        price,
                        quote_time,
                        feed_is_fresh,
                    )
                    open_position = strategy_result.get("open_position")
                    completed = strategy_result.get("trades", [])
            new_trades = []
            if config.get("mode") == "live":
                await self._sync_live(
                    db,
                    strategy,
                    instance,
                    instrument,
                    open_position,
                    price,
                    new_trades,
                    runtime,
                    feed_is_fresh,
                )
            else:
                if not defer_paper_sync and open_position and config.get("source") == "algoverse":
                    open_position, quote_error = await self._prepare_algoverse_option_position(
                        strategy_id,
                        symbol,
                        config,
                        open_position,
                        runtime,
                        instance,
                    )
                    if quote_error:
                        runtime["last_error"] = quote_error
                    if open_position is None:
                        defer_paper_sync = True
                    elif resume_blocked_error and not quote_error:
                        runtime["last_error"] = resume_blocked_error
                if open_position:
                    engine_state = open_position.get("engine_state")
                    if (
                        config.get("source") == "algoverse"
                        and isinstance(engine_state, dict)
                        and engine_state.get("daily_trans_count") is not None
                    ):
                        runtime["daily_trans_count"] = int(
                            engine_state["daily_trans_count"]
                        )
                    runtime["paper_position_snapshot"] = open_position
                elif not defer_paper_sync:
                    runtime.pop("paper_position_snapshot", None)
                    if config.get("source") == "algoverse":
                        await upstox_market_feed.set_client_instrument_keys(
                            f"strategy-paper:{strategy_id}",
                            set(),
                        )
                if not defer_paper_sync:
                    new_trades = await self._persist_paper_trades(
                        db, strategy, instance, instrument, completed
                    )
                    await self._sync_paper(
                        db,
                        strategy,
                        instance,
                        instrument,
                        open_position,
                        price,
                        new_trades,
                        runtime,
                        live_option_quotes=live_option_quotes,
                    )

            if (
                new_trades
                or instance.last_signal_time != signal_time_before
                or dict(runtime.get("pending_order") or {}) != pending_order_before
            ):
                runtime["history_revision"] = int(runtime.get("history_revision", 0)) + 1
            runtime["last_candle_time"] = bars.index[-1].isoformat()
            config["runtime"] = runtime
            strategy.config_json = config
            await db.commit()
            snapshot = self._snapshot(
                strategy,
                instance,
                price,
                bars.iloc[-1],
                strategy_result.get("candles", []),
                strategy_result.get("markers", []),
                raw_bars.iloc[-1]
                if raw_bars.index[-1] + TIMEFRAME_DURATION[timeframe]
                > pd.Timestamp.now(tz=IST)
                else None,
            )

        await ws_manager.broadcast(f"strategy:{strategy_id}", snapshot)

    async def _cached_strategy_result(
        self, strategy_id: int, config: dict[str, Any], bars: pd.DataFrame
    ) -> dict[str, Any]:
        runtime = config.get("runtime") or {}
        pending_option_position = runtime.get("pending_option_position")
        if (
            config.get("source") == "algoverse"
            and config.get("mode") != "live"
            and isinstance(pending_option_position, dict)
        ):
            return {
                "trades": [],
                "open_position": deepcopy(pending_option_position),
                "candles": [],
                "markers": [],
                "indicator_values": {},
                "entry_signal_count": 1,
            }

        stable_config = {
            key: config.get(key)
            for key in (
                "source",
                "mode",
                "strategy",
                "symbol",
                "timeframe",
                "capital",
                "backtest_execution",
                "parameters",
                "strategy_config",
            )
        }
        stable_runtime = {
            key: runtime.get(key)
            for key in (
                "started_at",
                "trading_windows",
                "history_revision",
                "daily_pnl_date",
                "daily_trans_count",
                "last_exit_candle_time",
                "manual_exit_blocked_date",
            )
        }
        config_key = json.dumps(
            {
                "config": stable_config,
                "runtime": stable_runtime,
            },
            sort_keys=True,
            default=str,
            separators=(",", ":"),
        )
        candle_key = pd.Timestamp(bars.index[-1]).isoformat()
        candle_fingerprint = hashlib.sha256(
            pd.util.hash_pandas_object(bars, index=True).to_numpy().tobytes()
        ).hexdigest()
        candle_key = f"{candle_key}:{candle_fingerprint}"
        key = (strategy_id, candle_key, config_key)
        cached = self._strategy_results.get(key)
        if cached is not None:
            return cached

        result = await self._run_strategy(config, bars)
        if len(self._strategy_results) >= 128:
            self._strategy_results.clear()
        self._strategy_results[key] = result
        return result

    async def _run_strategy(
        self,
        config: dict[str, Any],
        bars: pd.DataFrame,
        live_position_state: dict[str, Any] | None = None,
        live_option_quotes: dict[str, dict[str, Any]] | None = None,
        live_evaluation_time: datetime | None = None,
        initial_daily_pnl: float | None = None,
    ) -> dict[str, Any]:
        if config.get("source") == "pine":
            return await run_cpu_task(
                _run_pine_strategy_worker,
                config,
                bars.copy(deep=True),
                priority=WorkPriority.HIGH,
            )
        return await run_cpu_task(
            _run_algoverse_strategy_worker,
            config,
            bars.copy(deep=True),
            live_position_state,
            live_option_quotes,
            live_evaluation_time,
            initial_daily_pnl,
            priority=WorkPriority.HIGH,
        )

    async def _ensure_instrument(self, db, symbol: str) -> Instrument:
        instrument = (
            await db.execute(select(Instrument).where(Instrument.symbol == symbol))
        ).scalar_one_or_none()
        if instrument:
            return instrument
        instrument_type = (
            InstrumentTypeEnum.INDEX
            if symbol in {"NIFTY", "NIFTY 50", "BANKNIFTY", "BANK NIFTY", "FINNIFTY", "FIN NIFTY", "^NSEI", "^NSEBANK"}
            else InstrumentTypeEnum.EQUITY
        )
        instrument = Instrument(
            symbol=symbol,
            name=symbol,
            exchange=ExchangeEnum.NSE,
            instrument_type=instrument_type,
            lot_size=1,
            is_active=True,
        )
        db.add(instrument)
        await db.flush()
        return instrument

    async def _persist_candles(
        self, db, instrument_id: int, timeframe: str, bars: pd.DataFrame
    ) -> None:
        timeframe_enum = TimeframeEnum(timeframe)
        latest = await db.scalar(
            select(func.max(Candle.timestamp)).where(
                Candle.instrument_id == instrument_id,
                Candle.timeframe == timeframe_enum,
            )
        )
        latest_ts = pd.Timestamp(latest) if latest is not None else None
        if latest_ts is not None and latest_ts.tzinfo is None:
            latest_ts = latest_ts.tz_localize("UTC")
        new_bars = (
            bars.loc[bars.index > latest_ts.tz_convert(IST)]
            if latest_ts is not None
            else bars
        )
        for timestamp, row in new_bars.iterrows():
            utc_timestamp = pd.Timestamp(timestamp).tz_convert("UTC")
            db.add(
                Candle(
                    instrument_id=instrument_id,
                    timeframe=timeframe_enum,
                    timestamp=utc_timestamp.to_pydatetime().replace(tzinfo=None),
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                    volume=float(row.get("volume", 0) or 0),
                    source=DataSourceEnum.NSE_LIVE,
                    is_complete=True,
                )
            )

    async def _persist_paper_trades(
        self,
        db,
        strategy: StrategyConfig,
        instance: StrategyInstance,
        instrument: Instrument,
        trades: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        created = []
        config = dict(strategy.config_json or {})
        is_algoverse_paper = (
            config.get("source") == "algoverse"
            and config.get("mode") == "paper"
        )
        for trade in trades:
            if is_algoverse_paper and not _is_actual_quote_backed_option_trade(
                trade.get("price_provenance"),
                trade.get("legs"),
            ):
                logger.info(
                    "Skipping non-quote-backed option replay trade for Algoverse paper strategy %s",
                    strategy.id,
                )
                continue
            try:
                exit_time = _trade_time(trade, "exit_time")
                entry_time = _trade_time(trade, "entry_time")
            except (TypeError, ValueError, KeyError):
                continue
            exit_stamp = int(pd.Timestamp(exit_time).timestamp())
            manual_suffix = (
                f"-{str(trade.get('manual_action_id'))[:8]}"
                if trade.get("manual_action_id")
                else ""
            )
            trade_id = f"STRAT-{strategy.id}-{exit_stamp}{manual_suffix}"
            exists = await db.scalar(
                select(PaperTrade.id).where(PaperTrade.trade_id == trade_id)
            )
            if not exists and manual_suffix:
                exists = await db.scalar(
                    select(PaperTrade.id).where(
                        PaperTrade.strategy_instance_id == instance.id,
                        PaperTrade.trade_id.like(
                            f"STRAT-{strategy.id}-%{manual_suffix}"
                        ),
                    )
                )
            if exists:
                continue
            entry_price, exit_price, pnl = _close_price_for_trade(trade)
            if entry_price <= 0 or exit_price <= 0:
                logger.warning(
                    "Skipping invalid completed trade from strategy %s (entry=%s, exit=%s)",
                    strategy.id,
                    entry_price,
                    exit_price,
                )
                continue
            side = (
                OrderSideEnum.SELL
                if "short" in str(trade.get("type", "")).lower()
                else OrderSideEnum.BUY
            )
            quantity = int(trade.get("quantity") or 1)
            percentage = (pnl / max(1.0, entry_price * quantity)) * 100
            paper_trade = PaperTrade(
                trade_id=trade_id,
                strategy_instance_id=instance.id,
                instrument_id=instrument.id,
                entry_time=entry_time,
                entry_price=entry_price,
                exit_time=exit_time,
                exit_price=exit_price,
                exit_reason=_exit_reason(str(trade.get("reason") or trade.get("exit_reason"))),
                side=side,
                quantity=quantity,
                gross_pnl=float(trade.get("gross_profit", pnl) or 0),
                total_charges=float(trade.get("transaction_costs", 0) or 0),
                net_pnl=pnl,
                pnl_pct=percentage,
                holding_bars=int(trade.get("bars_held", 0) or 0),
                entry_indicators=trade.get("legs"),
                exit_indicators={
                    "price_provenance": trade.get("price_provenance"),
                    "realized_pnl_source": (
                        "paper_execution" if is_algoverse_paper else None
                    ),
                    "premium_exit_price": trade.get("premium_exit_price"),
                    "slippage_cost": trade.get("slippage_cost", 0),
                    "cost_basis": trade.get("cost_basis"),
                    "manual_exit": bool(trade.get("manual_exit")),
                    "manual_action_id": trade.get("manual_action_id"),
                    "manual_exit_reason": (
                        trade.get("reason") if trade.get("manual_exit") else None
                    ),
                    "market_exit_price": trade.get("market_exit_price"),
                    "partial_exits": trade.get("partial_exits", []),
                },
                meta={"timestamps_normalized_utc": True},
            )
            db.add(paper_trade)
            created.append({**trade, "entry_time": entry_time, "exit_time": exit_time, "pnl": pnl})
        if created:
            await db.flush()
        return created

    async def _sync_paper(
        self,
        db,
        strategy: StrategyConfig,
        instance: StrategyInstance,
        instrument: Instrument,
        open_position: dict[str, Any] | None,
        price: float,
        new_trades: list[dict[str, Any]],
        runtime: dict[str, Any],
        live_option_quotes: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        config = dict(strategy.config_json or {})
        is_algoverse_paper = (
            config.get("source") == "algoverse"
            and config.get("mode") == "paper"
        )
        open_positions = (
            await db.execute(
                select(PaperPosition).where(
                    PaperPosition.strategy_instance_id == instance.id,
                    PaperPosition.status == PositionStatusEnum.OPEN,
                )
            )
        ).scalars().all()
        if is_algoverse_paper and open_position and open_positions:
            entry_orders = (
                await db.execute(
                    select(PaperOrder).where(
                        PaperOrder.strategy_instance_id == instance.id,
                        PaperOrder.leg_id.is_not(None),
                    )
                )
            ).scalars().all()
            legs_by_identity = {
                identity: leg
                for leg in open_position.get("legs") or []
                if (identity := _algoverse_leg_identity(leg)) is not None
            }
            for position in open_positions:
                identity = (
                    str(position.leg_id),
                    str(position.instrument_key or ""),
                )
                leg = legs_by_identity.get(identity)
                if leg is None:
                    continue
                entry_order = _matching_algoverse_entry_order(entry_orders, leg)
                if entry_order is not None:
                    position.entry_order_id = entry_order.id
                    position.parent_position_id = entry_order.parent_order_id
                    position.entry_price = float(entry_order.avg_fill_price)
                    position.opened_at = entry_order.filled_at
                    position.pricing_provenance = entry_order.pricing_provenance
        position_entry = open_position.get("entry_time") if open_position else None
        current_entry = (
            open_positions[0].opened_at.isoformat()
            if open_positions and open_positions[0].opened_at
            else None
        )
        same_algoverse_position = (
            _algoverse_position_continues(
                open_position,
                open_positions,
                new_trades,
            )
            if is_algoverse_paper
            else False
        )
        new_position = bool(
            open_position
            and (
                instance.current_position == "FLAT"
                or (
                    new_trades
                    and position_entry
                    and current_entry
                    and _aware_ist(position_entry) != _aware_ist(current_entry)
                    and not same_algoverse_position
                )
            )
        )
        paper_execution_realized_pnl: float | None = None
        if is_algoverse_paper and open_position:
            live_leg_identities = {
                identity
                for leg in open_position.get("legs") or []
                if (identity := _algoverse_leg_identity(leg)) is not None
            }
            for position in open_positions:
                identity = (
                    str(position.leg_id),
                    str(position.instrument_key or ""),
                )
                if identity in live_leg_identities:
                    position.meta = {
                        **(position.meta or {}),
                        "engine_entry_timestamp": open_position.get(
                            "entry_timestamp"
                        ),
                    }
        if is_algoverse_paper and new_trades and open_positions:
            paper_execution_realized_pnl = 0.0
            remaining_legs = {
                identity: leg
                for leg in (open_position or {}).get("legs") or []
                if (identity := _algoverse_leg_identity(leg)) is not None
            }
            for trade in new_trades:
                for closed_leg in trade.get("legs") or []:
                    identity = _algoverse_leg_identity(closed_leg)
                    if identity is None:
                        raise RuntimeError(
                            "Algoverse paper exit is missing its option leg identity."
                        )
                    leg_id, instrument_key = identity
                    matching_positions = [
                        position
                        for position in open_positions
                        if position.status == PositionStatusEnum.OPEN
                        and str(position.leg_id) == leg_id
                        and str(position.instrument_key or "") == instrument_key
                    ]
                    if len(matching_positions) != 1:
                        raise RuntimeError(
                            "Algoverse paper exit could not identify exactly one open "
                            f"position for leg {leg_id} ({instrument_key})."
                        )
                    try:
                        close_quantity = float(closed_leg.get("qty") or 0)
                    except (TypeError, ValueError) as exc:
                        raise RuntimeError(
                            f"Algoverse paper exit has an invalid quantity for leg {leg_id}."
                        ) from exc
                    if not math.isfinite(close_quantity) or close_quantity <= 0:
                        raise RuntimeError(
                            f"Algoverse paper exit has an invalid quantity for leg {leg_id}."
                        )
                    fresh_quote = _fresh_option_quote(
                        (live_option_quotes or {}).get(instrument_key)
                    )
                    if fresh_quote is None:
                        raise RuntimeError(
                            "Algoverse paper exit is waiting for a fresh Upstox quote "
                            f"for leg {leg_id}."
                        )
                    quote = MarketQuote.from_dict({
                        **fresh_quote,
                        "instrument_key": instrument_key,
                        "timestamp": fresh_quote.get("received_at"),
                    })
                    position = matching_positions[0]
                    remaining_leg = remaining_legs.get(identity)
                    remaining_quantity = (
                        float(remaining_leg.get("qty") or 0)
                        if remaining_leg
                        else 0.0
                    )
                    position.quantity = close_quantity + remaining_quantity
                    _, exit_trade, fill = await self.paper_execution.execute_exit(
                        db,
                        position.position_id,
                        close_quantity=close_quantity,
                        quote=quote,
                        exit_reason=_exit_reason(
                            str(
                                closed_leg.get("exit_reason")
                                or trade.get("reason")
                                or "Strategy exit"
                            )
                        ),
                    )
                    if (
                        exit_trade is None
                        or fill.fill_quantity + 1e-9 < close_quantity
                    ):
                        raise RuntimeError(
                            fill.rejection_reason
                            or f"Algoverse paper exit did not fully fill leg {leg_id}."
                        )
                    exit_trade.meta = {
                        **(exit_trade.meta or {}),
                        "algoverse_paper_execution": True,
                        "entry_pricing_provenance": position.pricing_provenance,
                    }
                    paper_execution_realized_pnl += float(
                        exit_trade.net_pnl or 0
                    )
            open_positions = [
                position
                for position in open_positions
                if position.status == PositionStatusEnum.OPEN
            ]
            if not open_position and not open_positions:
                old_side = str(instance.current_position).upper()
                await self._add_signal(
                    db,
                    instance,
                    instrument,
                    SignalTypeEnum.SHORT_EXIT if old_side == "SHORT" else SignalTypeEnum.LONG_EXIT,
                    price,
                    str(new_trades[-1].get("reason") or "Strategy exit"),
                    True,
                    runtime.get("signal_provenance"),
                )
                instance.current_position = "FLAT"
                instance.position_qty = 0.0
                instance.avg_entry_price = 0.0
                instance.unrealized_pnl = 0.0
                instance.current_sl = None
                instance.current_tp = None
        elif new_trades and open_positions and (
            not open_position or new_position
        ):
            trade = new_trades[-1]
            exit_price = _close_price_for_trade(trade)[1] or price
            all_exited = True
            for position in open_positions:
                try:
                    await self.paper_execution.execute_exit(
                        db,
                        position.position_id,
                        close_quantity=position.quantity,
                        quote=MarketQuote(instrument_key=position.instrument_key or str(position.instrument_id), ltp=exit_price),
                        exit_reason=_exit_reason(str(trade.get("reason") or trade.get("exit_reason"))),
                    )
                except Exception as ex:
                    logger.error(f"Paper exit failed on {position.position_id}: {ex}")
                    all_exited = False
            if all_exited:
                old_side = str(instance.current_position).upper()
                await self._add_signal(
                    db,
                    instance,
                    instrument,
                    SignalTypeEnum.SHORT_EXIT if old_side == "SHORT" else SignalTypeEnum.LONG_EXIT,
                    exit_price,
                    str(trade.get("reason") or trade.get("exit_reason") or "Strategy exit"),
                    True,
                    runtime.get("signal_provenance"),
                )
                instance.current_position = "FLAT"
                instance.position_qty = 0.0
                instance.avg_entry_price = 0.0
                instance.unrealized_pnl = 0.0
                instance.current_sl = None
                instance.current_tp = None
                open_positions = []

        if new_position:
            side = str(open_position.get("side") or "LONG").upper()
            quantity = max(
                1,
                int(
                    open_position.get("premium_quantity")
                    or open_position.get("quantity")
                    or 1
                ),
            )
            entry_price = float(
                open_position.get("premium_entry_price")
                or open_position.get("entry_price")
                or open_position.get("entry_spot")
                or price
            )
            order_side = OrderSideEnum.SELL if side == "SHORT" else OrderSideEnum.BUY

            leg_specs = []
            legs_raw = list(open_position.get("legs") or [])
            quotes_by_key = {}
            for idx, leg_item in enumerate(legs_raw):
                leg_action = str(leg_item.get("action") or "BUY").upper()
                leg_side = OrderSideEnum.SELL if leg_action == "SELL" else OrderSideEnum.BUY
                leg_key = str(leg_item.get("instrument_key") or "")
                leg_sym = str(leg_item.get("trading_symbol") or leg_item.get("symbol") or "")
                leg_qty = float(
                    leg_item.get("qty")
                    or (int(leg_item.get("lots", 1)) * int(leg_item.get("lot_size", 1)))
                    or leg_item.get("quantity")
                    or quantity
                )
                leg_specs.append(
                    LegOrderSpec(
                        leg_id=str(leg_item.get("leg_id") or f"leg_{idx+1}"),
                        instrument_id=instrument.id,
                        instrument_key=leg_key,
                        trading_symbol=leg_sym,
                        side=leg_side,
                        quantity=leg_qty,
                        option_type=leg_item.get("option_type"),
                        strike=float(leg_item["strike"]) if leg_item.get("strike") is not None else None,
                        expiry=str(leg_item["expiry"]) if leg_item.get("expiry") else None,
                        lots=int(leg_item["lots"]) if leg_item.get("lots") else None,
                        lot_size=int(leg_item["lot_size"]) if leg_item.get("lot_size") else None,
                    )
                )
                leg_quote_raw = upstox_market_feed.get_quote_by_key(leg_key) or {}
                quotes_by_key[leg_key] = MarketQuote.from_dict({
                    **leg_quote_raw,
                    "instrument_key": leg_key,
                    "ltp": leg_item.get("entry_market_price") or leg_item.get("market_price") or leg_quote_raw.get("ltp"),
                })

            quotes_by_key[instrument.symbol] = MarketQuote(instrument_key=instrument.symbol, ltp=price)

            req = OrderCreationRequest(
                strategy_instance_id=instance.id,
                instrument_id=instrument.id,
                side=order_side,
                quantity=float(quantity),
                price=entry_price,
                stop_loss=open_position.get("stop_loss"),
                take_profit=open_position.get("take_profit"),
                trailing_sl_pct=open_position.get("trailing_sl_pct"),
                legs=leg_specs,
                execution_policy=MultiLegExecutionPolicyEnum.EMERGENCY_UNWIND,
                meta={
                    "engine_entry_timestamp": open_position.get("entry_timestamp"),
                },
                notes=(
                    f"Live-data paper entry: {strategy.name}; "
                    + (
                        "option legs use actual Upstox quotes with configured paper slippage."
                        if (strategy.config_json or {}).get("source") == "algoverse"
                        else "paper fill uses the strategy's configured market-data source."
                    )
                ),
            )

            res = await self.paper_execution.execute_entry(
                db,
                req,
                quotes_by_key,
                daily_pnl=float(runtime.get("daily_pnl", 0.0) or 0.0),
                max_daily_loss=float(config.get("max_daily_loss") or 0.0) if config.get("max_daily_loss") else None,
            )

            instance.current_position = side if res.is_basket_complete or not leg_specs else "FLAT"
            instance.position_qty = quantity
            instance.avg_entry_price = entry_price
            instance.unrealized_pnl = self._mark_paper_position(strategy, open_position, price)
            instance.current_sl = open_position.get("stop_loss")
            instance.current_tp = open_position.get("take_profit")

            await self._add_signal(
                db,
                instance,
                instrument,
                SignalTypeEnum.SHORT_ENTRY if side == "SHORT" else SignalTypeEnum.LONG_ENTRY,
                price,
                (
                    "Paper entry filled using actual Upstox option quotes."
                    if (strategy.config_json or {}).get("source") == "algoverse"
                    else "Paper entry filled using Upstox live market data."
                ),
                True,
                runtime.get("signal_provenance"),
            )

        elif not open_position and instance.current_position != "FLAT":
            instance.current_position = "FLAT"
            instance.position_qty = 0.0
            instance.avg_entry_price = 0.0
            instance.current_sl = None
            instance.current_tp = None
            instance.unrealized_pnl = 0.0

        elif open_position and is_algoverse_paper:
            open_legs = {
                identity: leg
                for leg in open_position.get("legs") or []
                if (identity := _algoverse_leg_identity(leg)) is not None
            }
            unrealized_values = []
            for position in open_positions:
                identity = (
                    str(position.leg_id),
                    str(position.instrument_key or ""),
                )
                leg = open_legs.get(identity)
                if leg is None:
                    continue
                try:
                    quantity = float(leg.get("qty") or 0)
                    current_price = float(leg["current_premium"])
                except (KeyError, TypeError, ValueError):
                    position.unrealized_pnl = None
                    continue
                if (
                    not math.isfinite(quantity)
                    or quantity <= 0
                    or not math.isfinite(current_price)
                    or current_price <= 0
                ):
                    position.unrealized_pnl = None
                    continue
                position.quantity = quantity
                position.current_price = current_price
                position.pricing_provenance = (
                    leg.get("current_premium_provenance")
                    or position.pricing_provenance
                )
                direction = (
                    1
                    if str(getattr(position.side, "value", position.side)).upper()
                    == "BUY"
                    else -1
                )
                unrealized = round(
                    (current_price - float(position.entry_price))
                    * quantity
                    * direction,
                    2,
                )
                position.unrealized_pnl = unrealized
                entry_value = float(position.entry_price) * quantity
                position.unrealized_pnl_pct = (
                    round(unrealized / entry_value * 100, 2)
                    if entry_value > 0
                    else None
                )
                unrealized_values.append(unrealized)
            instance.position_qty = sum(
                float(leg.get("qty") or 0)
                for leg in open_legs.values()
            )
            instance.unrealized_pnl = (
                round(sum(unrealized_values), 2)
                if open_legs and len(unrealized_values) == len(open_legs)
                else None
            )
            instance.current_sl = open_position.get("stop_loss")
            instance.current_tp = open_position.get("take_profit")
        elif open_position:
            unrealized = self._mark_paper_position(strategy, open_position, price)
            for position in open_positions:
                position.quantity = max(
                    1,
                    int(
                        open_position.get("quantity") or position.quantity
                    ),
                )
                position.current_price = price
                position.unrealized_pnl = unrealized
                if unrealized is None:
                    position.unrealized_pnl_pct = None
                else:
                    entry_value = max(1.0, float(position.entry_price) * float(position.quantity))
                    position.unrealized_pnl_pct = unrealized / entry_value * 100
            instance.unrealized_pnl = unrealized
            instance.position_qty = float(
                open_position.get("premium_quantity")
                or open_position.get("quantity")
                or instance.position_qty
                or 0
            )
            instance.current_sl = open_position.get("stop_loss")
            instance.current_tp = open_position.get("take_profit")

        instance.status = strategy.status
        if is_algoverse_paper:
            _reset_daily_pnl(runtime)
            if new_trades:
                trade_pnl = (
                    paper_execution_realized_pnl
                    if paper_execution_realized_pnl is not None
                    else sum(
                        float(item.get("pnl") or item.get("profit") or 0)
                        for item in new_trades
                    )
                )
                runtime["daily_pnl"] = float(
                    runtime.get("daily_pnl", 0.0) or 0.0
                ) + trade_pnl
                if not open_position:
                    runtime["last_exit_candle_time"] = (
                        (runtime.get("signal_provenance") or {}).get(
                            "source_candle_time"
                        )
                        or runtime.get("last_candle_time")
                    )
                    if any(item.get("manual_exit") for item in new_trades):
                        runtime["manual_exit_blocked_date"] = runtime.get(
                            "daily_pnl_date"
                        )
        if is_algoverse_paper and (
            new_trades or runtime.get("paper_trade_accounting_version") != 4
        ):
            persisted_trades = (
                await db.execute(
                    select(PaperTrade).where(
                        PaperTrade.strategy_instance_id == instance.id
                    )
                )
            ).scalars().all()
            for trade in persisted_trades:
                if _paper_trade_counts_toward_realized(trade):
                    _normalize_quote_backed_entry_fills(trade)
            (
                instance.realized_pnl,
                instance.total_trades,
                instance.winning_trades,
            ) = _quote_backed_paper_stats(persisted_trades)
            runtime["paper_trade_accounting_version"] = 4
        elif new_trades:
            instance.realized_pnl = float(instance.realized_pnl or 0) + sum(
                float(item.get("pnl") or item.get("profit") or 0) for item in new_trades
            )
            instance.total_trades = int(instance.total_trades or 0) + len(new_trades)
            instance.winning_trades = int(instance.winning_trades or 0) + sum(
                1 for item in new_trades if float(item.get("pnl") or item.get("profit") or 0) > 0
            )

    def _mark_paper_position(
        self, strategy: StrategyConfig, open_position: dict[str, Any], price: float
    ) -> float | None:
        config = dict(strategy.config_json or {})
        if config.get("source") == "algoverse":
            engine_state = open_position.get("engine_state")
            if isinstance(engine_state, dict):
                try:
                    total_pnl = float(open_position["unrealized_pnl"])
                except (KeyError, TypeError, ValueError):
                    total_pnl = math.nan
                if math.isfinite(total_pnl):
                    return round(total_pnl, 2)
            total = 0.0
            legs = open_position.get("legs") or []
            if not legs:
                return None
            for leg in legs:
                if leg.get("entry_market_price_provenance") != "ACTUAL_UPSTOX_QUOTE":
                    return None
                try:
                    current = float(leg["current_premium"])
                    fill = float(leg["entry_fill_price"])
                    quantity = float(leg["qty"])
                except (KeyError, TypeError, ValueError):
                    return None
                if not all(math.isfinite(value) for value in (current, fill, quantity)):
                    return None
                sign = 1.0 if str(leg.get("action") or "BUY").upper() == "BUY" else -1.0
                total += (current - fill) * quantity * sign
            return round(total, 2)
        direction = 1 if open_position.get("side") == "LONG" else -1
        entry = float(open_position.get("entry_price") or price)
        quantity = int(open_position.get("quantity") or 1)
        execution_mode = config.get(
            "backtest_execution",
            config.get("execution_mode", "underlying"),
        )
        delta = 0.5 if execution_mode == "options_atm" else 1.0
        commission_pct = float((config.get("parameters") or {}).get("commission_pct", 0.03))
        gross = (price - entry) * direction * quantity * delta
        commission = (entry + price) * quantity * commission_pct / 100
        return round(gross - commission, 2)

    def _apply_manual_paper_controls(
        self,
        strategy_result: dict[str, Any],
        config: dict[str, Any],
        runtime: dict[str, Any],
        price: float,
        quote_time: str | None,
        feed_is_fresh: bool,
    ) -> dict[str, Any]:
        controls = dict(runtime.get("manual_trade_controls") or {})
        if not controls:
            return strategy_result

        result = deepcopy(strategy_result)
        position = deepcopy(result.get("open_position"))
        trades = result.get("trades", [])
        if isinstance(trades, pd.DataFrame):
            trades = trades.to_dict(orient="records")
        else:
            trades = list(trades or [])
        result["trades"] = trades
        prior_position = runtime.get("paper_position_snapshot")
        entry_time = controls.get("entry_time")
        closed_entry_time = controls.get("closed_entry_time")

        def same_entry(left: Any, right: Any) -> bool:
            if left is None or right is None:
                return False
            try:
                return _aware_ist(left) == _aware_ist(right)
            except (TypeError, ValueError):
                return str(left) == str(right)

        if closed_entry_time:
            if position and same_entry(position.get("entry_time"), closed_entry_time):
                result["open_position"] = None
                result["trades"] = [
                    trade for trade in trades
                    if not same_entry(trade.get("entry_time"), closed_entry_time)
                ]
                return result
            if not position and not (
                isinstance(prior_position, dict)
                and same_entry(prior_position.get("entry_time"), closed_entry_time)
            ):
                result["trades"] = [
                    trade for trade in trades
                    if not same_entry(trade.get("entry_time"), closed_entry_time)
                ]
                return result
        position_matches = bool(
            position
            and entry_time
            and same_entry(position.get("entry_time"), entry_time)
        )
        prior_matches = bool(
            isinstance(prior_position, dict)
            and entry_time
            and same_entry(prior_position.get("entry_time"), entry_time)
        )
        if not position_matches and not prior_matches:
            if position and entry_time:
                runtime.pop("manual_trade_controls", None)
            return result

        if not position_matches:
            position = deepcopy(prior_position)
        if not isinstance(position, dict):
            return result
        position_quantity = max(
            0,
            int(position.get("quantity") or controls.get("remaining_quantity") or 0),
        )
        original_quantity = max(
            position_quantity,
            int(controls.get("original_quantity") or position_quantity),
        )
        remaining_quantity = min(
            position_quantity,
            int(controls.get("remaining_quantity") or original_quantity),
        )
        if remaining_quantity <= 0:
            result["open_position"] = None
            return result

        side = str(position.get("side") or "LONG").upper()
        direction = 1.0 if side == "LONG" else -1.0
        entry_price = float(position.get("entry_price") or 0)
        commission_pct = float((config.get("parameters") or {}).get("commission_pct", 0.03))
        current_pnl = (
            (price - entry_price) * direction * remaining_quantity
            - (entry_price + price) * remaining_quantity * commission_pct / 100
            + float(controls.get("realized_partial_pnl") or 0)
        )
        stop_price = controls.get("stop_loss_price")
        target_price = controls.get("target_price")
        stop_hit = stop_price is not None and (
            price <= float(stop_price) if side == "LONG" else price >= float(stop_price)
        )
        target_hit = target_price is not None and (
            price >= float(target_price) if side == "LONG" else price <= float(target_price)
        )
        stop_pnl_hit = (
            controls.get("stop_loss_pnl") is not None
            and current_pnl <= -abs(float(controls["stop_loss_pnl"]))
        )
        target_pnl_hit = (
            controls.get("target_pnl") is not None
            and current_pnl >= abs(float(controls["target_pnl"]))
        )
        pending_exit = controls.get("pending_exit")
        exit_reason = None
        action_id = None
        if isinstance(pending_exit, dict):
            exit_reason = str(pending_exit.get("reason") or "Manual Exit")
            action_id = pending_exit.get("action_id")
        elif stop_hit or stop_pnl_hit:
            exit_reason = "Manual Stop Loss"
        elif target_hit or target_pnl_hit:
            exit_reason = "Manual Target Exit"
        if prior_matches and not result.get("open_position") and not exit_reason:
            matching_trades = [
                trade for trade in trades
                if same_entry(trade.get("entry_time"), entry_time)
            ]
            if not matching_trades:
                position["quantity"] = remaining_quantity
                result["open_position"] = position
                return result
            scale = remaining_quantity / original_quantity if original_quantity else 1.0
            for trade in matching_trades:
                for field in (
                    "pnl",
                    "profit",
                    "gross_profit",
                    "transaction_costs",
                    "slippage_cost",
                ):
                    if trade.get(field) is not None:
                        trade[field] = round(float(trade[field]) * scale, 2)
                if trade.get("quantity") is not None:
                    trade["quantity"] = remaining_quantity
            controls["remaining_quantity"] = 0
            controls["closed_entry_time"] = entry_time
            runtime["manual_trade_controls"] = controls
            return result
        if not feed_is_fresh:
            if isinstance(pending_exit, dict):
                matching_trades = [
                    trade for trade in trades
                    if same_entry(trade.get("entry_time"), entry_time)
                ]
                if matching_trades:
                    scale = (
                        remaining_quantity / original_quantity
                        if original_quantity
                        else 1.0
                    )
                    for trade in matching_trades:
                        for field in (
                            "pnl",
                            "profit",
                            "gross_profit",
                            "transaction_costs",
                            "slippage_cost",
                        ):
                            if trade.get(field) is not None:
                                trade[field] = round(float(trade[field]) * scale, 2)
                        if trade.get("quantity") is not None:
                            trade["quantity"] = remaining_quantity
                    controls["remaining_quantity"] = 0
                    controls["closed_entry_time"] = entry_time
                    controls.pop("pending_exit", None)
                    runtime["manual_trade_controls"] = controls
                    return result
                position["quantity"] = remaining_quantity
                result["open_position"] = position
                runtime["last_error"] = (
                    "Manual paper exit is waiting for a fresh Upstox quote."
                )
            elif position_matches:
                position["quantity"] = remaining_quantity
                result["open_position"] = position
            return result
        if not exit_reason:
            if position_matches:
                position["quantity"] = remaining_quantity
                result["open_position"] = position
            return result

        close_quantity = min(
            remaining_quantity,
            int((pending_exit or {}).get("quantity") or remaining_quantity),
        )
        if close_quantity <= 0:
            return result
        slippage_pct = float((config.get("parameters") or {}).get("slippage_pct", 0.0))
        market_exit_price = float(price)
        fill_price = market_exit_price * (
            1.0 - slippage_pct / 100.0
            if side == "LONG"
            else 1.0 + slippage_pct / 100.0
        )
        gross_pnl = (market_exit_price - entry_price) * direction * close_quantity
        slippage_cost = abs(fill_price - market_exit_price) * close_quantity
        transaction_costs = (
            (entry_price + market_exit_price) * close_quantity * commission_pct / 100
        )
        exit_time = _aware_utc(quote_time or datetime.now(timezone.utc).isoformat())
        manual_trade = {
            "type": "Long" if side == "LONG" else "Short",
            "entry_time": position.get("entry_time"),
            "exit_time": exit_time,
            "entry_price": entry_price,
            "exit_price": round(fill_price, 4),
            "quantity": close_quantity,
            "gross_profit": round(gross_pnl, 2),
            "transaction_costs": round(transaction_costs, 2),
            "slippage_cost": round(slippage_cost, 2),
            "pnl": round(gross_pnl - slippage_cost - transaction_costs, 2),
            "profit": round(gross_pnl - slippage_cost - transaction_costs, 2),
            "reason": exit_reason,
            "exit_reason": exit_reason,
            "price_provenance": "ACTUAL_UPSTOX_QUOTE",
            "manual_exit": True,
            "manual_action_id": action_id or controls.get("action_id"),
            "market_exit_price": market_exit_price,
        }
        trades = [
            trade for trade in trades
            if not same_entry(trade.get("entry_time"), entry_time)
        ]
        trades.append(manual_trade)
        result["trades"] = trades

        remaining_quantity -= close_quantity
        controls["remaining_quantity"] = remaining_quantity
        controls["realized_partial_pnl"] = (
            float(controls.get("realized_partial_pnl") or 0)
            + float(manual_trade["pnl"])
        )
        controls.pop("pending_exit", None)
        if remaining_quantity:
            position["quantity"] = remaining_quantity
            position["current_price"] = price
            position["unrealized_pnl"] = round(
                (price - entry_price) * direction * remaining_quantity
                - (entry_price + price) * remaining_quantity * commission_pct / 100,
                2,
            )
            result["open_position"] = position
        else:
            controls["closed_entry_time"] = entry_time
            controls.pop("target_price", None)
            controls.pop("stop_loss_price", None)
            controls.pop("target_pnl", None)
            controls.pop("stop_loss_pnl", None)
            result["open_position"] = None
        runtime["manual_trade_controls"] = controls
        return result

    async def _sync_live(
        self,
        db,
        strategy: StrategyConfig,
        instance: StrategyInstance,
        instrument: Instrument,
        open_position: dict[str, Any] | None,
        price: float,
        new_trades: list[dict[str, Any]],
        runtime: dict[str, Any],
        feed_is_fresh: bool,
    ) -> None:
        _reset_daily_pnl(runtime)
        pending = runtime.get("pending_order")
        if pending:
            await self._reconcile_live_order(db, strategy, instance, instrument, runtime, pending)
            return

        if not feed_is_fresh:
            runtime["live_armed_at"] = None
            runtime["last_error"] = (
                "Live market data is stale; new live entries are disabled until the feed is fresh "
                "and the strategy is explicitly resumed."
            )
            strategy.status = StrategyStatusEnum.PAUSED
            instance.status = StrategyStatusEnum.PAUSED
            _close_runtime_window(runtime, datetime.now(timezone.utc))
        if not settings.ENABLE_LIVE_TRADING:
            runtime["live_armed_at"] = None
            runtime["last_error"] = (
                "Live trading is disabled by the global kill switch; new entries are blocked."
            )
            strategy.status = StrategyStatusEnum.PAUSED
            instance.status = StrategyStatusEnum.PAUSED
            _close_runtime_window(runtime, datetime.now(timezone.utc))

        if instance.current_position != "FLAT":
            direction = 1 if instance.current_position == "LONG" else -1
            instance.unrealized_pnl = round(
                (price - float(instance.avg_entry_price or price))
                * direction
                * float(instance.position_qty or 0),
                2,
            )
            controls = dict(runtime.get("manual_trade_controls") or {})
            pending_manual_exit = controls.get("pending_exit")
            manual_reason = None
            if isinstance(pending_manual_exit, dict):
                manual_reason = str(pending_manual_exit.get("reason") or "Manual Exit")
            elif (
                controls.get("stop_loss_pnl") is not None
                and instance.unrealized_pnl <= -abs(float(controls["stop_loss_pnl"]))
            ):
                manual_reason = "Manual Stop Loss"
            elif (
                controls.get("target_pnl") is not None
                and instance.unrealized_pnl >= abs(float(controls["target_pnl"]))
            ):
                manual_reason = "Manual Target Exit"
            elif controls.get("stop_loss_price") is not None and (
                price <= float(controls["stop_loss_price"])
                if direction > 0
                else price >= float(controls["stop_loss_price"])
            ):
                manual_reason = "Manual Stop Loss"
            elif controls.get("target_price") is not None and (
                price >= float(controls["target_price"])
                if direction > 0
                else price <= float(controls["target_price"])
            ):
                manual_reason = "Manual Target Exit"
            if manual_reason:
                if not settings.ENABLE_LIVE_TRADING:
                    runtime.pop("manual_trade_controls", None)
                    runtime["last_error"] = (
                        "Manual live exit was cancelled because the live-trading kill switch is disabled."
                    )
                elif not feed_is_fresh:
                    runtime["last_error"] = (
                        "Manual live exit is waiting for a fresh Upstox quote."
                    )
                else:
                    quantity = min(
                        int(instance.position_qty or 0),
                        int((pending_manual_exit or {}).get("quantity") or instance.position_qty or 0),
                    )
                    if quantity > 0:
                        strategy.status = StrategyStatusEnum.PAUSED
                        instance.status = StrategyStatusEnum.PAUSED
                        runtime["live_armed_at"] = None
                        _close_runtime_window(runtime, datetime.now(timezone.utc))
                        await self._submit_live_order(
                            db,
                            strategy,
                            instance,
                            instrument,
                            runtime,
                            "SELL" if direction > 0 else "BUY",
                            quantity,
                            price,
                            "CLOSE",
                            str(instance.current_position),
                            None,
                            exit_reason=manual_reason,
                            manual_action_id=(
                                (pending_manual_exit or {}).get("action_id")
                                or controls.get("action_id")
                            ),
                        )
                        if runtime.get("pending_order"):
                            controls.pop("pending_exit", None)
                            runtime["manual_trade_controls"] = controls
                        else:
                            runtime.pop("manual_trade_controls", None)
                        return
            max_daily_loss = min(
                float(runtime.get("max_daily_loss", settings.LIVE_MAX_DAILY_LOSS)),
                settings.LIVE_MAX_DAILY_LOSS,
            )
            if (
                float(runtime.get("daily_pnl", 0)) + float(instance.unrealized_pnl or 0)
                <= -max_daily_loss
            ):
                strategy.status = StrategyStatusEnum.PAUSED
                instance.status = StrategyStatusEnum.PAUSED
                runtime["live_armed_at"] = None
                _close_runtime_window(runtime, datetime.now(timezone.utc))
                runtime["last_error"] = (
                    "Daily live-trading loss limit reached; new entries are disabled."
                )

        if open_position and instance.current_position == "FLAT":
            if (
                not feed_is_fresh
                or not settings.ENABLE_LIVE_TRADING
                or strategy.status != StrategyStatusEnum.RUNNING
                or not runtime.get("live_armed_at")
            ):
                return
            max_daily_loss = min(
                float(runtime.get("max_daily_loss", settings.LIVE_MAX_DAILY_LOSS)),
                settings.LIVE_MAX_DAILY_LOSS,
            )
            if float(runtime.get("daily_pnl", 0)) <= -max_daily_loss:
                strategy.status = StrategyStatusEnum.PAUSED
                instance.status = StrategyStatusEnum.PAUSED
                runtime["live_armed_at"] = None
                runtime["last_error"] = "Daily live-trading loss limit reached; new entries are disabled."
                return
            side = str(open_position.get("side") or "LONG").upper()
            order_side = "SELL" if side == "SHORT" else "BUY"
            quantity = int(runtime.get("quantity", 1))
            await self._submit_live_order(
                db,
                strategy,
                instance,
                instrument,
                runtime,
                order_side,
                quantity,
                price,
                "OPEN",
                side,
                float(open_position.get("stop_loss") or 0) or None,
            )
        elif not open_position and instance.current_position != "FLAT":
            side = "BUY" if instance.current_position == "SHORT" else "SELL"
            quantity = max(1, int(instance.position_qty or runtime.get("quantity", 1)))
            await self._submit_live_order(
                db,
                strategy,
                instance,
                instrument,
                runtime,
                side,
                quantity,
                price,
                "CLOSE",
                str(instance.current_position),
                None,
            )
        else:
            instance.unrealized_pnl = round(
                (price - float(instance.avg_entry_price or price))
                * (1 if instance.current_position == "LONG" else -1)
                * float(instance.position_qty or 0),
                2,
            )
        instance.status = strategy.status

    async def _submit_live_order(
        self,
        db,
        strategy: StrategyConfig,
        instance: StrategyInstance,
        instrument: Instrument,
        runtime: dict[str, Any],
        side: str,
        quantity: int,
        price: float,
        action: str,
        position_side: str,
        stop_loss: float | None,
        exit_reason: str | None = None,
        manual_action_id: str | None = None,
    ) -> None:
        client_order_id = uuid.uuid4().hex
        intent_id = f"INTENT-{uuid.uuid4().hex[:16]}"
        symbol = str((strategy.config_json or {}).get("symbol"))
        source = str((strategy.config_json or {}).get("source") or "pine")
        inst_type = "equity" if "NSE_EQ" in str(instrument.instrument_key or "") else "option"

        broker_exec = BrokerExecutionService()

        # Step 1: Pre-execution validation & safety checks
        try:
            broker_exec.validate_live_authorization(
                strategy_source=source,
                instrument_type=inst_type,
                symbol=symbol,
                quantity=quantity,
                price=price,
            )
        except BrokerExecutionError as exc:
            strategy.status = StrategyStatusEnum.PAUSED
            instance.status = StrategyStatusEnum.PAUSED
            runtime["live_armed_at"] = None
            runtime["last_error"] = str(exc)
            if action == "CLOSE" and str(exit_reason or "").startswith("Manual "):
                runtime.pop("manual_trade_controls", None)
            return

        signal_type = (
            SignalTypeEnum.LONG_EXIT
            if action == "CLOSE" and position_side == "LONG"
            else SignalTypeEnum.SHORT_EXIT
            if action == "CLOSE"
            else SignalTypeEnum.SHORT_ENTRY
            if position_side == "SHORT"
            else SignalTypeEnum.LONG_ENTRY
        )
        signal = await self._add_signal(
            db,
            instance,
            instrument,
            signal_type,
            price,
            f"Upstox live {action.lower()} signal; awaiting broker fill.",
            False,
            runtime.get("signal_provenance"),
        )

        # Step 2: Durable Intent Created BEFORE Network Request
        intent = BrokerOrderIntent(
            intent_id=intent_id,
            client_order_id=client_order_id,
            strategy_instance_id=instance.id,
            instrument_id=instrument.id,
            symbol=symbol,
            side=OrderSideEnum.BUY if side.upper() == "BUY" else OrderSideEnum.SELL,
            quantity=quantity,
            order_type="MARKET",
            limit_price=price,
            action=action,
            position_side=position_side,
            stop_loss=stop_loss,
            exit_reason=exit_reason or "Strategy signal",
        )
        order = await broker_exec.create_durable_intent(db, intent)

        # Step 3: Timeout-Safe Submission
        order = await broker_exec.submit_order_timeout_safe(db, order, symbol, price)

        if order.status == OrderStatusEnum.REJECTED.value:
            strategy.status = StrategyStatusEnum.PAUSED
            instance.status = StrategyStatusEnum.PAUSED
            runtime["live_armed_at"] = None
            runtime["last_error"] = order.message or "Order rejected by broker"
            if action == "CLOSE" and str(exit_reason or "").startswith("Manual "):
                runtime.pop("manual_trade_controls", None)
            return

        runtime["pending_order"] = {
            "broker_order_db_id": order.id,
            "broker_order_id": order.broker_order_id,
            "client_order_id": client_order_id,
            "action": action,
            "position_side": position_side,
            "quantity": quantity,
            "signal_id": signal.id,
            "submitted_at": datetime.now(timezone.utc).isoformat(),
            "reference_price": price,
            "stop_loss": stop_loss,
            "exit_reason": exit_reason or "Strategy signal",
            "manual_action_id": manual_action_id,
        }
        runtime["last_error"] = order.message if order.status == OrderStatusEnum.SUBMISSION_UNKNOWN.value else None

    async def _reconcile_live_order(
        self,
        db,
        strategy: StrategyConfig,
        instance: StrategyInstance,
        instrument: Instrument,
        runtime: dict[str, Any],
        pending: dict[str, Any],
    ) -> None:
        order = await db.get(BrokerOrder, int(pending["broker_order_db_id"]))
        if not order:
            raise RuntimeError("Pending live order state references a missing broker order.")
        if not pending.get("broker_order_id"):
            runtime.pop("pending_order", None)
            return
        try:
            result = await get_order_status(str(pending["broker_order_id"]))
        except UpstoxOrderError as exc:
            runtime["last_error"] = str(exc)
            return

        broker_status = str(result.get("status") or "").upper()
        order.status = broker_status or order.status
        order.filled_quantity = int(result.get("filled_quantity") or 0)
        order.avg_fill_price = float(
            result.get("average_price")
            or result.get("avg_price")
            or order.avg_fill_price
            or 0
        ) or None
        order.message = str(result.get("status_message") or result.get("message") or "") or None
        order.updated_at = datetime.now(timezone.utc)
        if broker_status in {"COMPLETE", "COMPLETED", "FILLED"}:
            if order.filled_quantity < 1 or not order.avg_fill_price or order.avg_fill_price <= 0:
                runtime["last_error"] = (
                    "Upstox reported a completed order without a valid filled quantity and "
                    "average fill price. The order remains pending for manual reconciliation."
                )
                return
            await self._apply_live_fill(
                db,
                instance,
                instrument,
                runtime,
                pending,
                order,
                order.filled_quantity,
                order.avg_fill_price,
            )
            runtime.pop("pending_order", None)
            runtime["last_error"] = None
        elif broker_status in {"REJECTED", "CANCELLED", "CANCELED"}:
            if order.filled_quantity:
                if not order.avg_fill_price or order.avg_fill_price <= 0:
                    runtime["last_error"] = (
                        f"Upstox {broker_status.lower()} an order with a partial fill but did "
                        "not return a valid average fill price. The order remains pending for "
                        "manual reconciliation."
                    )
                    return
                await self._apply_live_fill(
                    db,
                    instance,
                    instrument,
                    runtime,
                    pending,
                    order,
                    order.filled_quantity,
                    order.avg_fill_price,
                )
            strategy.status = StrategyStatusEnum.PAUSED
            instance.status = StrategyStatusEnum.PAUSED
            runtime["live_armed_at"] = None
            runtime["last_error"] = order.message or f"Upstox order {broker_status.lower()}."
            if str(pending.get("exit_reason") or "").startswith("Manual "):
                runtime.pop("manual_trade_controls", None)
            _close_runtime_window(runtime, datetime.now(timezone.utc))
            runtime.pop("pending_order", None)
        elif order.filled_quantity > 0:
            strategy.status = StrategyStatusEnum.PAUSED
            instance.status = StrategyStatusEnum.PAUSED
            runtime["live_armed_at"] = None
            runtime["last_error"] = (
                "Upstox order is partially filled and still active. New entries are disabled "
                "until the broker order reaches a terminal state."
            )
            _close_runtime_window(runtime, datetime.now(timezone.utc))

    async def _apply_live_fill(
        self,
        db,
        instance: StrategyInstance,
        instrument: Instrument,
        runtime: dict[str, Any],
        pending: dict[str, Any],
        order: BrokerOrder,
        fill_quantity: int,
        fill_price: float,
    ) -> None:
        fill_time = order.updated_at
        if fill_time is None:
            raise RuntimeError("The broker fill is missing its reconciliation timestamp.")
        fill_time = _aware_utc(fill_time)
        signal = await db.get(StrategySignal, int(pending["signal_id"]))
        if signal:
            signal.was_executed = True
            signal.execution_price = fill_price
            signal.execution_time = fill_time
        if pending["action"] == "OPEN":
            if instance.current_position != "FLAT":
                raise RuntimeError("Cannot apply a live entry fill while a position is already open.")
            instance.current_position = pending["position_side"]
            instance.position_qty = fill_quantity
            instance.avg_entry_price = fill_price
            instance.current_sl = pending.get("stop_loss")
            runtime["position_entry_time"] = fill_time.isoformat()
            runtime["position_entry_order_db_id"] = order.id
            return

        old_side = str(instance.current_position)
        current_quantity = int(instance.position_qty or 0)
        if old_side not in {"LONG", "SHORT"} or fill_quantity > current_quantity:
            raise RuntimeError(
                "Upstox exit fill quantity does not match the strategy's recorded open position."
            )
        direction = 1 if old_side == "LONG" else -1
        entry_price = float(instance.avg_entry_price or fill_price)
        gross_pnl = (fill_price - entry_price) * direction * fill_quantity

        # Calculate exact statutory charges for real broker trade
        exit_time = fill_time
        entry_time = runtime.get("position_entry_time")
        if not entry_time:
            raise RuntimeError("The broker position is missing its entry fill timestamp.")
        charges = ChargeCalculator.calculate_roundtrip(
            entry_side=old_side,
            quantity=fill_quantity,
            entry_price=entry_price,
            exit_price=fill_price,
            product="INTRADAY",
            instrument_type="equity",
            exchange="NSE",
            entry_time=entry_time,
            exit_time=exit_time,
        )
        net_pnl = gross_pnl - charges.total_charges

        db.add(
            BrokerTrade(
                trade_id=f"LIVE-{order.broker_order_id or order.client_order_id[:16]}",
                strategy_instance_id=instance.id,
                instrument_id=instrument.id,
                entry_order_id=runtime.get("position_entry_order_db_id"),
                exit_order_id=order.id,
                entry_time=_aware_utc(
                    entry_time
                ),
                exit_time=exit_time,
                side=old_side,
                quantity=fill_quantity,
                entry_price=entry_price,
                exit_price=fill_price,
                gross_pnl=round(gross_pnl, 2),
                total_charges=charges.total_charges,
                brokerage=charges.brokerage,
                stt=charges.stt,
                exchange_charges=charges.exchange_charges,
                gst=charges.gst,
                stamp_duty=charges.stamp_duty,
                sebi_charges=charges.sebi_charges,
                ipft_charges=charges.ipft_charges,
                charges_breakdown=charges.to_dict(),
                net_pnl=round(net_pnl, 2),
                exit_reason=str(pending.get("exit_reason") or "Strategy signal"),
            )
        )
        instance.realized_pnl = float(instance.realized_pnl or 0) + net_pnl
        runtime["daily_pnl"] = float(runtime.get("daily_pnl", 0)) + net_pnl
        instance.total_trades = int(instance.total_trades or 0) + 1
        instance.winning_trades = int(instance.winning_trades or 0) + int(net_pnl > 0)
        remaining_quantity = current_quantity - fill_quantity
        if remaining_quantity:
            instance.position_qty = remaining_quantity
            instance.unrealized_pnl = round(
                (
                    float(runtime.get("last_quote", {}).get("price") or fill_price)
                    - float(instance.avg_entry_price or fill_price)
                )
                * direction
                * remaining_quantity,
                2,
            )
        else:
            instance.current_position = "FLAT"
            instance.position_qty = 0
            instance.avg_entry_price = 0
            instance.current_sl = None
            instance.current_tp = None
            instance.unrealized_pnl = 0
            runtime.pop("position_entry_time", None)
            runtime.pop("position_entry_order_db_id", None)
            runtime.pop("manual_trade_controls", None)

    async def _add_signal(
        self,
        db,
        instance: StrategyInstance,
        instrument: Instrument,
        signal_type: SignalTypeEnum,
        price: float,
        notes: str,
        executed: bool,
        provenance: dict[str, Any] | None = None,
    ) -> StrategySignal:
        generated_at = datetime.now(timezone.utc)
        signal = StrategySignal(
            instance_id=instance.id,
            signal_type=signal_type,
            instrument_id=instrument.id,
            price=price,
            timestamp=generated_at,
            conditions_met=[],
            indicators_snapshot={
                "generated_at": generated_at.isoformat(),
                **(provenance or {}),
            },
            was_executed=executed,
            execution_price=price if executed else None,
            execution_time=generated_at if executed else None,
            notes=notes,
        )
        db.add(signal)
        await db.flush()
        instance.last_signal = signal_type
        instance.last_signal_time = signal.timestamp
        instance.last_signal_price = price
        return signal

    def _snapshot(
        self,
        strategy: StrategyConfig,
        instance: StrategyInstance,
        price: float,
        latest_bar,
        candles: list[dict[str, Any]],
        markers: list[dict[str, Any]],
        live_bar=None,
    ) -> dict[str, Any]:
        config = dict(strategy.config_json or {})
        runtime = config.get("runtime") or {}
        timestamp = pd.Timestamp(latest_bar.name)
        return {
            "type": "strategy_update",
            "strategy_id": strategy.id,
            "status": str(strategy.status.value if hasattr(strategy.status, "value") else strategy.status).lower(),
            "mode": config.get("mode", "paper"),
            "symbol": config.get("symbol"),
            "price": round(price, 2),
            "quote_timestamp": (runtime.get("last_quote") or {}).get("timestamp"),
            "pnl": {
                "realized": round(float(instance.realized_pnl or 0), 2),
                "unrealized": (
                    round(float(instance.unrealized_pnl), 2)
                    if instance.unrealized_pnl is not None
                    else None
                ),
                "total": (
                    round(
                        float(instance.realized_pnl or 0)
                        + float(instance.unrealized_pnl),
                        2,
                    )
                    if instance.unrealized_pnl is not None
                    else None
                ),
            },
            "position": {
                "side": instance.current_position,
                "quantity": float(instance.position_qty or 0),
                "entry_price": float(instance.avg_entry_price or 0),
                "stop_loss": instance.current_sl,
                "take_profit": instance.current_tp,
                "premium_entry_price": (
                    runtime.get("paper_position_snapshot", {}).get("premium_entry_price")
                ),
                "premium_current_price": (
                    runtime.get("paper_position_snapshot", {}).get("premium_current_price")
                ),
                "legs": runtime.get("paper_position_snapshot", {}).get("legs", []),
                "pricing_source": (
                    (runtime.get("paper_position_snapshot") or {}).get("pricing_source")
                    or (
                        "Theoretical Black-Scholes premium"
                        if config.get("source") == "algoverse"
                        else None
                    )
                ),
                "pricing_status": (
                    (runtime.get("paper_position_snapshot") or {}).get("pricing_status")
                ),
                "case_risk": (
                    {
                        "sl_type": ((runtime.get("paper_position_snapshot") or {}).get("engine_state") or {}).get("sl_type") or "pct",
                        "sl_pct": ((runtime.get("paper_position_snapshot") or {}).get("engine_state") or {}).get("sl_pct"),
                        "sl_pts": ((runtime.get("paper_position_snapshot") or {}).get("engine_state") or {}).get("sl_pts"),
                        "tp_type": ((runtime.get("paper_position_snapshot") or {}).get("engine_state") or {}).get("tp_type") or "pct",
                        "tp_pct": ((runtime.get("paper_position_snapshot") or {}).get("engine_state") or {}).get("tp_pct"),
                        "tp_pts": ((runtime.get("paper_position_snapshot") or {}).get("engine_state") or {}).get("tp_pts"),
                        "total_cost": ((runtime.get("paper_position_snapshot") or {}).get("engine_state") or {}).get("total_cost"),
                        "peak_pnl": ((runtime.get("paper_position_snapshot") or {}).get("engine_state") or {}).get("peak_pnl", 0.0),
                        "cost_protected": bool(((runtime.get("paper_position_snapshot") or {}).get("engine_state") or {}).get("cost_protected", False)),
                        "trailing_sl": ((runtime.get("paper_position_snapshot") or {}).get("engine_state") or {}).get("trailing_sl") or {
                            "enabled": bool(((config.get("strategy_config") or {}).get("features") or {}).get("trailing_stop_loss", False)),
                            "trail_when_pct": float(((config.get("strategy_config") or {}).get("features") or {}).get("trail_when_pct", 10.0)),
                            "trail_by_pct": float(((config.get("strategy_config") or {}).get("features") or {}).get("trail_by_pct", 5.0)),
                        },
                        "trailing_sl_active": bool(((runtime.get("paper_position_snapshot") or {}).get("engine_state") or {}).get("trailing_sl_active", False)),
                        "trailing_sl_pnl": ((runtime.get("paper_position_snapshot") or {}).get("engine_state") or {}).get("trailing_sl_pnl"),
                    }
                    if isinstance(runtime.get("paper_position_snapshot"), dict)
                    else None
                ),
            },
            "candle": {
                "time": int(timestamp.timestamp()),
                "open": float(latest_bar["open"]),
                "high": float(latest_bar["high"]),
                "low": float(latest_bar["low"]),
                "close": float(latest_bar["close"]),
                "volume": float(latest_bar.get("volume", 0) or 0),
            },
            "live_candle": {
                "time": int(pd.Timestamp(live_bar.name).timestamp()),
                "open": float(live_bar["open"]),
                "high": float(live_bar["high"]),
                "low": float(live_bar["low"]),
                "close": float(live_bar["close"]),
                "volume": float(live_bar.get("volume", 0) or 0),
            } if live_bar is not None else None,
            "last_error": runtime.get("last_error"),
            "history_revision": int(runtime.get("history_revision", 0)),
            "trades": int(instance.total_trades or 0),
            "win_rate": round(
                float(instance.winning_trades or 0)
                / max(1, int(instance.total_trades or 0)) * 100,
                1,
            ),
            "last_update": datetime.now(timezone.utc).isoformat(),
            "candles": candles,
            "markers": markers,
        }

    async def _set_runtime_error(self, strategy_id: int, message: str) -> None:
        async with AsyncSessionLocal() as db:
            strategy = await db.get(StrategyConfig, strategy_id)
            if not strategy:
                return
            config = dict(strategy.config_json or {})
            runtime = dict(config.get("runtime") or {})
            runtime["last_error"] = message
            config["runtime"] = runtime
            strategy.config_json = config
            await db.commit()


strategy_runtime = StrategyRuntimeService()
