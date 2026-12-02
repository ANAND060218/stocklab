"""Strategy deployment, lifecycle controls, and live monitoring APIs."""

import json
import math
import inspect
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import settings
from backend.app.core.db import get_db
from backend.app.execution.strategy_runtime import (
    _paper_trade_counts_toward_realized,
    strategy_runtime,
)
from backend.app.market_data.upstox_feed import upstox_market_feed
from backend.app.market_data.upstox_history import INSTRUMENT_KEYS
from backend.app.market_data.upstox_charges import (
    UpstoxChargesClient,
    UpstoxChargesError,
)
from backend.app.models import (
    BrokerOrder,
    BrokerTrade,
    Candle,
    Instrument,
    PaperOrder,
    PaperOrderFill,
    PaperPosition,
    PaperTrade,
    PositionStatusEnum,
    StrategyConfig,
    StrategyInstance,
    StrategySignal,
    StrategyStatusEnum,
    TimeframeEnum,
)
from backend.app.strategies.canonical_schema import validate_canonical_strategy
from pine_strategy_engine import PineBacktester

router = APIRouter()
IST = ZoneInfo("Asia/Kolkata")


def _ist_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    aware = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
    return aware.astimezone(IST).isoformat()


def _is_manual_paper_trade(trade: PaperTrade) -> bool:
    exit_reason = getattr(trade, "exit_reason", None)
    reason = getattr(exit_reason, "value", exit_reason)
    return bool((trade.exit_indicators or {}).get("manual_exit")) or str(reason).lower() == "manual"


def _paper_trade_iso(trade: PaperTrade, value: datetime | None) -> str | None:
    if (
        value is not None
        and value.tzinfo is None
        and str(trade.trade_id or "").startswith("STRAT-")
        and not (trade.meta or {}).get("timestamps_normalized_utc")
        and _is_manual_paper_trade(trade)
    ):
        return value.replace(tzinfo=IST).isoformat()
    return _ist_iso(value)


def _paper_trade_leg_details(trade: PaperTrade) -> list[dict[str, Any]]:
    exit_time = _paper_trade_iso(trade, trade.exit_time)
    exit_reason = getattr(trade.exit_reason, "value", trade.exit_reason)
    stored_legs = (
        [dict(leg) for leg in trade.entry_indicators if isinstance(leg, dict)]
        if isinstance(trade.entry_indicators, list)
        else []
    )
    leg_id = trade.leg_id
    if leg_id is not None:
        matching_legs = [
            leg for leg in stored_legs
            if str(leg.get("leg_id")) == str(leg_id)
        ]
        if matching_legs:
            stored_legs = matching_legs[:1]
        else:
            stored_legs = []

    if not stored_legs and (trade.parent_trade_id or leg_id is not None):
        stored_legs = [{
            "leg_id": leg_id,
            "action": getattr(trade.side, "value", trade.side),
            "qty": float(trade.quantity or 0),
            "trading_symbol": trade.trading_symbol,
            "instrument_key": trade.instrument_key,
            "option_type": trade.option_type,
            "strike": trade.strike,
            "expiry": trade.expiry,
            "pnl": float(trade.net_pnl or 0),
            "exit_fill": {
                "fill_price": float(trade.exit_price or 0),
                "fill_price_provenance": trade.price_provenance,
            },
        }]

    for leg in stored_legs:
        if leg_id is None and len(stored_legs) > 1:
            continue
        leg["exit_time"] = exit_time
        leg["exit_reason"] = exit_reason
        exit_fill = leg.get("exit_fill")
        exit_fill = dict(exit_fill) if isinstance(exit_fill, dict) else {}
        if exit_time:
            exit_fill["market_quote_timestamp"] = exit_time
        leg["exit_fill"] = exit_fill
    return stored_legs


def _candle_epoch(value: datetime) -> int:
    aware = value.replace(tzinfo=IST) if value.tzinfo is None else value.astimezone(IST)
    return int(aware.timestamp())


def _paper_order_pricing_source(
    fills: list[PaperOrderFill],
    default: str | None,
) -> str | None:
    provenances = set()
    for fill in fills:
        if not fill.notes:
            continue
        try:
            metadata = json.loads(fill.notes)
        except json.JSONDecodeError:
            continue
        if isinstance(metadata, dict):
            provenances.add(metadata.get("market_price_provenance"))
    has_actual = "ACTUAL_UPSTOX_QUOTE" in provenances
    has_theoretical = "THEORETICAL" in provenances
    if has_actual and has_theoretical:
        return "Mixed actual and theoretical option quotes"
    if has_actual:
        return "Actual Upstox option quotes"
    if has_theoretical:
        return "Theoretical Black-Scholes premium"
    return default


def _open_parent_order_ids(
    orders: list[PaperOrder], open_order_ids: set[int]
) -> set[str]:
    return {
        str(order.parent_order_id)
        for order in orders
        if order.id in open_order_ids and order.parent_order_id
    }


def _paper_order_group_pricing_source(
    child_orders: list[PaperOrder],
) -> str | None:
    provenances = {
        str(order.pricing_provenance)
        for order in child_orders
        if order.pricing_provenance
    }
    if "ACTUAL_BID_ASK" in provenances and "ACTUAL_LTP_ESTIMATE" in provenances:
        return "Mixed Upstox bid/ask and last-traded-price estimates"
    if "ACTUAL_BID_ASK" in provenances:
        return "Actual Upstox bid/ask quotes"
    if "ACTUAL_LTP_ESTIMATE" in provenances:
        return "Upstox last traded price estimate"
    if "HISTORICAL_OHLC_ESTIMATE" in provenances:
        return "Historical candle estimate"
    return None


def _paper_order_group_legs(
    child_orders: list[PaperOrder],
    live_legs: list[dict[str, Any]],
    is_open_position: bool,
) -> list[dict[str, Any]]:
    live_legs_by_id = {
        str(leg.get("leg_id")): leg
        for leg in live_legs
        if leg.get("leg_id") is not None
    }
    details = []
    actual_provenances = {
        "ACTUAL_UPSTOX_QUOTE",
        "ACTUAL_BID_ASK",
        "ACTUAL_LTP_ESTIMATE",
    }
    for child in child_orders:
        live_leg = live_legs_by_id.get(str(child.leg_id))
        leg_is_open = bool(
            is_open_position and live_leg and live_leg.get("exit_reason") is None
        )
        current_price = (
            live_leg.get("current_premium")
            if leg_is_open and live_leg
            else None
        )
        open_quantity = (
            float(live_leg.get("qty") or child.remaining_quantity or 0)
            if leg_is_open and live_leg
            else 0.0
        )
        fill_price = (
            float(child.avg_fill_price)
            if child.avg_fill_price is not None
            else None
        )
        provenance = str(child.pricing_provenance or "")
        unrealized_pnl = None
        if (
            leg_is_open
            and current_price is not None
            and fill_price is not None
            and provenance in actual_provenances
        ):
            direction = (
                1
                if str(getattr(child.side, "value", child.side)).upper() == "BUY"
                else -1
            )
            unrealized_pnl = round(
                (float(current_price) - fill_price) * open_quantity * direction,
                2,
            )
        details.append({
            "leg_id": child.leg_id,
            "segment": "Option" if child.option_type else "Underlying",
            "action": getattr(child.side, "value", child.side),
            "trading_symbol": child.trading_symbol,
            "contract": child.trading_symbol
            or child.instrument_key
            or f"{child.strike}{child.option_type or ''}",
            "strike": child.strike,
            "option_type": child.option_type,
            "expiry": child.expiry,
            "quantity": float(child.quantity or 0),
            "open_quantity": open_quantity,
            "market_price": child.market_price,
            "market_price_provenance": provenance or None,
            "fill_price": fill_price,
            "fill_price_provenance": provenance or None,
            "current_price": current_price,
            "current_price_provenance": (
                live_leg.get("current_premium_provenance")
                if leg_is_open and live_leg
                else None
            ),
            "current_quote_timestamp": (
                live_leg.get("current_quote_timestamp")
                if leg_is_open and live_leg
                else None
            ),
            "unrealized_pnl": unrealized_pnl,
            "position_status": "open" if leg_is_open else "closed",
            "instrument_key": child.instrument_key or (live_leg.get("instrument_key") if live_leg else None),
            "lot_size": int(getattr(child, "lot_size", None) or (live_leg.get("lot_size") if live_leg else 1) or 1),
            "sl_type": live_leg.get("sl_type") if leg_is_open and live_leg else None,
            "sl_pct": live_leg.get("sl_pct") if leg_is_open and live_leg else None,
            "sl_pts": live_leg.get("sl_pts") if leg_is_open and live_leg else None,
            "tp_type": live_leg.get("tp_type") if leg_is_open and live_leg else None,
            "tp_pct": live_leg.get("tp_pct") if leg_is_open and live_leg else None,
            "tp_pts": live_leg.get("tp_pts") if leg_is_open and live_leg else None,
            "manual_control": live_leg.get("manual_control") if leg_is_open and live_leg else None,
            "bid": child.bid_at_order,
            "ask": child.ask_at_order,
            "slippage": float(child.slippage or 0),
        })
    return details


