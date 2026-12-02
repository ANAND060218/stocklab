"""
Portfolio API Router - Real paper & live trading portfolio analytics, breakdowns, and state.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import settings
from backend.app.core.db import get_db
from backend.app.execution.strategy_runtime import _paper_trade_counts_toward_realized
from backend.app.models import (
    BrokerOrder,
    BrokerTrade,
    Instrument,
    PaperOrder,
    PaperTrade,
    StrategyConfig,
    StrategyInstance,
    StrategyStatusEnum,
)

router = APIRouter()
IST = ZoneInfo("Asia/Kolkata")
PORTFOLIO_CUTOFF_IST = datetime(2026, 11, 20, 0, 0, 0, tzinfo=IST)


def _to_ist(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    aware = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
    return aware.astimezone(IST)


def _ist_iso(value: datetime | None) -> str | None:
    dt = _to_ist(value)
    return dt.isoformat() if dt is not None else None


def _enum_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    raw = getattr(value, "value", value)
    return str(raw)


class PortfolioSummary(BaseModel):
    cash: float
    positions_value: float
    total_value: float
    today_pnl: float
    today_pnl_pct: float
    total_pnl: float
    total_pnl_pct: float
    open_positions: int
    margin_used: float
    margin_available: float
    active_strategies: int
    total_strategies: int
    mode: str = "paper"
    live_trading_enabled: bool = False


async def _load_strategy_rows(db: AsyncSession) -> list[tuple[StrategyConfig, StrategyInstance]]:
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
    return [(s, i) for s, i in rows if (s.config_json or {}).get("runtime", {}).get("deployed")]


def _resolve_mode(requested: str) -> str:
    req = (requested or "auto").strip().lower()
    if req == "real" and settings.ENABLE_LIVE_TRADING:
        return "real"
    if req == "paper":
        return "paper"
    return "real" if settings.ENABLE_LIVE_TRADING else "paper"


def _build_period_buckets(
    trades: list[dict[str, Any]],
    orders: list[dict[str, Any]],
    period: str,
) -> list[dict[str, Any]]:
    buckets: dict[str, dict[str, Any]] = {}

    def ensure_bucket(dt: datetime) -> dict[str, Any]:
        if period == "daily":
            key = dt.strftime("%Y-%m-%d")
            label = dt.strftime("%d %b %Y")
        elif period == "weekly":
            iso_year, iso_week, _ = dt.isocalendar()
            monday = dt - timedelta(days=dt.weekday())
            sunday = monday + timedelta(days=6)
            key = f"{iso_year}-W{iso_week:02d}"
            label = f"{monday.strftime('%d %b')} – {sunday.strftime('%d %b')}"
        else:
            key = dt.strftime("%Y-%m")
            label = dt.strftime("%b %Y")

        if key not in buckets:
            buckets[key] = {
                "key": key,
                "label": label,
                "trades": 0,
                "orders": 0,
                "wins": 0,
                "losses": 0,
                "win_rate": 0.0,
                "gross_pnl": 0.0,
                "charges": 0.0,
                "net_pnl": 0.0,
                "cumulative_pnl": 0.0,
            }
        return buckets[key]

    for trade in trades:
        dt = trade["_exit_dt"]
        b = ensure_bucket(dt)
        b["trades"] += 1
        net = float(trade["net_pnl"])
        if net > 0:
            b["wins"] += 1
        elif net < 0:
            b["losses"] += 1
        b["gross_pnl"] += float(trade["gross_pnl"])
        b["charges"] += float(trade["charges"])
        b["net_pnl"] += net

    for order in orders:
        dt = order.get("_dt")
        if dt is not None:
            b = ensure_bucket(dt)
            b["orders"] += 1

    ordered = [buckets[k] for k in sorted(buckets.keys())]
    running = 0.0
    for b in ordered:
        b["gross_pnl"] = round(b["gross_pnl"], 2)
        b["charges"] = round(b["charges"], 2)
        b["net_pnl"] = round(b["net_pnl"], 2)
        running = round(running + b["net_pnl"], 2)
        b["cumulative_pnl"] = running
        b["win_rate"] = round((b["wins"] / b["trades"]) * 100.0, 1) if b["trades"] else 0.0
    return ordered


async def _compute_portfolio_analytics(db: AsyncSession, mode: str) -> dict[str, Any]:
    strategy_rows = await _load_strategy_rows(db)
    target_mode_val = "live" if mode == "real" else "paper"

    matching_strategies: list[tuple[StrategyConfig, StrategyInstance]] = []
    instance_to_strategy: dict[int, tuple[StrategyConfig, StrategyInstance]] = {}
    for strat, inst in strategy_rows:
        cfg = strat.config_json or {}
        rt = cfg.get("runtime") or {}
        if rt.get("archived"):
            continue
        cfg_mode = str(cfg.get("mode") or "paper").lower()
        if cfg_mode == target_mode_val:
            matching_strategies.append((strat, inst))
            instance_to_strategy[inst.id] = (strat, inst)

    inst_rows = (await db.execute(select(Instrument))).scalars().all()
    instrument_by_id = {inst.id: inst.symbol for inst in inst_rows}

    normalized_trades: list[dict[str, Any]] = []
    normalized_orders: list[dict[str, Any]] = []
    orders_by_instance: dict[int, int] = defaultdict(int)
    trades_by_instance: dict[int, list[dict[str, Any]]] = defaultdict(list)

    if mode == "paper":
        raw_trades = (
            await db.execute(select(PaperTrade).order_by(PaperTrade.exit_time.asc(), PaperTrade.id.asc()))
        ).scalars().all()
        for t in raw_trades:
            if not _paper_trade_counts_toward_realized(t):
                continue
            if t.strategy_instance_id not in instance_to_strategy:
                continue
            exit_dt = _to_ist(t.exit_time or t.entry_time)
            if exit_dt is None or exit_dt < PORTFOLIO_CUTOFF_IST:
                continue
            entry_dt = _to_ist(t.entry_time) or exit_dt
            strat_pair = instance_to_strategy.get(t.strategy_instance_id or -1)
            strat_name = strat_pair[0].name if strat_pair else (t.trading_symbol or instrument_by_id.get(t.instrument_id, "Paper Trade"))
            strat_id = strat_pair[0].id if strat_pair else None
            symbol = (
                (strat_pair[0].config_json or {}).get("symbol")
                if strat_pair
                else instrument_by_id.get(t.instrument_id, t.trading_symbol or "")
            )
            item = {
                "id": t.id,
                "trade_id": t.trade_id,
                "strategy_id": strat_id,
                "strategy_instance_id": t.strategy_instance_id,
                "strategy_name": strat_name,
                "symbol": symbol or "",
                "trading_symbol": t.trading_symbol or symbol or "",
                "side": _enum_str(t.side, "BUY"),
                "quantity": float(t.quantity or 0),
                "entry_price": round(float(t.entry_price or 0), 2),
                "exit_price": round(float(t.exit_price or 0), 2),
                "gross_pnl": round(float(t.gross_pnl or 0), 2),
                "charges": round(float(t.total_charges or 0), 2),
                "net_pnl": round(float(t.net_pnl or 0), 2),
                "exit_reason": _enum_str(t.exit_reason, "SIGNAL"),
                "entry_time": entry_dt.isoformat(),
                "exit_time": exit_dt.isoformat(),
                "_exit_dt": exit_dt,
            }
            normalized_trades.append(item)
            if t.strategy_instance_id is not None:
                trades_by_instance[t.strategy_instance_id].append(item)

        raw_orders = (
            await db.execute(select(PaperOrder).order_by(PaperOrder.created_at.desc(), PaperOrder.id.desc()))
        ).scalars().all()
        for o in raw_orders:
            if o.strategy_instance_id not in instance_to_strategy:
                continue
            dt = _to_ist(o.filled_at or o.created_at)
            if dt is not None and dt < PORTFOLIO_CUTOFF_IST:
                continue
            strat_pair = instance_to_strategy.get(o.strategy_instance_id or -1)
            strat_name = strat_pair[0].name if strat_pair else (o.trading_symbol or instrument_by_id.get(o.instrument_id, "Paper Order"))
            strat_id = strat_pair[0].id if strat_pair else None
            symbol = (
                (strat_pair[0].config_json or {}).get("symbol")
                if strat_pair
                else instrument_by_id.get(o.instrument_id, o.trading_symbol or "")
            )
            item = {
                "id": o.id,
                "order_id": o.order_id,
                "parent_order_id": o.parent_order_id,
                "strategy_id": strat_id,
                "strategy_instance_id": o.strategy_instance_id,
                "strategy_name": strat_name,
                "symbol": symbol or "",
                "trading_symbol": o.trading_symbol or symbol or "",
                "side": _enum_str(o.side, "BUY"),
                "quantity": float(o.quantity or 0),
                "price": round(float(o.avg_fill_price or o.price or o.market_price or 0), 2),
                "status": _enum_str(o.status, "FILLED"),
                "created_at": dt.isoformat() if dt else None,
                "_dt": dt,
            }
            normalized_orders.append(item)
            if o.strategy_instance_id is not None:
                orders_by_instance[o.strategy_instance_id] += 1
    else:
        raw_trades = (
            await db.execute(select(BrokerTrade).order_by(BrokerTrade.exit_time.asc(), BrokerTrade.id.asc()))
        ).scalars().all()
        for t in raw_trades:
            exit_dt = _to_ist(t.exit_time or t.entry_time)
            if exit_dt is None:
                continue
            entry_dt = _to_ist(t.entry_time) or exit_dt
            strat_pair = instance_to_strategy.get(t.strategy_instance_id)
            strat_name = strat_pair[0].name if strat_pair else instrument_by_id.get(t.instrument_id, "Live Trade")
            strat_id = strat_pair[0].id if strat_pair else None
            symbol = (
                (strat_pair[0].config_json or {}).get("symbol")
                if strat_pair
                else instrument_by_id.get(t.instrument_id, "")
            )
            item = {
                "id": t.id,
                "trade_id": t.trade_id,
                "strategy_id": strat_id,
                "strategy_instance_id": t.strategy_instance_id,
                "strategy_name": strat_name,
                "symbol": symbol or "",
                "trading_symbol": symbol or "",
                "side": _enum_str(t.side, "BUY"),
                "quantity": float(t.quantity or 0),
                "entry_price": round(float(t.entry_price or 0), 2),
                "exit_price": round(float(t.exit_price or 0), 2),
                "gross_pnl": round(float(t.gross_pnl or 0), 2),
                "charges": round(float(t.total_charges or 0), 2),
                "net_pnl": round(float(t.net_pnl or 0), 2),
                "exit_reason": _enum_str(t.exit_reason, "SIGNAL"),
                "entry_time": entry_dt.isoformat(),
                "exit_time": exit_dt.isoformat(),
                "_exit_dt": exit_dt,
            }
            normalized_trades.append(item)
            trades_by_instance[t.strategy_instance_id].append(item)

        raw_orders = (
            await db.execute(select(BrokerOrder).order_by(BrokerOrder.submitted_at.desc(), BrokerOrder.id.desc()))
        ).scalars().all()
        for o in raw_orders:
            dt = _to_ist(o.submitted_at)
            strat_pair = instance_to_strategy.get(o.strategy_instance_id)
            strat_name = strat_pair[0].name if strat_pair else instrument_by_id.get(o.instrument_id, "Live Order")
            strat_id = strat_pair[0].id if strat_pair else None
            symbol = (
                (strat_pair[0].config_json or {}).get("symbol")
                if strat_pair
                else instrument_by_id.get(o.instrument_id, "")
            )
            item = {
                "id": o.id,
                "order_id": o.broker_order_id or o.client_order_id,
                "parent_order_id": None,
                "strategy_id": strat_id,
                "strategy_instance_id": o.strategy_instance_id,
                "strategy_name": strat_name,
                "symbol": symbol or "",
                "trading_symbol": symbol or "",
                "side": _enum_str(o.side, "BUY"),
                "quantity": float(o.quantity or 0),
                "price": round(float(o.avg_fill_price or o.price or 0), 2),
                "status": _enum_str(o.status, "SUBMITTED"),
                "created_at": dt.isoformat() if dt else None,
                "_dt": dt,
            }
            normalized_orders.append(item)
            orders_by_instance[o.strategy_instance_id] += 1

    normalized_trades.sort(key=lambda t: t["_exit_dt"])

    initial_capital = float(settings.PAPER_INITIAL_CAPITAL or 500000.0)
    realized_pnl = round(sum(t["net_pnl"] for t in normalized_trades), 2)
    gross_pnl = round(sum(t["gross_pnl"] for t in normalized_trades), 2)
    total_charges = round(sum(t["charges"] for t in normalized_trades), 2)

    unrealized_pnl = 0.0
    open_positions: list[dict[str, Any]] = []
    strategy_breakdown: list[dict[str, Any]] = []
    active_strategies = 0

    for strat, inst in matching_strategies:
        cfg = dict(strat.config_json or {})
        rt = cfg.get("runtime") or {}
        archived = bool(rt.get("archived"))
        status_str = _enum_str(strat.status, "stopped").lower()
        if status_str == "running" and not archived:
            active_strategies += 1

        inst_unrealized = float(inst.unrealized_pnl or 0.0)
        unrealized_pnl += inst_unrealized

        inst_trades = trades_by_instance.get(inst.id, [])
        # Fall back to instance.realized_pnl if no trade rows matched (keeps parity with Strategy cards)
        strat_realized = (
            round(sum(t["net_pnl"] for t in inst_trades), 2)
            if inst_trades
            else round(float(inst.realized_pnl or 0.0), 2)
        )
        strat_charges = round(sum(t["charges"] for t in inst_trades), 2)
        strat_wins = sum(1 for t in inst_trades if t["net_pnl"] > 0)
        strat_losses = sum(1 for t in inst_trades if t["net_pnl"] < 0)
        strat_trade_count = len(inst_trades) if inst_trades else int(inst.total_trades or 0)
        strat_win_rate = (
            round((strat_wins / len(inst_trades)) * 100.0, 1)
            if inst_trades
            else round(
                (float(inst.winning_trades or 0) / max(1, int(inst.total_trades or 0))) * 100.0,
                1,
            )
            if int(inst.total_trades or 0) > 0
            else 0.0
        )

        pos_snap = rt.get("paper_position_snapshot") or {}
        legs = (
            pos_snap.get("legs") or []
            if inst.current_position != "FLAT" and isinstance(pos_snap, dict)
            else []
        )
        latest_quote = rt.get("last_quote") or {}
        current_price = float(latest_quote.get("price") or inst.avg_entry_price or 0.0)

        strategy_breakdown.append({
            "strategy_id": strat.id,
            "instance_id": inst.id,
            "name": strat.name,
            "symbol": cfg.get("symbol", ""),
            "timeframe": cfg.get("timeframe", ""),
            "mode": mode,
            "status": status_str,
            "archived": archived,
            "position": inst.current_position or "FLAT",
            "quantity": float(inst.position_qty or 0),
            "trades": strat_trade_count,
            "orders": orders_by_instance.get(inst.id, 0),
            "wins": strat_wins if inst_trades else int(inst.winning_trades or 0),
            "losses": strat_losses,
            "win_rate": strat_win_rate,
            "realized_pnl": strat_realized,
            "unrealized_pnl": round(inst_unrealized, 2),
            "total_pnl": round(strat_realized + inst_unrealized, 2),
            "charges": strat_charges,
            "legs": legs,
        })

        if inst.current_position and inst.current_position != "FLAT":
            open_positions.append({
                "strategy_id": strat.id,
                "instance_id": inst.id,
                "strategy_name": strat.name,
                "symbol": cfg.get("symbol", ""),
                "timeframe": cfg.get("timeframe", ""),
                "side": inst.current_position,
                "quantity": float(inst.position_qty or 0),
                "entry_price": round(float(inst.avg_entry_price or 0), 2),
                "current_price": round(current_price, 2),
                "stop_loss": inst.current_sl,
                "take_profit": inst.current_tp,
                "realized_pnl": strat_realized,
                "unrealized_pnl": round(inst_unrealized, 2),
                "total_pnl": round(strat_realized + inst_unrealized, 2),
                "legs": legs,
            })

    unrealized_pnl = round(unrealized_pnl, 2)
    total_pnl = round(realized_pnl + unrealized_pnl, 2)

    today_ist = datetime.now(IST).date()
    today_realized = round(
        sum(t["net_pnl"] for t in normalized_trades if t["_exit_dt"].date() == today_ist),
        2,
    )
    today_pnl = round(today_realized + unrealized_pnl, 2)

    wins_list = [t["net_pnl"] for t in normalized_trades if t["net_pnl"] > 0]
    losses_list = [t["net_pnl"] for t in normalized_trades if t["net_pnl"] < 0]
    total_trades_count = len(normalized_trades)
    win_count = len(wins_list)
    loss_count = len(losses_list)
    gross_profit = sum(wins_list)
    gross_loss = abs(sum(losses_list))

    # Cumulative equity curve & max drawdown
    equity_curve: list[dict[str, Any]] = []
    running_pnl = 0.0
    peak_equity = initial_capital
    max_drawdown = 0.0
    max_drawdown_pct = 0.0

    for t in normalized_trades:
        running_pnl = round(running_pnl + t["net_pnl"], 2)
        equity = round(initial_capital + running_pnl, 2)
        if equity > peak_equity:
            peak_equity = equity
        dd = peak_equity - equity
        if dd > max_drawdown:
            max_drawdown = round(dd, 2)
            max_drawdown_pct = round((dd / peak_equity) * 100.0, 2) if peak_equity > 0 else 0.0
        equity_curve.append({
            "time": int(t["_exit_dt"].timestamp()),
            "date": t["_exit_dt"].strftime("%d %b %H:%M"),
            "cumulative_pnl": running_pnl,
            "equity": equity,
            "trade_pnl": t["net_pnl"],
            "strategy_name": t["strategy_name"],
        })

    daily = _build_period_buckets(normalized_trades, normalized_orders, "daily")
    weekly = _build_period_buckets(normalized_trades, normalized_orders, "weekly")
    monthly = _build_period_buckets(normalized_trades, normalized_orders, "monthly")

    strategy_breakdown.sort(key=lambda s: s["total_pnl"], reverse=True)

    recent_trades = [
        {k: v for k, v in t.items() if k != "_exit_dt"}
        for t in reversed(normalized_trades[-100:])
    ]
    recent_orders = [
        {k: v for k, v in o.items() if k != "_dt"}
        for o in normalized_orders[:100]
    ]

    filled_orders = sum(
        1 for o in normalized_orders if "FILL" in str(o["status"]).upper() or "COMPLET" in str(o["status"]).upper()
    )

    return {
        "mode": mode,
        "live_trading_enabled": bool(settings.ENABLE_LIVE_TRADING),
        "summary": {
            "initial_capital": round(initial_capital, 2),
            "total_value": round(initial_capital + total_pnl, 2),
            "realized_pnl": realized_pnl,
            "unrealized_pnl": unrealized_pnl,
            "total_pnl": total_pnl,
            "total_pnl_pct": round((total_pnl / initial_capital) * 100.0, 2) if initial_capital else 0.0,
            "today_realized_pnl": today_realized,
            "today_pnl": today_pnl,
            "today_pnl_pct": round((today_pnl / initial_capital) * 100.0, 2) if initial_capital else 0.0,
            "gross_pnl": gross_pnl,
            "total_charges": total_charges,
            "total_trades": total_trades_count,
            "winning_trades": win_count,
            "losing_trades": loss_count,
            "win_rate": round((win_count / total_trades_count) * 100.0, 1) if total_trades_count else 0.0,
            "profit_factor": round(gross_profit / gross_loss, 2) if gross_loss > 0 else (round(gross_profit, 2) if gross_profit > 0 else 0.0),
            "avg_win": round(gross_profit / win_count, 2) if win_count else 0.0,
            "avg_loss": round(sum(losses_list) / loss_count, 2) if loss_count else 0.0,
            "best_trade": round(max((t["net_pnl"] for t in normalized_trades), default=0.0), 2),
            "worst_trade": round(min((t["net_pnl"] for t in normalized_trades), default=0.0), 2),
            "max_drawdown": max_drawdown,
            "max_drawdown_pct": max_drawdown_pct,
            "total_orders": len(normalized_orders),
            "filled_orders": filled_orders,
            "open_positions": len(open_positions),
            "active_strategies": active_strategies,
            "total_strategies": len(matching_strategies),
        },
        "equity_curve": equity_curve,
        "breakdowns": {
            "daily": daily,
            "weekly": weekly,
            "monthly": monthly,
            "by_strategy": strategy_breakdown,
        },
        "open_positions": open_positions,
        "recent_orders": recent_orders,
        "recent_trades": recent_trades,
    }


@router.get("/analytics")
async def get_portfolio_analytics(
    mode: str = Query(default="auto", description="auto | paper | real"),
    db: AsyncSession = Depends(get_db),
):
    """Get comprehensive real/paper portfolio analytics, breakdowns, orders, and trades."""
    resolved = _resolve_mode(mode)
    return await _compute_portfolio_analytics(db, resolved)


@router.get("/state", response_model=PortfolioSummary)
async def get_portfolio_state(
    mode: str = Query(default="auto"),
    db: AsyncSession = Depends(get_db),
):
    """Get current portfolio state summary computed from real paper/live trading records."""
    resolved = _resolve_mode(mode)
    analytics = await _compute_portfolio_analytics(db, resolved)
    s = analytics["summary"]
    return PortfolioSummary(
        cash=round(s["total_value"], 2),
        positions_value=round(s["unrealized_pnl"], 2),
        total_value=round(s["total_value"], 2),
        today_pnl=round(s["today_pnl"], 2),
        today_pnl_pct=round(s["today_pnl_pct"], 2),
        total_pnl=round(s["total_pnl"], 2),
        total_pnl_pct=round(s["total_pnl_pct"], 2),
        open_positions=int(s["open_positions"]),
        margin_used=0.0,
        margin_available=round(s["total_value"], 2),
        active_strategies=int(s["active_strategies"]),
        total_strategies=int(s["total_strategies"]),
        mode=resolved,
        live_trading_enabled=bool(settings.ENABLE_LIVE_TRADING),
    )


@router.get("/allocations")
async def get_allocations(
    mode: str = Query(default="auto"),
    db: AsyncSession = Depends(get_db),
):
    """Get portfolio capital allocation by deployed strategy."""
    resolved = _resolve_mode(mode)
    analytics = await _compute_portfolio_analytics(db, resolved)
    palette = ["#6366f1", "#06b6d4", "#10b981", "#f59e0b", "#ec4899", "#8b5cf6"]
    items = []
    for idx, strat in enumerate(analytics["breakdowns"]["by_strategy"]):
        items.append({
            "name": strat["name"],
            "total_pnl": strat["total_pnl"],
            "trades": strat["trades"],
            "color": palette[idx % len(palette)],
        })
    return items


@router.get("/equity-curve")
async def get_equity_curve(
    mode: str = Query(default="auto"),
    db: AsyncSession = Depends(get_db),
):
    """Returns real cumulative equity curve points."""
    resolved = _resolve_mode(mode)
    analytics = await _compute_portfolio_analytics(db, resolved)
    return analytics["equity_curve"]
