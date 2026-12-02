"""Paper positions and trade history API."""

import math

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from backend.app.core.db import get_db
from backend.app.models import (
    Instrument,
    PaperPosition,
    PaperTrade,
    PositionStatusEnum,
    StrategyConfig,
    StrategyInstance,
)

router = APIRouter()


def _is_algoverse_option_basket(config: dict | None) -> bool:
    if not isinstance(config, dict):
        return False
    if config.get("source") != "algoverse" or config.get("mode") != "paper":
        return False
    strategy = config.get("strategy_config")
    cases = strategy.get("cases", []) if isinstance(strategy, dict) else []
    return any(
        str(leg.get("segment") or "").lower() == "option"
        or leg.get("option_type") is not None
        or leg.get("strike") is not None
        for case in cases if isinstance(case, dict)
        for leg in case.get("legs", []) if isinstance(leg, dict)
    )


def _is_dashboard_position(position: PaperPosition, config: dict | None) -> bool:
    if _is_algoverse_option_basket(config):
        return False
    if (
        position.parent_position_id
        or position.leg_id is not None
        or position.option_type
        or position.strike is not None
        or str(position.instrument_key or "").startswith(("NSE_FO|", "BSE_FO|"))
    ):
        return False
    try:
        entry_price = float(position.entry_price)
        quantity = float(position.quantity)
    except (TypeError, ValueError):
        return False
    return (
        math.isfinite(entry_price)
        and entry_price > 0
        and math.isfinite(quantity)
        and quantity > 0
    )


@router.get("/positions")
async def list_positions(db: AsyncSession = Depends(get_db)):
    """List single-instrument paper positions that can use underlying-price marks."""
    query = (
        select(PaperPosition, Instrument, StrategyConfig)
        .join(Instrument, PaperPosition.instrument_id == Instrument.id)
        .outerjoin(
            StrategyInstance,
            StrategyInstance.id == PaperPosition.strategy_instance_id,
        )
        .outerjoin(
            StrategyConfig,
            StrategyConfig.id == StrategyInstance.strategy_id,
        )
        .where(PaperPosition.status == PositionStatusEnum.OPEN)
    )
    result = await db.execute(query)
    rows = result.all()

    positions_list = []
    for pos, inst, strategy in rows:
        if not _is_dashboard_position(
            pos,
            strategy.config_json if strategy is not None else None,
        ):
            continue
        positions_list.append({
            "id": pos.id,
            "position_id": pos.position_id,
            "symbol": inst.symbol,
            "side": str(pos.side.value if hasattr(pos.side, 'value') else pos.side),
            "quantity": float(pos.quantity or 0),
            "entry_price": float(pos.entry_price or 0),
            "current_price": float(pos.current_price or 0),
            "stop_loss": float(pos.current_sl) if pos.current_sl else None,
            "take_profit": float(pos.current_tp) if pos.current_tp else None,
            "unrealized_pnl": float(pos.unrealized_pnl or 0),
            "unrealized_pnl_pct": float(pos.unrealized_pnl_pct or 0),
            "status": str(pos.status.value if hasattr(pos.status, 'value') else pos.status),
            "opened_at": pos.opened_at.isoformat() if pos.opened_at else None
        })
    return positions_list


@router.get("/trades")
async def list_trades(limit: int = Query(100, le=500), db: AsyncSession = Depends(get_db)):
    """List closed paper trades."""
    query = select(PaperTrade, Instrument).join(Instrument, PaperTrade.instrument_id == Instrument.id).order_by(PaperTrade.exit_time.desc()).limit(limit)
    result = await db.execute(query)
    rows = result.all()

    trades_list = []
    for tr, inst in rows:
        trades_list.append({
            "id": tr.id,
            "trade_id": tr.trade_id,
            "symbol": inst.symbol,
            "side": str(tr.side.value if hasattr(tr.side, 'value') else tr.side),
            "quantity": float(tr.quantity or 0),
            "entry_price": float(tr.entry_price or 0),
            "exit_price": float(tr.exit_price or 0),
            "pnl": float(tr.net_pnl or 0),
            "pnl_pct": float(tr.pnl_pct or 0),
            "exit_reason": str(tr.exit_reason.value if hasattr(tr.exit_reason, 'value') else tr.exit_reason),
            "entry_time": tr.entry_time.isoformat() if tr.entry_time else None,
            "exit_time": tr.exit_time.isoformat() if tr.exit_time else None,
            "holding_bars": int(tr.holding_bars or 0)
        })
    return trades_list