def _paper_order_leg_details(
    fills: list[PaperOrderFill],
    live_legs: list[dict[str, Any]] | None = None,
    pricing_source: str | None = None,
    closed_leg_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    details = []
    live_legs = live_legs or []
    closed_leg_ids = closed_leg_ids or set()
    for index, fill in enumerate(fills):
        leg_metadata: dict[str, Any] = {}
        warning = None
        if fill.notes:
            try:
                parsed = json.loads(fill.notes)
                if isinstance(parsed, dict):
                    leg_metadata = parsed
                else:
                    warning = "Stored leg metadata is not an object."
            except json.JSONDecodeError:
                warning = "Stored leg metadata could not be decoded."
        leg_id = leg_metadata.get("leg_id")
        live_leg = (
            next(
                (
                    item for item in live_legs
                    if str(item.get("leg_id", "")) == str(leg_id)
                ),
                None,
            )
            if leg_id is not None
            else live_legs[index] if index < len(live_legs) else None
        )
        item = {
            **leg_metadata,
            "quantity": float(fill.fill_quantity),
            "fill_price": float(fill.fill_price),
            "fill_timestamp": _ist_iso(fill.fill_timestamp),
        }
        if warning:
            item["details_warning"] = warning
        if live_leg:
            try:
                item["open_quantity"] = float(live_leg.get("qty") or 0)
            except (TypeError, ValueError):
                item["open_quantity"] = 0.0
            current_price = live_leg.get("current_premium")
            try:
                current_price = float(current_price)
            except (TypeError, ValueError):
                current_price = None
            if current_price is not None and math.isfinite(current_price):
                item["current_price"] = current_price
                if item.get("market_price_provenance") == "ACTUAL_UPSTOX_QUOTE":
                    action = str(item.get("action") or live_leg.get("action") or "BUY").upper()
                    multiplier = 1.0 if action == "BUY" else -1.0
                    item["unrealized_pnl"] = round(
                        (current_price - float(fill.fill_price))
                        * item["open_quantity"]
                        * multiplier,
                        2,
                    )
                else:
                    item["unrealized_pnl"] = None
                    item["pnl_unavailable_reason"] = (
                        "Entry premium was not recorded from an actual Upstox quote."
                    )
                item["current_quote_timestamp"] = live_leg.get("current_quote_timestamp")
                item["current_price_provenance"] = (
                    live_leg.get("current_premium_provenance")
                    or pricing_source
                    or "Unspecified"
                )
        elif leg_id is not None and str(leg_id) in closed_leg_ids:
            item["open_quantity"] = 0.0
            item["position_status"] = "closed"
        details.append(item)

    if not fills:
        for index, live_leg in enumerate(live_legs):
            try:
                fill_price = float(
                    live_leg.get("entry_fill_price")
                    or live_leg.get("entry_market_price")
                    or live_leg.get("entry_premium")
                    or 0
                )
                quantity = float(live_leg.get("qty") or 0)
                current_price = float(live_leg.get("current_premium"))
            except (TypeError, ValueError):
                continue
            if (
                not math.isfinite(fill_price)
                or not math.isfinite(quantity)
                or not math.isfinite(current_price)
                or fill_price <= 0
                or quantity <= 0
            ):
                continue
            action = str(live_leg.get("action") or "BUY").upper()
            multiplier = 1.0 if action == "BUY" else -1.0
            item = {
                "leg_index": index,
                "leg_id": live_leg.get("leg_id", index + 1),
                "segment": live_leg.get("segment"),
                "action": action,
                "option_type": live_leg.get("option_type"),
                "strike": live_leg.get("strike"),
                "strike_selection": live_leg.get("strike_selection"),
                "instrument_key": live_leg.get("instrument_key"),
                "trading_symbol": live_leg.get("trading_symbol"),
                "expiry": live_leg.get("expiry"),
                "lots": live_leg.get("lots"),
                "lot_size": live_leg.get("lot_size"),
                "quantity": quantity,
                "market_price": live_leg.get("entry_market_price"),
                "market_price_provenance": live_leg.get(
                    "entry_market_price_provenance"
                ),
                "fill_price": fill_price,
                "fill_price_provenance": live_leg.get(
                    "entry_fill_price_provenance"
                ),
                "current_price": current_price,
                "current_price_provenance": (
                    live_leg.get("current_premium_provenance")
                    or pricing_source
                    or "Unspecified"
                ),
                "current_quote_timestamp": live_leg.get("current_quote_timestamp"),
            }
            if live_leg.get("entry_market_price_provenance") == "ACTUAL_UPSTOX_QUOTE":
                item["unrealized_pnl"] = round(
                    (current_price - fill_price) * quantity * multiplier,
                    2,
                )
            else:
                item["unrealized_pnl"] = None
                item["pnl_unavailable_reason"] = (
                    "Entry premium was not recorded from an actual Upstox quote."
                )
            details.append(item)
    return details


PINE_STRATEGIES = {
    "pine_ema_supertrend": (
        "EMA 9/21 + Supertrend + RSI + VWAP",
        "EMA crossover, Supertrend, RSI and VWAP confirmation with ATR stops.",
    ),
    "orb_15m": (
        "15-Minute Opening Range Breakout",
        "Opening range breakout with RSI confirmation and ATR risk controls.",
    ),
    "cpr_momentum": (
        "CPR + 20 EMA Breakout",
        "Central Pivot Range breakout with EMA and RSI confirmation.",
    ),
    "bollinger_rsi": (
        "Bollinger Bands + RSI",
        "Bollinger mean-reversion entries with RSI confirmation.",
    ),
    "macd_supertrend": (
        "MACD + Supertrend",
        "MACD momentum cross with Supertrend trend confirmation.",
    ),
}


class DeployStrategyRequest(BaseModel):
    source: Literal["pine", "algoverse"]
    mode: Literal["paper", "live"] = "paper"
    strategy: str | None = None
    symbol: str | None = None
    timeframe: str | None = None
    capital: float = Field(default=100_000, gt=0, le=100_000_000)
    execution_mode: str = "underlying"
    parameters: dict[str, Any] = Field(default_factory=dict)
    strategy_config: dict[str, Any] = Field(default_factory=dict)
    name: str | None = Field(default=None, max_length=100)
    quantity: int = Field(default=1, ge=1, le=100_000)
    max_daily_loss: float = Field(default=1_000, gt=0, le=100_000_000)
    confirm_live: bool = False
    backtest_summary: dict[str, Any] = Field(default_factory=dict)


class StrategyControlRequest(BaseModel):
    confirm_live: bool = False


class ManualPositionActionRequest(BaseModel):
    action: Literal["exit", "set_protection", "clear_protection", "update_trade_risk"]
    scope: Literal["position", "leg", "case"] = "position"
    leg_id: str | int | None = None
    quantity: int | None = Field(default=None, gt=0, le=100_000)
    target_price: float | None = Field(default=None, gt=0)
    stop_loss_price: float | None = Field(default=None, gt=0)
    target_pnl: float | None = Field(default=None, gt=0)
    stop_loss_pnl: float | None = Field(default=None, gt=0)
    sl_type: Literal["pct", "pts"] | None = None
    sl_pct: float | None = Field(default=None, ge=0, le=1000)
    sl_pts: float | None = Field(default=None, ge=0)
    tp_type: Literal["pct", "pts"] | None = None
    tp_pct: float | None = Field(default=None, ge=0, le=5000)
    tp_pts: float | None = Field(default=None, ge=0)
    trailing_sl_enabled: bool | None = None
    trail_when_pct: float | None = Field(default=None, gt=0, le=1000)
    trail_by_pct: float | None = Field(default=None, gt=0, le=1000)
    confirm_live: bool = False


class StrategyDefinitionRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    strategy: dict[str, Any]


class PaperConfigurationUpdateRequest(BaseModel):
    configuration: dict[str, Any]


def _status(value: Any) -> str:
    return str(value.value if hasattr(value, "value") else value).lower()


def _require_deployed(strategy: StrategyConfig) -> dict[str, Any]:
    config = dict(strategy.config_json or {})
    runtime = config.get("runtime") or {}
    if not runtime.get("deployed"):
        raise HTTPException(
            status_code=409,
            detail="This is a saved strategy configuration, not a deployed live-data strategy. "
            "Deploy it from a backtest first.",
        )
    return config


def _deployment_settings(config: dict[str, Any]) -> dict[str, Any]:
    runtime = config.get("runtime") or {}
    strategy_config = dict(config.get("strategy_config") or {})
    strategy_config.pop("run_name", None)
    return {
        "source": config.get("source"),
        "mode": config.get("mode"),
        "symbol": config.get("symbol"),
        "timeframe": config.get("timeframe"),
        "capital": config.get("capital"),
        "strategy": config.get("strategy"),
        "execution_mode": config.get("execution_mode"),
        "parameters": config.get("parameters") or {},
        "strategy_config": strategy_config,
        "quantity": runtime.get("quantity"),
        "max_daily_loss": runtime.get("max_daily_loss"),
    }


def _paper_configuration(config: dict[str, Any]) -> dict[str, Any]:
    if config.get("source") == "algoverse":
        return deepcopy(config.get("strategy_config") or {})
    return {
        "strategy": config.get("strategy"),
        "symbol": config.get("symbol"),
        "timeframe": config.get("timeframe"),
        "capital": config.get("capital"),
        "execution_mode": config.get(
            "execution_mode",
            config.get("backtest_execution", "underlying"),
        ),
        "parameters": deepcopy(config.get("parameters") or {}),
    }


def _paper_configuration_edit_blocker(
    config: dict[str, Any],
    strategy: StrategyConfig,
    instance: StrategyInstance,
    has_open_positions: bool,
) -> str | None:
    if str(config.get("mode") or "").lower() != "paper":
        return "Only paper strategy configurations can be edited here."
    if _status(strategy.status) == "running" or _status(instance.status) == "running":
        return "Pause the strategy before editing its configuration."
    if has_open_positions or str(instance.current_position or "FLAT").upper() != "FLAT":
        return "Close all open paper positions before editing the configuration."
    return None


def _paper_margin_instruments(
    positions: list[PaperPosition],
    orders: list[PaperOrder],
    product: str,
) -> tuple[list[dict[str, Any]], str | None]:
    orders_by_id = {order.id: order for order in orders}
    instruments = []
    for index, position in enumerate(positions, start=1):
        order = orders_by_id.get(position.entry_order_id)
        position_key = str(position.instrument_key or "")
        order_key = str(order.instrument_key or "") if order else ""
        if position_key and order_key and position_key != order_key:
            return [], f"Open leg {position.leg_id or index} has mismatched position and order contracts."
        instrument_key = position_key or order_key
        leg_id = position.leg_id or (order.leg_id if order else None)
        if (
            position.leg_id is not None
            and order
            and order.leg_id is not None
            and str(position.leg_id) != str(order.leg_id)
        ):
            return [], f"Open leg {leg_id} has mismatched position and order leg identifiers."
        try:
            quantity_value = float(position.quantity)
            quantity = int(quantity_value)
            lot_size = int(order.lot_size) if order and order.lot_size else None
        except (TypeError, ValueError):
            return [], f"Open leg {leg_id or index} has invalid quantity or lot-size data."
        if not math.isfinite(quantity_value) or quantity_value != quantity or quantity <= 0:
            return [], f"Open leg {leg_id or index} has an invalid quantity."
        if (
            not instrument_key
            or instrument_key.count("|") != 1
            or (leg_id is None and (len(positions) > 1 or position.option_type))
        ):
            return [], (
                f"Open leg {leg_id or index} is missing a verified Upstox contract, "
                "or leg identifier; whole-basket margin cannot be quoted."
            )
        if position.option_type and (
            not instrument_key.startswith(("NSE_FO|", "BSE_FO|"))
            or lot_size is None
            or lot_size <= 0
            or quantity % lot_size
        ):
            return [], (
                f"Open option leg {leg_id} has invalid contract or lot-size data; "
                "whole-basket margin cannot be quoted."
            )
        side = str(getattr(position.side, "value", position.side)).upper()
        if side not in {"BUY", "SELL"}:
            return [], f"Open leg {leg_id} has an invalid transaction side."
        instruments.append({
            "instrument_key": instrument_key,
            "quantity": quantity,
            "product": product,
            "transaction_type": side,
            **({"lot_size": lot_size} if lot_size else {}),
        })
    return instruments, None


def _close_active_window(runtime: dict[str, Any], now: datetime) -> None:
    windows = list(runtime.get("trading_windows") or [])
    if windows and windows[-1].get("end") is None:
        windows[-1] = {**windows[-1], "end": now.isoformat()}
    runtime["trading_windows"] = windows


async def _load_instance(db: AsyncSession, strategy_id: int) -> StrategyInstance | None:
    return (
        await db.execute(
            select(StrategyInstance)
            .where(StrategyInstance.strategy_id == strategy_id)
            .order_by(StrategyInstance.id.desc())
        )
    ).scalars().first()


_PINE_RUNTIME_ARGUMENTS = {
    "strategy_type",
    "execution_mode",
    "initial_capital",
    "live_start_time",
    "live_windows",
    "live_timeframe",
}
_PINE_PARAMETER_DEFAULTS = {
    name: parameter.default
    for name, parameter in inspect.signature(PineBacktester.__init__).parameters.items()
    if name not in {"self", *_PINE_RUNTIME_ARGUMENTS}
}
_PINE_PARAMETER_DEFAULTS["slippage_pct"] = 0.0


def _validate_pine_parameters(parameters: dict[str, Any]) -> str | None:
    unsupported = set(parameters) - set(_PINE_PARAMETER_DEFAULTS)
    if unsupported:
        return f"Unsupported Pine parameters: {', '.join(sorted(unsupported))}."

    positive_integers = {
        "ema_fast", "ema_slow", "st_atr_len", "rsi_len", "atr_len",
        "max_trades_per_day", "max_consecutive_losses",
    }
    hour_parameters = {"start_hour", "last_entry_hour", "exit_hour"}
    minute_parameters = {"start_min", "last_entry_min", "exit_min"}
    for name, value in parameters.items():
        default = _PINE_PARAMETER_DEFAULTS[name]
        if name == "days_of_week":
            if (
                not isinstance(value, list)
                or any(type(day) is not int or not 0 <= day <= 6 for day in value)
                or len(set(value)) != len(value)
            ):
                return (
                    "Pine parameter days_of_week must be a duplicate-free list of "
                    "weekday numbers from 0 (Monday) to 6 (Sunday)."
                )
            continue
        if isinstance(default, bool):
            if type(value) is not bool:
                return f"Pine parameter {name} must be a boolean."
        elif isinstance(default, int):
            if type(value) is not int:
                return f"Pine parameter {name} must be an integer."
            if name in positive_integers and value <= 0:
                return f"Pine parameter {name} must be greater than zero."
            if name in hour_parameters and not 0 <= value <= 23:
                return f"Pine parameter {name} must be between 0 and 23."
            if name in minute_parameters and not 0 <= value <= 59:
                return f"Pine parameter {name} must be between 0 and 59."
        elif isinstance(default, float):
            if type(value) not in {int, float} or not math.isfinite(float(value)):
                return f"Pine parameter {name} must be a finite number."
            if value < 0:
                return f"Pine parameter {name} cannot be negative."
            if name in {"st_factor", "sl_mult", "rr_ratio", "trail_mult"} and value <= 0:
                return f"Pine parameter {name} must be greater than zero."
        if name.startswith("rsi_") and not 0 <= value <= 100:
            return f"Pine parameter {name} must be between 0 and 100."

    if parameters.get("ema_fast", _PINE_PARAMETER_DEFAULTS["ema_fast"]) >= parameters.get(
        "ema_slow", _PINE_PARAMETER_DEFAULTS["ema_slow"]
    ):
        return "Pine parameter ema_fast must be less than ema_slow."
    for lower, upper in (("rsi_buy_min", "rsi_buy_max"), ("rsi_sell_min", "rsi_sell_max")):
        if parameters.get(lower, _PINE_PARAMETER_DEFAULTS[lower]) > parameters.get(
            upper, _PINE_PARAMETER_DEFAULTS[upper]
        ):
            return f"Pine parameter {lower} must not exceed {upper}."
    return None


@router.get("/catalog")
async def strategy_catalog():
    """Strategies that can be deployed from the backtest tools."""
    return [
        {
            "id": strategy_id,
            "name": name,
            "description": description,
            "source": "pine",
        }
        for strategy_id, (name, description) in PINE_STRATEGIES.items()
    ]


@router.get("/saved")
async def list_saved_strategies(db: AsyncSession = Depends(get_db)):
    """List all saved editable strategy definitions (templates/configs) from sl_strategies."""
    try:
        stmt = select(StrategyConfig).order_by(StrategyConfig.id.desc())
        rows = (await db.execute(stmt)).scalars().all()
        result = []
        for s in rows:
            cfg = s.config_json
            if isinstance(cfg, str):
                try:
                    cfg = json.loads(cfg)
                except Exception:
                    cfg = {}
            elif not isinstance(cfg, dict):
                cfg = {}

            created = (
                s.created_at.isoformat()
                if hasattr(s.created_at, "isoformat")
                else (str(s.created_at) if s.created_at else None)
            )
            updated = (
                s.updated_at.isoformat()
                if hasattr(s.updated_at, "isoformat")
                else (str(s.updated_at) if s.updated_at else None)
            )

            result.append({
                "id": s.id,
                "name": s.name,
                "description": s.description or "",
                "created_at": created,
                "updated_at": updated,
                "schema_version": cfg.get("schema_version", 1),
                "instrument": cfg.get("instrument", ""),
                "timeframe": cfg.get("timeframe", ""),
            })
        return result
    except Exception as exc:
        import traceback
        import logging
        logging.getLogger(__name__).error("Error in list_saved_strategies: %s\n%s", exc, traceback.format_exc())
        raise HTTPException(status_code=500, detail=f"Failed to load saved strategies: {exc}")


def _validated_definition(request: StrategyDefinitionRequest) -> dict[str, Any]:
    result = validate_canonical_strategy(request.strategy)
    if not result["execution_ready"]:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "STRATEGY_NOT_EXECUTION_READY",
                "issues": result.get("issues", []),
                "warnings": result.get("warnings", []),
            },
        )
    return dict(result["normalized_config"])


@router.post("/save", status_code=201)
async def save_strategy_definition(
    request: StrategyDefinitionRequest,
    db: AsyncSession = Depends(get_db),
):
    """Persist an editable strategy definition without deploying it."""
    config = _validated_definition(request)
    strategy = StrategyConfig(
        name=request.name,
        description=request.description,
        strategy_type=config.get("strategy_type", "intraday"),
        config_json=config,
        indicators_config=config.get("indicator_config", []),
        default_instruments=[config["instrument"]],
        allowed_timeframes=[config["timeframe"]],
        virtual_capital=float(config.get("capital") or 100000),
        status=StrategyStatusEnum.STOPPED,
    )
    db.add(strategy)
    await db.commit()
    await db.refresh(strategy)
    return {
        "id": strategy.id,
        "name": strategy.name,
        "schema_version": config.get("schema_version", 1),
        "strategy": config,
        "deployed": False,
    }


@router.post("/deploy", status_code=201)
async def deploy_strategy(
    request: DeployStrategyRequest,
    db: AsyncSession = Depends(get_db),
):
    """Deploy a completed backtest configuration as paper or explicitly armed live strategy."""
    if not settings.UPSTOX_ACCESS_TOKEN:
        raise HTTPException(
            status_code=503,
            detail="UPSTOX_ACCESS_TOKEN is not configured. Live Upstox data is required for deployment.",
        )

    if request.source == "pine":
        if request.strategy not in PINE_STRATEGIES:
            raise HTTPException(status_code=400, detail="Choose a supported Pine backtest strategy.")
        parameter_error = _validate_pine_parameters(request.parameters)
        if parameter_error:
            raise HTTPException(status_code=422, detail=parameter_error)
        symbol = (request.symbol or "").strip().upper()
        timeframe = request.timeframe or "5m"
        if timeframe not in {item.value for item in TimeframeEnum}:
            raise HTTPException(
                status_code=400,
                detail=f"Live strategy candles do not support timeframe {timeframe}.",
            )
        if symbol not in INSTRUMENT_KEYS:
            raise HTTPException(
                status_code=400,
                detail=f"No Upstox historical instrument key is configured for {symbol}.",
            )
        if request.execution_mode not in {"underlying", "options_atm"}:
            raise HTTPException(status_code=400, detail="Unsupported backtest execution mode.")
        if request.mode == "live":
            if not settings.ENABLE_LIVE_TRADING:
                raise HTTPException(
                    status_code=403,
                    detail="Broker orders are disabled. Set ENABLE_LIVE_TRADING=true after reviewing safeguards.",
                )
            if not request.confirm_live:
                raise HTTPException(
                    status_code=400,
                    detail="Explicit confirmation is required to arm real Upstox orders.",
                )
            if request.execution_mode != "underlying":
                raise HTTPException(
                    status_code=400,
                    detail="Real execution currently supports underlying NSE cash-equity strategies only.",
                )
            if not INSTRUMENT_KEYS[symbol].startswith("NSE_EQ|"):
                raise HTTPException(
                    status_code=400,
                    detail=f"Real execution is not configured for {symbol}; choose a supported NSE cash equity.",
                )
        title, description = PINE_STRATEGIES[request.strategy]
        strategy_config: dict[str, Any] = {
            "strategy": request.strategy,
            "symbol": symbol,
            "timeframe": timeframe,
            "capital": request.capital,
            "backtest_execution": request.execution_mode,
            "parameters": request.parameters,
        }
    else:
        strategy_config = dict(request.strategy_config)
        symbol = str(strategy_config.get("instrument") or request.symbol or "").strip().upper()
        timeframe = str(strategy_config.get("timeframe") or request.timeframe or "5m")
        if not symbol or symbol not in INSTRUMENT_KEYS:
            raise HTTPException(
                status_code=400,
                detail=f"No Upstox historical instrument key is configured for {symbol or 'the selected instrument'}.",
            )
        if timeframe not in {item.value for item in TimeframeEnum}:
            raise HTTPException(
                status_code=400,
                detail=f"Live strategy candles do not support timeframe {timeframe}.",
            )
        if request.mode == "live":
            raise HTTPException(
                status_code=400,
                detail="Live broker orders for multi-leg Algoverse strategies are not supported yet. "
                "Deploy it in paper mode; no estimated option price will ever be sent to Upstox.",
            )
        strategy_config["instrument"] = symbol
        strategy_config["timeframe"] = timeframe
        strategy_config["capital"] = request.capital
        title = str(strategy_config.get("run_name") or "Algoverse Strategy")
        description = (
            "Algoverse paper entries, marks, and engine-driven exits use fresh Upstox option "
            "quotes. Paper fills apply configured slippage and estimated charges; results are "
            "not broker-executed fills."
        )

    now = datetime.now(timezone.utc)
    base_name = (request.name or f"{title} · {symbol} · {now.strftime('%Y%m%d-%H%M%S')}")[:100]
    name = base_name
    suffix = 2
    while await db.scalar(select(StrategyConfig.id).where(StrategyConfig.name == name)):
        suffix_text = f" ({suffix})"
        name = f"{base_name[:100 - len(suffix_text)]}{suffix_text}"
        suffix += 1

    runtime = {
        "deployed": True,
        "started_at": now.isoformat(),
        "live_armed_at": now.isoformat() if request.mode == "live" else None,
        "trading_windows": [{"start": now.isoformat(), "end": None}],
        "quantity": request.quantity,
        "max_daily_loss": min(request.max_daily_loss, settings.LIVE_MAX_DAILY_LOSS)
        if request.mode == "live"
        else request.max_daily_loss,
        "daily_pnl": 0.0,
        "daily_pnl_date": now.date().isoformat(),
        "last_error": None,
    }
    config_json = {
        "source": request.source,
        "mode": request.mode,
        "symbol": symbol,
        "timeframe": timeframe,
        "capital": request.capital,
        "strategy": strategy_config.get("strategy"),
        "execution_mode": request.execution_mode,
        "backtest_execution": request.execution_mode,
        "parameters": request.parameters,
        "strategy_config": strategy_config if request.source == "algoverse" else None,
        "backtest_summary": request.backtest_summary,
        "runtime": runtime,
    }
    new_settings = _deployment_settings(config_json)
    existing_strategies = (
        await db.execute(select(StrategyConfig))
    ).scalars().all()
    duplicate = None
    for existing in existing_strategies:
        existing_config = dict(existing.config_json or {})
        existing_runtime = existing_config.get("runtime") or {}
        if (
            existing_runtime.get("deployed")
            and not existing_runtime.get("archived")
            and _deployment_settings(existing_config) == new_settings
        ):
            duplicate = existing
            break
    if duplicate:
        raise HTTPException(
            status_code=409,
            detail=(
                f"An identical non-archived deployment already exists: "
                f"{duplicate.name} (ID {duplicate.id}). Change a strategy setting "
                "or archive the existing strategy before creating another."
            ),
        )
    status = StrategyStatusEnum.RUNNING
    strategy = StrategyConfig(
        name=name,
        description=description,
        strategy_type=request.strategy or "algoverse",
        config_json=config_json,
        default_instruments=[symbol],
        allowed_timeframes=[timeframe],
        virtual_capital=request.capital,
        status=status,
    )
    db.add(strategy)
    await db.flush()
    instance = StrategyInstance(
        strategy_id=strategy.id,
        instance_name=name,
        allocated_capital=request.capital,
        current_position="FLAT",
        status=status,
        started_at=now,
    )
    db.add(instance)
    await db.commit()
    await db.refresh(strategy)
    strategy_runtime.notify_strategy_change(symbol, timeframe)
    return {
        "id": strategy.id,
        "instance_id": instance.id,
        "name": strategy.name,
        "mode": request.mode,
        "status": _status(strategy.status),
        "message": "Live orders are armed; no order is submitted until a new strategy signal occurs."
        if request.mode == "live"
        else "Paper strategy deployed and running on Upstox market data.",
    }


@router.get("")
async def list_strategies(
    include_archived: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
):
    """List deployed strategy instances with actual persisted performance."""
    latest_instance_id = (
        select(func.max(StrategyInstance.id))
        .where(StrategyInstance.strategy_id == StrategyConfig.id)
        .correlate(StrategyConfig)
        .scalar_subquery()
    )
    rows = (
        await db.execute(
            select(StrategyConfig, StrategyInstance)
            .join(StrategyInstance, StrategyInstance.id == latest_instance_id)
            .order_by(StrategyConfig.created_at.desc())
        )
    ).all()
    result = []
    for strategy, instance in rows:
        config = dict(strategy.config_json or {})
        runtime = config.get("runtime") or {}
        source = str(config.get("source") or "pine")
        mode = str(config.get("mode") or "paper").lower()
        if not runtime.get("deployed"):
            continue
        archived = bool(runtime.get("archived"))
        if archived and not include_archived:
            continue
        total_trades = int(instance.total_trades or 0)
        win_rate = (
            float(instance.winning_trades or 0) / total_trades * 100
            if total_trades
            else 0.0
        )
        latest_quote = runtime.get("last_quote") or {}
        position_snapshot = runtime.get("paper_position_snapshot") or {}
        open_legs = (
            position_snapshot.get("legs") or []
            if instance.current_position != "FLAT" and isinstance(position_snapshot, dict)
            else []
        )
        result.append({
            "id": strategy.id,
            "instance_id": instance.id,
            "name": strategy.name,
            "description": (
                "Algoverse paper entries, marks, and engine-driven exits use fresh Upstox option "
                "quotes. Paper fills apply configured slippage and estimated charges; results are "
                "not broker-executed fills."
                if source == "algoverse" and mode == "paper"
                else strategy.description or ""
            ),
            "strategy_type": strategy.strategy_type or "strategy",
            "source": source,
            "mode": mode,
            "status": _status(strategy.status),
            "archived": archived,
            "capital": float(strategy.virtual_capital or 0),
            "instrument": config.get("symbol", ""),
            "timeframe": config.get("timeframe", ""),
            "price": latest_quote.get("price"),
            "price_source": latest_quote.get("source"),
            "pnl": (
                round(
                    float(instance.realized_pnl or 0)
                    + float(instance.unrealized_pnl),
                    2,
                )
                if instance.unrealized_pnl is not None
                else None
            ),
            "realized_pnl": round(float(instance.realized_pnl or 0), 2),
            "unrealized_pnl": (
                round(float(instance.unrealized_pnl), 2)
                if instance.unrealized_pnl is not None
                else None
            ),
            "trades": total_trades,
            "win_rate": round(win_rate, 1),
            "position": instance.current_position,
            "quantity": float(instance.position_qty or 0),
            "entry_price": float(instance.avg_entry_price or 0),
            "legs": open_legs,
            "last_signal": (
                instance.last_signal.value
                if hasattr(instance.last_signal, "value")
                else instance.last_signal
            ),
            "last_signal_time": instance.last_signal_time.isoformat()
            if instance.last_signal_time
            else None,
            "last_error": runtime.get("last_error"),
            "created_at": _ist_iso(strategy.created_at),
        })
    return result


@router.get("/{strategy_id}/definition")
async def get_strategy_definition(
    strategy_id: int,
    db: AsyncSession = Depends(get_db),
):
    strategy = await db.get(StrategyConfig, strategy_id)
    if not strategy:
        raise HTTPException(status_code=404, detail="Strategy not found.")
    return {
        "id": strategy.id,
        "name": strategy.name,
        "description": strategy.description,
        "schema_version": (strategy.config_json or {}).get("schema_version", 1),
        "strategy": strategy.config_json or {},
        "deployed": bool((strategy.config_json or {}).get("runtime", {}).get("deployed")),
    }


@router.put("/{strategy_id}/definition")
async def update_strategy_definition(
    strategy_id: int,
    request: StrategyDefinitionRequest,
    db: AsyncSession = Depends(get_db),
):
    strategy = await db.get(StrategyConfig, strategy_id)
    if not strategy:
        raise HTTPException(status_code=404, detail="Strategy not found.")
    if (strategy.config_json or {}).get("runtime", {}).get("deployed"):
        raise HTTPException(status_code=409, detail="Deployed strategies cannot be edited in place.")
    config = _validated_definition(request)
    strategy.name = request.name
    strategy.description = request.description
    strategy.strategy_type = config.get("strategy_type", "intraday")
    strategy.config_json = config
    strategy.indicators_config = config.get("indicator_config", [])
    strategy.default_instruments = [config["instrument"]]
    strategy.allowed_timeframes = [config["timeframe"]]
    strategy.virtual_capital = float(config.get("capital") or 100000)
    await db.commit()
    return {
        "id": strategy.id,
        "name": strategy.name,
        "schema_version": config.get("schema_version", 1),
        "strategy": config,
        "deployed": False,
    }


@router.get("/{strategy_id}")
async def get_strategy_detail(
    strategy_id: int,
    db: AsyncSession = Depends(get_db),
    candle_limit: int = Query(500, ge=1, le=2000),
    item_limit: int = Query(100, ge=1, le=500),
):
    """Return chart history, trade ledger, orders, position, and signal history."""
    strategy = await db.get(StrategyConfig, strategy_id)
    if not strategy:
        raise HTTPException(status_code=404, detail="Strategy not found.")
    config = _require_deployed(strategy)
    runtime = config.get("runtime") or {}
    instance = await _load_instance(db, strategy_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Strategy instance not found.")
    symbol = config.get("symbol")
    instrument = (
        await db.execute(select(Instrument).where(Instrument.symbol == symbol))
    ).scalar_one_or_none()
    candles = []
    if instrument:
        timeframe = TimeframeEnum(config.get("timeframe", "5m"))
        rows = (
            await db.execute(
                select(Candle)
                .where(Candle.instrument_id == instrument.id, Candle.timeframe == timeframe)
                .order_by(Candle.timestamp.desc())
                .limit(candle_limit)
            )
        ).scalars().all()
        for candle in reversed(rows):
            stamp = candle.timestamp
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            candles.append({
                "time": _candle_epoch(stamp),
                "open": float(candle.open),
                "high": float(candle.high),
                "low": float(candle.low),
                "close": float(candle.close),
                "volume": float(candle.volume or 0),
            })

    paper_trades = (
        await db.execute(
            select(PaperTrade)
            .where(PaperTrade.strategy_instance_id == instance.id)
            .order_by(PaperTrade.exit_time.desc())
            .limit(item_limit)
        )
    ).scalars().all()
    paper_orders = (
        await db.execute(
            select(PaperOrder)
            .where(PaperOrder.strategy_instance_id == instance.id)
            .order_by(PaperOrder.created_at.desc())
            .limit(item_limit)
        )
    ).scalars().all()
    paper_order_ids = [order.id for order in paper_orders]
    paper_order_fills = (
        await db.execute(
            select(PaperOrderFill)
            .where(PaperOrderFill.order_id.in_(paper_order_ids))
            .order_by(PaperOrderFill.id)
        )
    ).scalars().all() if paper_order_ids else []
    fills_by_order_id: dict[int, list[PaperOrderFill]] = {}
    for fill in paper_order_fills:
        fills_by_order_id.setdefault(fill.order_id, []).append(fill)
    broker_orders = (
        await db.execute(
            select(BrokerOrder)
            .where(BrokerOrder.strategy_instance_id == instance.id)
            .order_by(BrokerOrder.submitted_at.desc())
            .limit(item_limit)
        )
    ).scalars().all()
    broker_trades = (
        await db.execute(
            select(BrokerTrade)
            .where(BrokerTrade.strategy_instance_id == instance.id)
            .order_by(BrokerTrade.exit_time.desc())
            .limit(item_limit)
        )
    ).scalars().all()
    signals = (
        await db.execute(
            select(StrategySignal)
            .where(StrategySignal.instance_id == instance.id)
            .order_by(StrategySignal.timestamp.desc())
            .limit(item_limit)
        )
    ).scalars().all()
    positions = (
        await db.execute(
            select(PaperPosition)
            .where(
                PaperPosition.strategy_instance_id == instance.id,
                PaperPosition.status == PositionStatusEnum.OPEN,
            )
            .order_by(PaperPosition.opened_at.desc())
        )
    ).scalars().all()
    open_positions_by_order_id = {
        position.entry_order_id: position
        for position in positions
        if position.entry_order_id is not None
    }
    open_parent_order_ids = _open_parent_order_ids(
        paper_orders,
        set(open_positions_by_order_id),
    )

    marker_times = {candle["time"] for candle in candles}
    markers = []
    for signal in reversed(signals):
        if not signal.timestamp:
            continue
        provenance = signal.indicators_snapshot or {}
        source_candle_time = provenance.get("source_candle_time")
        if source_candle_time:
            stamp = datetime.fromisoformat(str(source_candle_time).replace("Z", "+00:00"))
            stamp = stamp.replace(tzinfo=IST) if stamp.tzinfo is None else stamp.astimezone(IST)
        else:
            stamp = signal.timestamp
            stamp = (
                stamp.replace(tzinfo=timezone.utc)
                if stamp.tzinfo is None
                else stamp.astimezone(IST)
            )
        # Chart candles use the application's IST epoch convention.
        time_value = int(stamp.timestamp())
        if marker_times and time_value not in marker_times:
            time_value = min(marker_times, key=lambda value: abs(value - time_value))
        is_entry = "ENTRY" in str(getattr(signal.signal_type, "value", signal.signal_type))
        markers.append({
            "time": time_value,
            "position": "belowBar" if is_entry else "aboveBar",
            "color": "#10b981" if is_entry else "#f43f5e",
            "shape": "arrowUp" if is_entry else "arrowDown",
            "text": f"{getattr(signal.signal_type, 'value', signal.signal_type)} @ {signal.price:.2f}",
        })

    runtime = config.get("runtime") or {}
    source = str(config.get("source") or "pine")
    mode = str(config.get("mode") or "paper").lower()
    pending_option_position = runtime.get("pending_option_position")
    pending_entry = None
    if (
        source == "algoverse"
        and mode == "paper"
        and isinstance(pending_option_position, dict)
    ):
        is_running = _status(strategy.status) == "RUNNING"
        pending_entry = {
            "case_name": pending_option_position.get("case_name"),
            "entry_time": pending_option_position.get("entry_time"),
            "message": (
                "Entry conditions matched. The paper fill is waiting for fresh "
                "Upstox quotes for every option leg."
                if is_running
                else "An entry was detected but not filled. This strategy is stopped; "
                "resume it to continue waiting for fresh Upstox option quotes."
            ),
        }
    position_snapshot = runtime.get("paper_position_snapshot") or {}
    engine_state = position_snapshot.get("engine_state") or {}
    closed_leg_ids = {
        str(exit_record.get("leg_id"))
        for exit_record in engine_state.get("partial_exits", [])
        if isinstance(exit_record, dict) and exit_record.get("leg_id") is not None
    }
    if source == "pine":
        manual_controls_supported = (
            config.get("backtest_execution", "underlying") == "underlying"
            and (
                (
                    mode == "paper"
                    and isinstance(position_snapshot, dict)
                    and bool(position_snapshot.get("entry_time"))
                )
                or INSTRUMENT_KEYS.get(str(symbol or "").upper(), "").startswith("NSE_EQ|")
            )
        )
    elif source == "algoverse" and mode == "paper":
        engine_state = (
            position_snapshot.get("engine_state")
            if isinstance(position_snapshot, dict)
            else None
        )
        engine_legs = engine_state.get("legs") if isinstance(engine_state, dict) else None
        manual_controls_supported = bool(engine_legs) and all(
            str(leg.get("segment") or "").lower() != "option"
            or (
                leg.get("entry_market_price_provenance") == "ACTUAL_UPSTOX_QUOTE"
                and str(leg.get("instrument_key") or "").startswith(("NSE_FO|", "BSE_FO|"))
            )
            for leg in engine_legs
        )
    else:
        manual_controls_supported = False
    child_orders_by_parent: dict[str, list[PaperOrder]] = {}
    for ord_item in paper_orders:
        if ord_item.parent_order_id:
            child_orders_by_parent.setdefault(ord_item.parent_order_id, []).append(ord_item)

    return {
        "id": strategy.id,
        "instance_id": instance.id,
        "name": strategy.name,
        "description": (
            "Algoverse paper entries, marks, and engine-driven exits use fresh Upstox option "
            "quotes. Paper fills apply configured slippage and estimated charges; results are "
            "not broker-executed fills."
            if source == "algoverse" and mode == "paper"
            else strategy.description or ""
        ),
        "strategy_type": strategy.strategy_type or "strategy",
        "source": config.get("source", "pine"),
        "mode": config.get("mode", "paper"),
        "manual_controls_supported": manual_controls_supported,
        "status": _status(strategy.status),
        "archived": bool(runtime.get("archived")),
        "symbol": symbol,
        "timeframe": config.get("timeframe"),
        "capital": float(strategy.virtual_capital or 0),
        "backtest_summary": config.get("backtest_summary") or {},
        "price": (runtime.get("last_quote") or {}).get("price"),
        "price_source": (runtime.get("last_quote") or {}).get("source"),
        "quote_timestamp": (runtime.get("last_quote") or {}).get("timestamp"),
        "feed": upstox_market_feed.get_status(),
        "last_error": runtime.get("last_error"),
        "pending_entry": pending_entry,
        "history_revision": int(runtime.get("history_revision", 0)),
        "pnl": {
            "realized": round(float(instance.realized_pnl or 0), 2),
            "unrealized": (
                round(float(instance.unrealized_pnl), 2)
                if instance.unrealized_pnl is not None
                else None
            ),
            "total": (
                round(
                    float(instance.realized_pnl or 0) + float(instance.unrealized_pnl),
                    2,
                )
                if instance.unrealized_pnl is not None
                else None
            ),
        },
        "stats": {
            "trades": int(instance.total_trades or 0),
            "wins": int(instance.winning_trades or 0),
            "win_rate": round(
                float(instance.winning_trades or 0) / max(1, int(instance.total_trades or 0)) * 100,
                1,
            ),
            "max_drawdown": float(instance.max_drawdown or 0),
            "max_profit": float(instance.max_profit or 0),
        },
        "position": {
            "side": instance.current_position,
            "quantity": float(instance.position_qty or 0),
            "entry_price": float(instance.avg_entry_price or 0),
            "current_price": float((runtime.get("last_quote") or {}).get("price") or 0),
            "stop_loss": instance.current_sl,
            "take_profit": instance.current_tp,
            "unrealized_pnl": (
                round(float(instance.unrealized_pnl), 2)
                if instance.unrealized_pnl is not None
                else None
            ),
            "premium_entry_price": (
                runtime.get("paper_position_snapshot", {}).get("premium_entry_price")
            ),
            "premium_current_price": (
                runtime.get("paper_position_snapshot", {}).get("premium_current_price")
            ),
            "legs": runtime.get("paper_position_snapshot", {}).get("legs", []),
            "partial_exits": (
                ((runtime.get("paper_position_snapshot") or {}).get("engine_state") or {}).get(
                    "partial_exits", []
                )
            ),
            "manual_controls": (
                runtime.get("paper_position_snapshot", {}).get("manual_controls")
                or runtime.get("manual_trade_controls")
            ),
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
        "candles": candles,
        "markers": markers,
        "trades": [
            {
                "id": trade.id,
                "trade_id": trade.trade_id,
                "parent_trade_id": trade.parent_trade_id,
                "parent_basket_leg_count": len(
                    child_orders_by_parent.get(trade.parent_trade_id, [])
                ),
                "leg_id": trade.leg_id,
                "side": getattr(trade.side, "value", trade.side),
                "quantity": float(trade.quantity or 0),
                "entry_price": float(trade.entry_price or 0),
                "exit_price": float(trade.exit_price or 0),
                "pnl": float(trade.net_pnl or 0),
                "gross_pnl": float(trade.gross_pnl or 0),
                "total_charges": float(trade.total_charges or 0),
                "brokerage": float(trade.brokerage or 0),
                "stt": float(trade.stt or 0),
                "exchange_charges": float(trade.exchange_charges or 0),
                "gst": float(trade.gst or 0),
                "stamp_duty": float(trade.stamp_duty or 0),
                "sebi_charges": float(trade.sebi_charges or 0),
                "ipft_charges": float(trade.ipft_charges or 0),
                "entry_slippage": float(trade.entry_slippage or 0),
                "exit_slippage": float(trade.exit_slippage or 0),
                "spread_cost": float(trade.spread_cost or 0),
                "charges_breakdown": trade.charges_breakdown,
                "pnl_pct": float(trade.pnl_pct or 0),
                "reason": getattr(trade.exit_reason, "value", trade.exit_reason),
                "entry_time": _paper_trade_iso(trade, trade.entry_time),
                "exit_time": _paper_trade_iso(trade, trade.exit_time),
                "counts_toward_realized_pnl": (
                    _paper_trade_counts_toward_realized(trade)
                    if config.get("source") == "algoverse"
                    and config.get("mode") == "paper"
                    else True
                ),
                "price_provenance": trade.price_provenance or (trade.exit_indicators or {}).get(
                    "price_provenance"
                ),
                "premium_exit_price": (trade.exit_indicators or {}).get(
                    "premium_exit_price"
                ),
                "slippage_cost": (trade.exit_indicators or {}).get(
                    "slippage_cost"
                ),
                "manual_exit": _is_manual_paper_trade(trade),
                "manual_action_id": (trade.exit_indicators or {}).get("manual_action_id"),
                "manual_exit_reason": (
                    (trade.exit_indicators or {}).get("manual_exit_reason")
                    or (
                        str(getattr(trade.exit_reason, "value", trade.exit_reason))
                        if _is_manual_paper_trade(trade)
                        else None
                    )
                ),
                "market_exit_price": (trade.exit_indicators or {}).get("market_exit_price"),
                "partial_exits": (trade.exit_indicators or {}).get("partial_exits", []),
                "legs": _paper_trade_leg_details(trade),
            }
            for trade in paper_trades
        ],
        "broker_trades": [
            {
                "id": trade.id,
                "trade_id": trade.trade_id,
                "side": trade.side,
                "quantity": trade.quantity,
                "entry_price": trade.entry_price,
                "exit_price": trade.exit_price,
                "pnl": trade.net_pnl,
                "reason": trade.exit_reason,
                "manual_exit": "manual" in str(trade.exit_reason or "").lower(),
                "manual_exit_reason": trade.exit_reason,
                "entry_time": _ist_iso(trade.entry_time),
                "exit_time": _ist_iso(trade.exit_time),
            }
            for trade in broker_trades
        ],
        "orders": [
            {
                "id": order.id,
                "order_id": order.order_id,
                "parent_order_id": order.parent_order_id,
                "leg_id": order.leg_id,
                "side": getattr(order.side, "value", order.side),
                "quantity": float(order.quantity or 0),
                "requested_quantity": float(order.quantity or 0),
                "filled_quantity": float(order.filled_quantity or 0),
                "remaining_quantity": float(order.remaining_quantity or 0),
                "price": float(order.avg_fill_price or order.price or 0),
                "avg_fill_price": float(order.avg_fill_price or 0) if order.avg_fill_price is not None else None,
                "market_price": order.market_price,
                "bid": order.bid_at_order,
                "ask": order.ask_at_order,
                "slippage": float(order.slippage or 0),
                "pricing_provenance": order.pricing_provenance,
                "rejection_reason": order.rejection_reason,
                "contract": order.trading_symbol or order.instrument_key or str(order.strike or ""),
                "trading_symbol": order.trading_symbol,
                "expiry": order.expiry,
                "strike": order.strike,
                "option_type": order.option_type,
                "status": _status(order.status),
                "created_at": _ist_iso(order.created_at),
                "filled_at": _ist_iso(order.filled_at),
                "notes": order.notes,
                "is_open_position": (
                    order.id in open_positions_by_order_id
                    or order.order_id in open_parent_order_ids
                ),
                "pricing_source": order.pricing_provenance or (
                    _paper_order_group_pricing_source(
                        child_orders_by_parent.get(order.order_id, [])
                    )
                    or _paper_order_pricing_source(
                        fills_by_order_id.get(order.id, []),
                        (
                            "Theoretical Black-Scholes premium"
                            if config.get("source") == "algoverse"
                            else None
                        ),
                    )
                ),
                "legs": [
                    {
                        **leg,
                        "status": _status(child.status),
                        "rejection_reason": child.rejection_reason,
                    }
                    for child, leg in zip(
                        child_orders_by_parent.get(order.order_id, []),
                        _paper_order_group_legs(
                            child_orders_by_parent.get(order.order_id, []),
                            (runtime.get("paper_position_snapshot") or {}).get(
                                "legs", []
                            ),
                            (
                                order.id in open_positions_by_order_id
                                or order.order_id in open_parent_order_ids
                            ),
                        ),
                    )
                ] if child_orders_by_parent.get(order.order_id) else _paper_order_leg_details(
                    fills_by_order_id.get(order.id, []),
                    (
                        (runtime.get("paper_position_snapshot") or {}).get("legs", [])
                        if order.id in open_positions_by_order_id
                        else None
                    ),
                    _paper_order_pricing_source(
                        fills_by_order_id.get(order.id, []),
                        (
                            "Theoretical Black-Scholes premium"
                            if config.get("source") == "algoverse"
                            else None
                        ),
                    ),
                    (
                        closed_leg_ids
                        if order.id in open_positions_by_order_id
                        else None
                    ),
                ),
            }
            for order in paper_orders
        ] + [
            {
                "id": order.id,
                "order_id": order.broker_order_id or order.client_order_id,
                "side": order.side,
                "quantity": order.quantity,
                "price": order.avg_fill_price,
                "status": order.status.lower(),
                "created_at": _ist_iso(order.submitted_at),
                "notes": order.message or "Upstox live broker order",
                "filled_at": _ist_iso(order.filled_at),
                "is_open_position": (
                    instance.current_position != "FLAT"
                    and runtime.get("position_entry_order_db_id") == order.id
                ),
                "pricing_source": None,
                "legs": [],
            }
            for order in broker_orders
        ],
        "signals": [
            {
                "id": signal.id,
                "type": getattr(signal.signal_type, "value", signal.signal_type),
                "price": float(signal.price),
                "time": _ist_iso(signal.timestamp),
                "executed": bool(signal.was_executed),
                "notes": signal.notes or "",
            }
            for signal in signals
        ],
        "open_positions": [
            {
                "id": position.id,
                "position_id": position.position_id,
                "parent_position_id": position.parent_position_id,
                "leg_id": position.leg_id,
                "instrument_key": position.instrument_key,
                "trading_symbol": position.trading_symbol,
                "option_type": position.option_type,
                "strike": position.strike,
                "expiry": position.expiry,
                "side": getattr(position.side, "value", position.side),
                "quantity": float(position.quantity),
                "entry_price": float(position.entry_price),
                "current_price": float(position.current_price or 0),
                "pricing_provenance": position.pricing_provenance,
                "realized_pnl": float(position.realized_pnl or 0),
                "total_charges": float(position.total_charges or 0),
                "unrealized_pnl": (
                    float(position.unrealized_pnl)
                    if position.unrealized_pnl is not None
                    else None
                ),
                "stop_loss": position.current_sl,
                "take_profit": position.current_tp,
                "opened_at": position.opened_at.isoformat() if position.opened_at else None,
            }
            for position in positions
        ],
    }


async def _hold_strategy_runtime_lock(strategy_id: int):
    async with strategy_runtime.strategy_lock(strategy_id):
        yield


@router.get("/{strategy_id}/paper-config")
async def get_paper_configuration(
    strategy_id: int,
    db: AsyncSession = Depends(get_db),
):
    strategy = await db.get(StrategyConfig, strategy_id)
    if not strategy:
        raise HTTPException(status_code=404, detail="Strategy not found.")
    config = _require_deployed(strategy)
    instance = await _load_instance(db, strategy_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Strategy instance not found.")
    has_open_positions = bool(await db.scalar(
        select(PaperPosition.id).where(
            PaperPosition.strategy_instance_id == instance.id,
            PaperPosition.status == PositionStatusEnum.OPEN,
        ).limit(1)
    ))
    blocker = _paper_configuration_edit_blocker(
        config,
        strategy,
        instance,
        has_open_positions,
    )
    return {
        "configuration": _paper_configuration(config),
        "source": config.get("source"),
        "mode": config.get("mode"),
        "editable": blocker is None,
        "edit_blocker": blocker,
    }


@router.put("/{strategy_id}/paper-config")
async def update_paper_configuration(
    strategy_id: int,
    request: PaperConfigurationUpdateRequest,
    db: AsyncSession = Depends(get_db),
    _runtime_lock: None = Depends(_hold_strategy_runtime_lock),
):
    strategy = await db.get(StrategyConfig, strategy_id)
    if not strategy:
        raise HTTPException(status_code=404, detail="Strategy not found.")
    config = deepcopy(_require_deployed(strategy))
    instance = await _load_instance(db, strategy_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Strategy instance not found.")
    has_open_positions = bool(await db.scalar(
        select(PaperPosition.id).where(
            PaperPosition.strategy_instance_id == instance.id,
            PaperPosition.status == PositionStatusEnum.OPEN,
        ).limit(1)
    ))
    blocker = _paper_configuration_edit_blocker(
        config,
        strategy,
        instance,
        has_open_positions,
    )
    if blocker:
        raise HTTPException(status_code=409, detail=blocker)

    updated = request.configuration
    if config.get("source") == "algoverse":
        validation = validate_canonical_strategy(updated)
        if not validation.get("execution_ready"):
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "STRATEGY_NOT_EXECUTION_READY",
                    "issues": validation.get("issues", []),
                    "warnings": validation.get("warnings", []),
                },
            )
        updated = dict(validation["normalized_config"])
        symbol = str(updated.get("instrument") or "").strip().upper()
        timeframe = str(updated.get("timeframe") or "")
        capital = float(updated.get("capital") or config.get("capital") or 0)
        if symbol not in INSTRUMENT_KEYS:
            raise HTTPException(
                status_code=422,
                detail=f"No Upstox instrument key is configured for {symbol or 'the selected instrument'}.",
            )
        if timeframe not in {item.value for item in TimeframeEnum}:
            raise HTTPException(
                status_code=422,
                detail=f"Live strategy candles do not support timeframe {timeframe}.",
            )
        if not math.isfinite(capital) or not 0 < capital <= 100_000_000:
            raise HTTPException(
                status_code=422,
                detail="Capital must be positive and no greater than 100,000,000.",
            )
        updated["capital"] = capital
        config["strategy_config"] = updated
        config["symbol"] = symbol
        config["timeframe"] = timeframe
        config["capital"] = capital
        strategy.strategy_type = str(updated.get("strategy_type") or "intraday")
    elif config.get("source") == "pine":
        allowed = {
            "strategy",
            "symbol",
            "timeframe",
            "capital",
            "execution_mode",
            "parameters",
        }
        unknown = set(updated) - allowed
        if unknown:
            raise HTTPException(
                status_code=422,
                detail=f"Unsupported paper configuration fields: {', '.join(sorted(unknown))}.",
            )
        pine_id = str(updated.get("strategy") or "")
        if pine_id not in PINE_STRATEGIES or pine_id != config.get("strategy"):
            raise HTTPException(status_code=422, detail="The deployed Pine strategy cannot be changed.")
        symbol = str(updated.get("symbol") or "").strip().upper()
        timeframe = str(updated.get("timeframe") or "")
        execution_mode = str(updated.get("execution_mode") or "")
        parameters = updated.get("parameters")
        try:
            capital = float(updated.get("capital"))
            json.dumps(parameters, allow_nan=False)
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="Parameters must be valid JSON and capital must be numeric.")
        if not isinstance(parameters, dict):
            raise HTTPException(status_code=422, detail="Parameters must be a JSON object.")
        parameter_error = _validate_pine_parameters(parameters)
        if parameter_error:
            raise HTTPException(status_code=422, detail=parameter_error)
        if symbol not in INSTRUMENT_KEYS:
            raise HTTPException(
                status_code=422,
                detail=f"No Upstox instrument key is configured for {symbol or 'the selected instrument'}.",
            )
        if timeframe not in {item.value for item in TimeframeEnum}:
            raise HTTPException(
                status_code=422,
                detail=f"Live strategy candles do not support timeframe {timeframe}.",
            )
        if execution_mode not in {"underlying", "options_atm"}:
            raise HTTPException(status_code=422, detail="Unsupported paper execution mode.")
        if not math.isfinite(capital) or not 0 < capital <= 100_000_000:
            raise HTTPException(
                status_code=422,
                detail="Capital must be positive and no greater than 100,000,000.",
            )
        config.update({
            "symbol": symbol,
            "timeframe": timeframe,
            "capital": capital,
            "execution_mode": execution_mode,
            "backtest_execution": execution_mode,
            "parameters": parameters,
        })
    else:
        raise HTTPException(status_code=409, detail="This strategy source cannot be edited as paper configuration.")

    strategy.config_json = config
    strategy.default_instruments = [symbol]
    strategy.allowed_timeframes = [timeframe]
    strategy.virtual_capital = capital
    instance.allocated_capital = capital
    await db.commit()
    strategy_runtime.notify_strategy_change(symbol, timeframe)
    return {
        "configuration": _paper_configuration(config),
        "source": config.get("source"),
        "mode": config.get("mode"),
        "editable": True,
        "edit_blocker": None,
    }


@router.get("/{strategy_id}/margin")
async def quote_paper_strategy_margin(
    strategy_id: int,
    db: AsyncSession = Depends(get_db),
):
    strategy = await db.get(StrategyConfig, strategy_id)
    if not strategy:
        raise HTTPException(status_code=404, detail="Strategy not found.")
    config = _require_deployed(strategy)
    if str(config.get("mode") or "").lower() != "paper":
        return {
            "status": "unavailable",
            "reason": "Upstox margin quotes are available here for paper positions only.",
        }
    instance = await _load_instance(db, strategy_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Strategy instance not found.")
    positions = (
        await db.execute(
            select(PaperPosition).where(
                PaperPosition.strategy_instance_id == instance.id,
                PaperPosition.status == PositionStatusEnum.OPEN,
            )
        )
    ).scalars().all()
    if not positions:
        return {
            "status": "unavailable",
            "reason": "There is no open paper position to quote.",
        }
    orders = (
        await db.execute(
            select(PaperOrder).where(
                PaperOrder.strategy_instance_id == instance.id
            )
        )
    ).scalars().all()
    strategy_config = config.get("strategy_config") or {}
    product = (
        "D"
        if str(strategy_config.get("strategy_type") or "").lower() == "positional"
        else "I"
    )
    instruments, reason = _paper_margin_instruments(positions, orders, product)
    if reason:
        return {"status": "unavailable", "reason": reason}
    if not settings.UPSTOX_ACCESS_TOKEN:
        return {
            "status": "unavailable",
            "reason": "UPSTOX_ACCESS_TOKEN is not configured.",
        }

    client = None
    try:
        client = UpstoxChargesClient(settings.UPSTOX_ACCESS_TOKEN)
        quote = await client.calculate_margin(instruments)
        return {
            **quote,
            "status": "current_provider_quote",
            "historical": False,
        }
    except UpstoxChargesError as exc:
        return {
            "status": "unavailable",
            "reason": str(exc),
        }
    finally:
        if client is not None:
            await client.close()


@router.post("/{strategy_id}/position/manual")
async def apply_manual_position_action(
    strategy_id: int,
    request: ManualPositionActionRequest,
    db: AsyncSession = Depends(get_db),
    _runtime_lock: None = Depends(_hold_strategy_runtime_lock),
):
    """Apply trade-scoped manual exit or protection controls without editing a strategy."""
    strategy = await db.get(StrategyConfig, strategy_id)
    if not strategy:
        raise HTTPException(status_code=404, detail="Strategy not found.")
    config = deepcopy(_require_deployed(strategy))
    runtime = dict(config.get("runtime") or {})
    instance = await _load_instance(db, strategy_id)
    if not instance or str(instance.current_position or "FLAT").upper() == "FLAT":
        raise HTTPException(status_code=409, detail="There is no open position to manage.")

    numeric_values = (
        request.target_price,
        request.stop_loss_price,
        request.target_pnl,
        request.stop_loss_pnl,
        request.sl_pct,
        request.sl_pts,
        request.tp_pct,
        request.tp_pts,
        request.trail_when_pct,
        request.trail_by_pct,
    )
    if any(value is not None and not math.isfinite(value) for value in numeric_values):
        raise HTTPException(status_code=422, detail="Manual prices and P&L thresholds must be finite.")
    if request.scope == "leg" and request.leg_id is None:
        raise HTTPException(status_code=422, detail="Select an open leg for a leg-scoped action.")
    if request.scope == "position" and request.leg_id is not None:
        raise HTTPException(status_code=422, detail="A leg id is valid only for a leg-scoped action.")
    if request.action == "set_protection":
        has_price = request.target_price is not None or request.stop_loss_price is not None
        has_pnl = request.target_pnl is not None or request.stop_loss_pnl is not None
        if not has_price and not has_pnl:
            raise HTTPException(status_code=422, detail="Set at least one target or stop level.")
        if request.scope == "leg" and (has_pnl or not has_price):
            raise HTTPException(
                status_code=422,
                detail="Leg protection requires a leg target price and/or stop price.",
            )
        if request.scope == "position" and has_price and has_pnl:
            raise HTTPException(
                status_code=422,
                detail="Use either position prices or P&L thresholds, not both in one request.",
            )
        if request.scope == "position" and request.quantity is not None:
            raise HTTPException(
                status_code=422,
                detail="Position protection applies to the whole position; use leg scope to limit quantity.",
            )
    elif request.action == "update_trade_risk":
        pass
    elif any(value is not None for value in numeric_values):
        raise HTTPException(
            status_code=422,
            detail="Exit and clear-protection actions do not accept target/stop values.",
        )
    if request.action == "clear_protection" and request.quantity is not None:
        raise HTTPException(
            status_code=422,
            detail="Clear-protection actions do not accept a quantity.",
        )

    action_id = uuid4().hex
    mode = str(config.get("mode") or "paper").lower()
    source = str(config.get("source") or "")
    existing_controls = runtime.get("manual_trade_controls") or {}
    if not isinstance(existing_controls, dict):
        raise HTTPException(
            status_code=409,
            detail="Saved manual trade controls are invalid; reconcile the position before changing them.",
        )
    if isinstance(existing_controls.get("pending_exit"), dict):
        raise HTTPException(
            status_code=409,
            detail="A manual exit is already queued for this trade.",
        )
    quantity = int(instance.position_qty or 0)
    if quantity <= 0:
        raise HTTPException(status_code=409, detail="The open position has no valid quantity.")

    if mode == "live":
        if not settings.ENABLE_LIVE_TRADING and request.action != "clear_protection":
            raise HTTPException(status_code=403, detail="Live trading is disabled by the global safety switch.")
        if not request.confirm_live:
            raise HTTPException(
                status_code=400,
                detail="Explicit confirmation is required before changing or exiting a live position.",
            )
        if source != "pine" or request.scope == "leg":
            raise HTTPException(
                status_code=409,
                detail="Manual live controls currently support only the deployed single-instrument cash-equity position.",
            )
        if config.get("backtest_execution", "underlying") != "underlying":
            raise HTTPException(
                status_code=409,
                detail="Manual live controls are unavailable for modeled option execution.",
            )
        if runtime.get("pending_order"):
            raise HTTPException(
                status_code=409,
                detail="A broker order is pending. Reconcile it before submitting another manual action.",
            )
        instrument_key = INSTRUMENT_KEYS.get(str(config.get("symbol") or "").upper(), "")
        if not instrument_key.startswith("NSE_EQ|"):
            raise HTTPException(
                status_code=409,
                detail="Manual live controls are only available for configured NSE cash equities.",
            )
        controls = dict(runtime.get("manual_trade_controls") or {})
        if request.action == "exit":
            exit_quantity = request.quantity or quantity
            if exit_quantity > quantity:
                raise HTTPException(status_code=422, detail="Exit quantity exceeds the open position.")
            controls["pending_exit"] = {
                "quantity": exit_quantity,
                "action_id": action_id,
                "reason": "Manual Exit",
            }
        elif request.action == "set_protection":
            controls = {
                "target_price": request.target_price,
                "stop_loss_price": request.stop_loss_price,
                "target_pnl": request.target_pnl,
                "stop_loss_pnl": request.stop_loss_pnl,
                "action_id": action_id,
            }
        else:
            controls = {}
        runtime["manual_trade_controls"] = controls
    else:
        snapshot = runtime.get("paper_position_snapshot")
        if not isinstance(snapshot, dict):
            raise HTTPException(status_code=409, detail="The open paper position has no resumable trade snapshot.")
        if source == "algoverse":
            engine_state = snapshot.get("engine_state")
            if not isinstance(engine_state, dict) or not isinstance(engine_state.get("legs"), list):
                raise HTTPException(
                    status_code=409,
                    detail="This paper position has no resumable engine state; manual exit was not simulated.",
                )
            legs = engine_state["legs"]
            if any(
                str(leg.get("segment") or "").lower() == "option"
                and (
                    leg.get("entry_market_price_provenance") != "ACTUAL_UPSTOX_QUOTE"
                    or not str(leg.get("instrument_key") or "").startswith(("NSE_FO|", "BSE_FO|"))
                )
                for leg in legs
            ):
                raise HTTPException(
                    status_code=409,
                    detail="Manual paper option controls require actual quote-backed option contracts.",
                )
            has_price_protection = (
                request.action == "set_protection"
                and request.scope == "position"
                and (request.target_price is not None or request.stop_loss_price is not None)
            )
            if has_price_protection and any(
                str(leg.get("segment") or "").lower() == "option"
                for leg in legs
            ):
                raise HTTPException(
                    status_code=422,
                    detail="For multi-leg option positions, use combined P&L thresholds or per-leg option prices.",
                )
            position_controls = dict(engine_state.get("manual_controls") or {})
            if position_controls.get("exit_all") or any(
                isinstance(leg.get("manual_control"), dict)
                and leg["manual_control"].get("exit_quantity") is not None
                for leg in legs
            ):
                raise HTTPException(
                    status_code=409,
                    detail="A manual option exit is already queued for this position.",
                )
            if request.action == "exit" and request.scope == "position":
                option_legs = [
                    leg for leg in legs
                    if str(leg.get("segment") or "").lower() == "option"
                ]
                if option_legs and request.quantity is not None:
                    leg_lots_available = [
                        float(leg.get("qty") or 0) / max(1, int(leg.get("lot_size") or 1))
                        for leg in option_legs
                    ]
                    lots_available = min(leg_lots_available)
                    if request.quantity > lots_available:
                        raise HTTPException(
                            status_code=422,
                            detail=f"Exit lots exceed the {lots_available:g} lots available across all option legs.",
                        )
                    if all(
                        abs(request.quantity - available) <= 1e-9
                        for available in leg_lots_available
                    ):
                        position_controls.update({
                            "exit_all": True,
                            "action_id": action_id,
                        })
                    else:
                        for leg in legs:
                            lot_size = max(1, int(leg.get("lot_size") or 1))
                            close_quantity = min(
                                int(leg.get("qty") or 0),
                                request.quantity * lot_size,
                            )
                            if close_quantity:
                                leg["manual_control"] = {
                                    "exit_quantity": close_quantity,
                                    "action_id": action_id,
                                }
                else:
                    position_controls.update({
                        "exit_all": True,
                        "action_id": action_id,
                    })
            elif request.action == "exit":
                leg = next(
                    (
                        item for item in legs
                        if str(item.get("leg_id")) == str(request.leg_id)
                    ),
                    None,
                )
                if leg is None:
                    raise HTTPException(status_code=404, detail="The selected leg is not open.")
                exit_quantity = request.quantity or int(leg.get("qty") or 0)
                if exit_quantity > int(leg.get("qty") or 0):
                    raise HTTPException(status_code=422, detail="Exit quantity exceeds the selected leg quantity.")
                leg["manual_control"] = {
                    "exit_quantity": exit_quantity,
                    "action_id": action_id,
                }
            elif request.action == "set_protection" and request.scope == "position":
                if request.target_price is not None or request.stop_loss_price is not None:
                    position_controls = {
                        "underlying_target_price": request.target_price,
                        "underlying_stop_loss_price": request.stop_loss_price,
                        "action_id": action_id,
                    }
                else:
                    position_controls = {
                        "target_pnl": request.target_pnl,
                        "stop_loss_pnl": request.stop_loss_pnl,
                        "action_id": action_id,
                    }
            elif request.action == "set_protection":
                leg = next(
                    (
                        item for item in legs
                        if str(item.get("leg_id")) == str(request.leg_id)
                    ),
                    None,
                )
                if leg is None:
                    raise HTTPException(status_code=404, detail="The selected leg is not open.")
                if isinstance(leg.get("manual_control"), dict) and leg["manual_control"].get("exit_quantity") is not None:
                    raise HTTPException(
                        status_code=409,
                        detail="A manual exit is already queued for the selected leg.",
                    )
                protected_quantity = request.quantity or int(leg.get("qty") or 0)
                if protected_quantity > int(leg.get("qty") or 0):
                    raise HTTPException(status_code=422, detail="Protection quantity exceeds the selected leg quantity.")
                leg["manual_control"] = {
                    "quantity": protected_quantity,
                    "target_price": request.target_price,
                    "stop_loss_price": request.stop_loss_price,
                    "action_id": action_id,
                }
            elif request.action == "update_trade_risk" and request.scope in ("position", "case"):
                current_pnl = float(instance.unrealized_pnl or 0.0)
                pos_cost = float(
                    engine_state.get("total_cost")
                    or snapshot.get("total_cost")
                    or instance.allocated_capital
                    or 0.0
                )
                total_pos_qty = max(1, sum(int(l.get("qty", 1)) for l in legs))

                sl_type = request.sl_type or engine_state.get("sl_type") or "pct"
                sl_pts = request.sl_pts if request.sl_pts is not None else engine_state.get("sl_pts")
                sl_pct = request.sl_pct if request.sl_pct is not None else engine_state.get("sl_pct")

                sl_pnl_trigger = None
                if str(sl_type).lower() == "pts" and sl_pts is not None and float(sl_pts) > 0:
                    sl_pnl_trigger = -(float(sl_pts) * total_pos_qty)
                elif sl_pct is not None and float(sl_pct) > 0 and pos_cost > 0:
                    sl_pnl_trigger = -(pos_cost * float(sl_pct) / 100.0)

                if sl_pnl_trigger is not None and pos_cost > 0:
                    if current_pnl <= sl_pnl_trigger:
                        raise HTTPException(
                            status_code=422,
                            detail=(
                                f"Invalid Case Stop Loss: Stop loss threshold (₹{sl_pnl_trigger:.2f}) "
                                f"is already breached by current unrealized P&L (₹{current_pnl:.2f}). "
                                f"Stop loss must be set below current P&L so it does not immediately trigger."
                            ),
                        )

                tp_type = request.tp_type or engine_state.get("tp_type") or "pct"
                tp_pts = request.tp_pts if request.tp_pts is not None else engine_state.get("tp_pts")
                tp_pct = request.tp_pct if request.tp_pct is not None else engine_state.get("tp_pct")

                tp_pnl_trigger = None
                if str(tp_type).lower() == "pts" and tp_pts is not None and float(tp_pts) > 0:
                    tp_pnl_trigger = float(tp_pts) * total_pos_qty
                elif tp_pct is not None and float(tp_pct) > 0 and pos_cost > 0:
                    tp_pnl_trigger = pos_cost * float(tp_pct) / 100.0

                if tp_pnl_trigger is not None and pos_cost > 0:
                    if current_pnl >= tp_pnl_trigger:
                        raise HTTPException(
                            status_code=422,
                            detail=(
                                f"Invalid Case Target: Target threshold (₹{tp_pnl_trigger:.2f}) "
                                f"is already reached or exceeded by current unrealized P&L (₹{current_pnl:.2f}). "
                                f"Target must be set above current P&L so it does not immediately trigger."
                            ),
                        )

                if request.sl_type is not None:
                    engine_state["sl_type"] = request.sl_type
                    snapshot["sl_type"] = request.sl_type
                if request.sl_pct is not None:
                    engine_state["sl_pct"] = float(request.sl_pct)
                    snapshot["sl_pct"] = float(request.sl_pct)
                if request.sl_pts is not None:
                    engine_state["sl_pts"] = float(request.sl_pts)
                    snapshot["sl_pts"] = float(request.sl_pts)
                if request.tp_type is not None:
                    engine_state["tp_type"] = request.tp_type
                    snapshot["tp_type"] = request.tp_type
                if request.tp_pct is not None:
                    engine_state["tp_pct"] = float(request.tp_pct)
                    snapshot["tp_pct"] = float(request.tp_pct)
                if request.tp_pts is not None:
                    engine_state["tp_pts"] = float(request.tp_pts)
                    snapshot["tp_pts"] = float(request.tp_pts)
                if (
                    request.trailing_sl_enabled is not None
                    or request.trail_when_pct is not None
                    or request.trail_by_pct is not None
                ):
                    features = (config.get("strategy_config") or {}).get("features") or {}
                    existing_tsl = (
                        dict(engine_state.get("trailing_sl"))
                        if isinstance(engine_state.get("trailing_sl"), dict)
                        else {}
                    )
                    engine_state["trailing_sl"] = {
                        "enabled": (
                            bool(request.trailing_sl_enabled)
                            if request.trailing_sl_enabled is not None
                            else bool(
                                existing_tsl.get("enabled")
                                if "enabled" in existing_tsl
                                else features.get("trailing_stop_loss", False)
                            )
                        ),
                        "trail_when_pct": float(
                            request.trail_when_pct
                            if request.trail_when_pct is not None
                            else (
                                existing_tsl.get("trail_when_pct")
                                if existing_tsl.get("trail_when_pct") is not None
                                else features.get("trail_when_pct", 10.0)
                            )
                        ),
                        "trail_by_pct": float(
                            request.trail_by_pct
                            if request.trail_by_pct is not None
                            else (
                                existing_tsl.get("trail_by_pct")
                                if existing_tsl.get("trail_by_pct") is not None
                                else features.get("trail_by_pct", 5.0)
                            )
                        ),
                    }
            elif request.action == "update_trade_risk":
                leg = next(
                    (
                        item for item in legs
                        if str(item.get("leg_id")) == str(request.leg_id)
                    ),
                    None,
                )
                if leg is None:
                    raise HTTPException(status_code=404, detail="The selected leg is not open.")

                action = str(leg.get("action", "BUY")).upper()
                is_buy = action == "BUY"
                current_price = (
                    leg.get("current_premium")
                    or leg.get("current_price")
                    or leg.get("market_price")
                )
                try:
                    current_price = float(current_price) if current_price is not None else None
                except (TypeError, ValueError):
                    current_price = None

                entry_price = (
                    leg.get("entry_fill_price")
                    or leg.get("fill_price")
                    or leg.get("entry_premium")
                    or leg.get("market_price")
                )
                try:
                    entry_price = float(entry_price) if entry_price is not None else None
                except (TypeError, ValueError):
                    entry_price = None

                # Calculate effective Stop Loss price
                eff_sl_price = None
                if request.stop_loss_price is not None:
                    eff_sl_price = float(request.stop_loss_price)
                elif request.sl_type == "pts" and request.sl_pts is not None and float(request.sl_pts) > 0:
                    if entry_price is not None:
                        eff_sl_price = (entry_price - float(request.sl_pts)) if is_buy else (entry_price + float(request.sl_pts))
                elif (request.sl_pct is not None and float(request.sl_pct) > 0) or (request.sl_type != "pts" and leg.get("sl_pct")):
                    val = float(request.sl_pct) if request.sl_pct is not None else float(leg.get("sl_pct"))
                    if entry_price is not None and val > 0:
                        eff_sl_price = (entry_price * (1.0 - val / 100.0)) if is_buy else (entry_price * (1.0 + val / 100.0))

                # Validate Stop Loss against current price
                if eff_sl_price is not None and current_price is not None and current_price > 0:
                    if is_buy and eff_sl_price >= current_price:
                        raise HTTPException(
                            status_code=422,
                            detail=(
                                f"Invalid Stop Loss for {action} leg: Stop loss price (₹{eff_sl_price:.2f}) "
                                f"cannot be greater than or equal to current market price (₹{current_price:.2f}). "
                                f"For a BUY leg, stop loss must be set strictly below current price."
                            ),
                        )
                    elif not is_buy and eff_sl_price <= current_price:
                        raise HTTPException(
                            status_code=422,
                            detail=(
                                f"Invalid Stop Loss for {action} leg: Stop loss price (₹{eff_sl_price:.2f}) "
                                f"cannot be less than or equal to current market price (₹{current_price:.2f}). "
                                f"For a SELL leg, stop loss must be set strictly above current price."
                            ),
                        )

                # Calculate effective Target price
                eff_tp_price = None
                if request.target_price is not None:
                    eff_tp_price = float(request.target_price)
                elif request.tp_type == "pts" and request.tp_pts is not None and float(request.tp_pts) > 0:
                    if entry_price is not None:
                        eff_tp_price = (entry_price + float(request.tp_pts)) if is_buy else (entry_price - float(request.tp_pts))
                elif (request.tp_pct is not None and float(request.tp_pct) > 0) or (request.tp_type != "pts" and leg.get("tp_pct")):
                    val = float(request.tp_pct) if request.tp_pct is not None else float(leg.get("tp_pct"))
                    if entry_price is not None and val > 0:
                        eff_tp_price = (entry_price * (1.0 + val / 100.0)) if is_buy else (entry_price * (1.0 - val / 100.0))

                # Validate Target against current price
                if eff_tp_price is not None and current_price is not None and current_price > 0:
                    if is_buy and eff_tp_price <= current_price:
                        raise HTTPException(
                            status_code=422,
                            detail=(
                                f"Invalid Target for {action} leg: Target price (₹{eff_tp_price:.2f}) "
                                f"cannot be less than or equal to current market price (₹{current_price:.2f}). "
                                f"For a BUY leg, target must be set strictly above current price."
                            ),
                        )
                    elif not is_buy and eff_tp_price >= current_price:
                        raise HTTPException(
                            status_code=422,
                            detail=(
                                f"Invalid Target for {action} leg: Target price (₹{eff_tp_price:.2f}) "
                                f"cannot be greater than or equal to current market price (₹{current_price:.2f}). "
                                f"For a SELL leg, target must be set strictly below current price."
                            ),
                        )

                if request.sl_type is not None:
                    leg["sl_type"] = request.sl_type
                if request.sl_pct is not None:
                    leg["sl_pct"] = float(request.sl_pct)
                if request.sl_pts is not None:
                    leg["sl_pts"] = float(request.sl_pts)
                if request.tp_type is not None:
                    leg["tp_type"] = request.tp_type
                if request.tp_pct is not None:
                    leg["tp_pct"] = float(request.tp_pct)
                if request.tp_pts is not None:
                    leg["tp_pts"] = float(request.tp_pts)
                if request.target_price is not None or request.stop_loss_price is not None:
                    leg["manual_control"] = {
                        **(leg.get("manual_control") if isinstance(leg.get("manual_control"), dict) else {}),
                        "quantity": int(leg.get("qty") or 0),
                        "target_price": request.target_price,
                        "stop_loss_price": request.stop_loss_price,
                        "action_id": action_id,
                    }
            elif request.action == "clear_protection" and request.scope == "position":
                position_controls = {
                    key: value
                    for key, value in position_controls.items()
                    if key in {"exit_all"}
                }
                for leg in legs:
                    leg_control = leg.get("manual_control")
                    if isinstance(leg_control, dict) and leg_control.get("exit_quantity") is not None:
                        leg["manual_control"] = {
                            key: leg_control[key]
                            for key in ("exit_quantity", "action_id")
                            if key in leg_control
                        }
                    else:
                        leg.pop("manual_control", None)
            else:
                leg = next(
                    (
                        item for item in legs
                        if str(item.get("leg_id")) == str(request.leg_id)
                    ),
                    None,
                )
                if leg is None:
                    raise HTTPException(status_code=404, detail="The selected leg is not open.")
                leg_control = leg.get("manual_control")
                if isinstance(leg_control, dict) and leg_control.get("exit_quantity") is not None:
                    leg["manual_control"] = {
                        key: leg_control[key]
                        for key in ("exit_quantity", "action_id")
                        if key in leg_control
                    }
                else:
                    leg.pop("manual_control", None)
            engine_state["manual_controls"] = position_controls
            snapshot["manual_controls"] = position_controls
            snapshot["legs"] = [dict(leg) for leg in legs]
            runtime["paper_position_snapshot"] = snapshot
        elif source == "pine":
            if request.scope != "position":
                raise HTTPException(
                    status_code=409,
                    detail="Single-instrument strategies do not have independently tradable option legs.",
                )
            if config.get("backtest_execution", "underlying") != "underlying":
                raise HTTPException(
                    status_code=409,
                    detail="Manual paper controls are unavailable for modeled option execution.",
                )
            if not snapshot.get("entry_time"):
                raise HTTPException(
                    status_code=409,
                    detail="The paper position is missing its entry identity; manual controls cannot be safely scoped.",
                )
            if request.action == "exit":
                exit_quantity = request.quantity or quantity
                if exit_quantity > quantity:
                    raise HTTPException(status_code=422, detail="Exit quantity exceeds the open position.")
                prior_controls = dict(runtime.get("manual_trade_controls") or {})
                same_trade = (
                    str(prior_controls.get("entry_time"))
                    == str(snapshot.get("entry_time"))
                )
                runtime["manual_trade_controls"] = {
                    **prior_controls,
                    "pending_exit": {
                        "quantity": exit_quantity,
                        "action_id": action_id,
                        "reason": "Manual Exit",
                    },
                    "entry_time": snapshot.get("entry_time"),
                    "remaining_quantity": quantity,
                    "original_quantity": (
                        prior_controls.get("original_quantity", quantity)
                        if same_trade
                        else quantity
                    ),
                    "realized_partial_pnl": (
                        prior_controls.get("realized_partial_pnl", 0.0)
                        if same_trade
                        else 0.0
                    ),
                }
            elif request.action == "set_protection":
                prior_controls = dict(runtime.get("manual_trade_controls") or {})
                same_trade = (
                    str(prior_controls.get("entry_time"))
                    == str(snapshot.get("entry_time"))
                )
                runtime["manual_trade_controls"] = {
                    "entry_time": snapshot.get("entry_time"),
                    "remaining_quantity": quantity,
                    "original_quantity": (
                        prior_controls.get("original_quantity", quantity)
                        if same_trade
                        else quantity
                    ),
                    "realized_partial_pnl": (
                        prior_controls.get("realized_partial_pnl", 0.0)
                        if same_trade
                        else 0.0
                    ),
                    "target_price": request.target_price,
                    "stop_loss_price": request.stop_loss_price,
                    "target_pnl": request.target_pnl,
                    "stop_loss_pnl": request.stop_loss_pnl,
                    "action_id": action_id,
                }
            else:
                prior_controls = dict(runtime.get("manual_trade_controls") or {})
                runtime["manual_trade_controls"] = {
                    key: prior_controls[key]
                    for key in (
                        "entry_time",
                        "remaining_quantity",
                        "original_quantity",
                        "realized_partial_pnl",
                    )
                    if key in prior_controls
                }
                if not runtime["manual_trade_controls"]:
                    runtime.pop("manual_trade_controls", None)
        else:
            raise HTTPException(status_code=409, detail="Manual controls are not supported for this strategy source.")

    if strategy.status == StrategyStatusEnum.STOPPED:
        strategy.status = StrategyStatusEnum.PAUSED
        instance.status = StrategyStatusEnum.PAUSED
    config["runtime"] = runtime
    strategy.config_json = config
    await db.commit()
    strategy_runtime.notify_strategy_change(
        str(config.get("symbol", "")), str(config.get("timeframe", "5m"))
    )
    return {
        "status": "queued" if request.action == "exit" else "updated",
        "action": request.action,
        "action_id": action_id,
        "message": (
            "Manual action queued. It will execute only after the runtime obtains the required fresh market quotes."
            if request.action == "exit"
            else "Trade-scoped manual controls saved; the strategy definition was not changed."
        ),
    }


@router.post("/{strategy_id}/start")
async def start_strategy(
    strategy_id: int,
    request: StrategyControlRequest | None = None,
    db: AsyncSession = Depends(get_db),
):
    """Start or resume strategy; real orders require a separate explicit confirmation."""
    strategy = await db.get(StrategyConfig, strategy_id)
    if not strategy:
        raise HTTPException(status_code=404, detail="Strategy not found.")
    config = _require_deployed(strategy)
    request = request or StrategyControlRequest()
    runtime = dict(config.get("runtime") or {})
    if runtime.get("archived"):
        raise HTTPException(
            status_code=409,
            detail="Restore the archived strategy before starting it.",
        )
    now = datetime.now(timezone.utc)
    if config.get("mode") == "live":
        if not settings.ENABLE_LIVE_TRADING:
            raise HTTPException(
                status_code=403,
                detail="Broker orders are disabled. Set ENABLE_LIVE_TRADING=true after reviewing safeguards.",
            )
        if not request.confirm_live:
            raise HTTPException(
                status_code=400,
                detail="Explicit confirmation is required before resuming real Upstox execution.",
            )
        runtime["live_armed_at"] = now.isoformat()
    runtime.pop("manual_exit_blocked_date", None)
    windows = list(runtime.get("trading_windows") or [])
    if not windows or windows[-1].get("end") is not None:
        windows.append({"start": now.isoformat(), "end": None})
    runtime["trading_windows"] = windows
    runtime["last_error"] = None
    config["runtime"] = runtime
    strategy.config_json = config
    strategy.status = StrategyStatusEnum.RUNNING
    instance = await _load_instance(db, strategy_id)
    if instance:
        instance.status = StrategyStatusEnum.RUNNING
        instance.started_at = now
        instance.stopped_at = None
    await db.commit()
    strategy_runtime.notify_strategy_change(
        str(config.get("symbol", "")), str(config.get("timeframe", "5m"))
    )
    return {"status": "running", "strategy_id": strategy_id}


@router.post("/{strategy_id}/pause")
async def pause_strategy(strategy_id: int, db: AsyncSession = Depends(get_db)):
    """Pause new entries while continuing to monitor and manage any open position."""
    strategy = await db.get(StrategyConfig, strategy_id)
    if not strategy:
        raise HTTPException(status_code=404, detail="Strategy not found.")
    config = _require_deployed(strategy)
    runtime = dict(config.get("runtime") or {})
    now = datetime.now(timezone.utc)
    _close_active_window(runtime, now)
    runtime["live_armed_at"] = None
    config["runtime"] = runtime
    strategy.config_json = config
    strategy.status = StrategyStatusEnum.PAUSED
    instance = await _load_instance(db, strategy_id)
    if instance:
        instance.status = StrategyStatusEnum.PAUSED
        instance.stopped_at = now
    await db.commit()
    strategy_runtime.notify_strategy_change(
        str(config.get("symbol", "")), str(config.get("timeframe", "5m"))
    )
    return {"status": "paused", "strategy_id": strategy_id}


@router.post("/{strategy_id}/stop")
async def stop_strategy(strategy_id: int, db: AsyncSession = Depends(get_db)):
    """Stop new entries; retain positions and history for inspection."""
    strategy = await db.get(StrategyConfig, strategy_id)
    if not strategy:
        raise HTTPException(status_code=404, detail="Strategy not found.")
    config = _require_deployed(strategy)
    runtime = dict(config.get("runtime") or {})
    now = datetime.now(timezone.utc)
    _close_active_window(runtime, now)
    runtime["live_armed_at"] = None
    config["runtime"] = runtime
    strategy.config_json = config
    strategy.status = StrategyStatusEnum.STOPPED
    instance = await _load_instance(db, strategy_id)
    if instance:
        instance.status = StrategyStatusEnum.STOPPED
        instance.stopped_at = now
    await db.commit()
    strategy_runtime.notify_strategy_change(
        str(config.get("symbol", "")), str(config.get("timeframe", "5m"))
    )
    return {"status": "stopped", "strategy_id": strategy_id}


@router.post("/{strategy_id}/archive")
async def archive_strategy(strategy_id: int, db: AsyncSession = Depends(get_db)):
    """Hide a stopped, flat strategy while preserving all of its history."""
    strategy = await db.get(StrategyConfig, strategy_id)
    if not strategy:
        raise HTTPException(status_code=404, detail="Strategy not found.")
    config = _require_deployed(strategy)
    runtime = dict(config.get("runtime") or {})
    if runtime.get("archived"):
        return {"status": "archived", "strategy_id": strategy_id}

    instance = await _load_instance(db, strategy_id)
    if instance:
        if str(instance.current_position or "FLAT").upper() != "FLAT":
            raise HTTPException(
                status_code=409,
                detail="Close the open position before archiving this strategy.",
            )
        open_position_id = await db.scalar(
            select(PaperPosition.id)
            .where(
                PaperPosition.strategy_instance_id == instance.id,
                PaperPosition.status == PositionStatusEnum.OPEN,
            )
            .limit(1)
        )
        if open_position_id is not None:
            raise HTTPException(
                status_code=409,
                detail="Close the open position before archiving this strategy.",
            )
        pending_broker_order_id = await db.scalar(
            select(BrokerOrder.id)
            .where(
                BrokerOrder.strategy_instance_id == instance.id,
                func.upper(BrokerOrder.status).in_(
                    ("PENDING", "SUBMITTED", "OPEN", "PARTIALLY_FILLED")
                ),
            )
            .limit(1)
        )
        if pending_broker_order_id is not None or runtime.get("pending_order"):
            raise HTTPException(
                status_code=409,
                detail="Wait for the pending broker order to settle before archiving this strategy.",
            )

    now = datetime.now(timezone.utc)
    _close_active_window(runtime, now)
    runtime["live_armed_at"] = None
    runtime["archived"] = True
    runtime["archived_at"] = now.isoformat()
    config["runtime"] = runtime
    strategy.config_json = config
    strategy.status = StrategyStatusEnum.STOPPED
    if instance:
        instance.status = StrategyStatusEnum.STOPPED
        instance.stopped_at = now
    await db.commit()
    await upstox_market_feed.set_client_instrument_keys(
        f"strategy-paper:{strategy_id}",
        set(),
    )
    strategy_runtime.notify_strategy_change(
        str(config.get("symbol", "")), str(config.get("timeframe", "5m"))
    )
    return {"status": "archived", "strategy_id": strategy_id}


@router.post("/{strategy_id}/restore")
async def restore_strategy(strategy_id: int, db: AsyncSession = Depends(get_db)):
    """Restore an archived strategy in the stopped state."""
    strategy = await db.get(StrategyConfig, strategy_id)
    if not strategy:
        raise HTTPException(status_code=404, detail="Strategy not found.")
    config = _require_deployed(strategy)
    runtime = dict(config.get("runtime") or {})
    if not runtime.get("archived"):
        raise HTTPException(status_code=409, detail="Strategy is not archived.")

    runtime["archived"] = False
    runtime.pop("archived_at", None)
    runtime["live_armed_at"] = None
    config["runtime"] = runtime
    strategy.config_json = config
    strategy.status = StrategyStatusEnum.STOPPED
    instance = await _load_instance(db, strategy_id)
    if instance:
        instance.status = StrategyStatusEnum.STOPPED
        instance.stopped_at = datetime.now(timezone.utc)
    await db.commit()
    strategy_runtime.notify_strategy_change(
        str(config.get("symbol", "")), str(config.get("timeframe", "5m"))
    )
    return {"status": "stopped", "strategy_id": strategy_id}