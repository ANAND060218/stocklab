"""Typed, allow-listed tools backed by StockLab application services."""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import re
import uuid
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

from fastapi import HTTPException
from sqlalchemy import func, select

from backend.app.ai.strategy import validate_strategy_config
from backend.app.core.workers import WorkPriority, current_work_priority
from backend.app.api.backtest import get_strategy_templates, run_algoverse_strategy
from backend.app.api.fundamentals import (
    get_instrument_details,
    get_market_news,
    search_instruments,
)
from backend.app.api.market_data import (
    get_candles,
    get_indicator_registry,
    get_option_chain,
    get_option_expiries,
    get_quote,
)
from backend.app.api.strategies import list_strategies
from backend.app.api.trading import list_positions, list_trades
from backend.app.models import (
    AIResearchJob,
    AIApproval,
    AIStrategyDraft,
    AIToolAudit,
    OptimizationJob,
    OptimizationTrial,
    PortfolioState,
    StrategyConfig,
    StrategyVersion,
)
from backend.app.strategies.canonical_schema import validate_canonical_strategy
from backend.app.market_data.candle_archives import (
    CandleArchiveError,
    inspect_candle_archive,
)
from backend.app.market_data.metadata_snapshots import (
    MarketDataSnapshotError,
    load_market_data_snapshot,
    snapshot_directory,
)
from backend.app.core.config import settings


ProgressCallback = Callable[[dict[str, Any]], Awaitable[None]]
ToolFunction = Callable[[dict[str, Any], Any, str, ProgressCallback | None], Awaitable[dict[str, Any]]]
_FUNCTIONS: dict[str, ToolFunction] = {}
_SCHEMAS: dict[str, dict[str, Any]] = {}
_TOOL_PERMISSIONS = {
    "get_application_context": "read",
    "get_market_data": "read",
    "list_strategy_templates": "read",
    "list_saved_strategies": "read",
    "search_instruments": "read",
    "get_instrument_details": "read",
    "get_market_news": "read",
    "get_indicator_registry": "read",
    "get_option_chain": "read",
    "get_option_expiries": "read",
    "get_portfolio_state": "read",
    "list_paper_positions": "read",
    "list_paper_trades": "read",
    "list_deployed_strategies": "read",
    "validate_strategy_config": "draft",
    "create_strategy_draft": "draft",
    "run_strategy_backtest": "backtest",
    "optimize_strategy": "optimization",
}


def register_tool(
    name: str,
    description: str,
    parameters: dict[str, Any],
    permission: str,
) -> Callable[[ToolFunction], ToolFunction]:
    def decorate(function: ToolFunction) -> ToolFunction:
        _FUNCTIONS[name] = function
        _TOOL_PERMISSIONS[name] = permission
        _SCHEMAS[name] = {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": parameters,
            },
        }
        return function
    return decorate


def tool_definitions() -> list[dict[str, Any]]:
    allowed_permissions = {"read", "draft", "backtest", "optimization"}
    return [
        _SCHEMAS[name]
        for name in sorted(_FUNCTIONS)
        if _TOOL_PERMISSIONS.get(name) in allowed_permissions
    ]


def tool_permission(name: str) -> str | None:
    return _TOOL_PERMISSIONS.get(name)


def _object(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
        "additionalProperties": False,
    }


def _compact_archive_coverage(inventory: dict[str, Any]) -> dict[str, Any]:
    underlying_by_timeframe = {}
    for timeframe, item in inventory.get("underlying_by_timeframe", {}).items():
        sessions = item.get("observed_sessions") or []
        gaps = item.get("timestamp_gaps") or []
        underlying_by_timeframe[timeframe] = {
            key: item.get(key)
            for key in (
                "archive_hash",
                "timeframe",
                "candle_count",
                "first_candle",
                "last_candle",
                "observed_session_count",
            )
        }
        underlying_by_timeframe[timeframe]["session_preview"] = (
            sessions[:3] + (sessions[-3:] if len(sessions) > 3 else [])
        )
        underlying_by_timeframe[timeframe]["gap_count"] = len(gaps)
        underlying_by_timeframe[timeframe]["gap_preview"] = gaps[:2]

    contracts = inventory.get("derivative_contracts") or []
    status_counts: dict[str, int] = {}
    for contract in contracts:
        status = str(contract.get("status", "unknown"))
        status_counts[status] = status_counts.get(status, 0) + 1
    invalid_contracts = [
        item for item in contracts if item.get("status") != "available"
    ]
    available_contracts = [
        item for item in contracts if item.get("status") == "available"
    ]
    preview_contracts = (invalid_contracts[:5] + available_contracts[:3])[:8]
    contract_preview = []
    for item in preview_contracts:
        gaps = item.get("timestamp_gaps") or []
        summary = {
            key: item.get(key)
            for key in (
                "instrument_key",
                "timeframe",
                "status",
                "from_date",
                "to_date",
                "candle_count",
                "first_candle",
                "last_candle",
                "observed_session_count",
                "reason",
            )
        }
        summary.update({
            "gap_count": len(gaps),
            "gap_preview": gaps[:2],
        })
        contract_preview.append(summary)

    return {
        "schema_version": inventory.get("schema_version"),
        "underlying_by_timeframe": underlying_by_timeframe,
        "derivative_contract_count": len(contracts),
        "derivative_status_counts": status_counts,
        "derivative_candle_count": sum(
            int(item.get("candle_count") or 0) for item in available_contracts
        ),
        "derivative_gap_count": sum(
            len(item.get("timestamp_gaps") or []) for item in available_contracts
        ),
        "contract_preview": contract_preview,
        "preview_contracts_omitted": len(contracts) - len(contract_preview),
        "archive_cache": inventory.get("archive_cache"),
    }


def _optimization_archive_sources(
    strategy_version: StrategyVersion,
) -> tuple[list[dict[str, Any]], int, int]:
    from backend.app.market_data.upstox_derivatives import UNDERLYING_KEYS

    config = strategy_version.strategy_config
    symbol = str(config.get("instrument") or "").strip().upper()
    timeframe = str(config.get("timeframe") or "").strip()
    start = config.get("from_date")
    end = config.get("to_date")
    if not symbol or not timeframe:
        raise ValueError(
            "The immutable strategy version must include an instrument and "
            "timeframe before local archives can be matched."
        )
    if bool(start) != bool(end):
        raise ValueError(
            "The immutable strategy version must have both from_date and to_date, "
            "or neither; a partial range cannot be matched safely."
        )
    if start and end:
        if not isinstance(start, str) or not isinstance(end, str):
            raise ValueError("Strategy archive dates must use YYYY-MM-DD.")
        try:
            start_date = date.fromisoformat(start)
            end_date = date.fromisoformat(end)
        except ValueError as exc:
            raise ValueError(
                "The immutable strategy version has invalid archive date boundaries."
            ) from exc
        if start_date > end_date:
            raise ValueError(
                "The strategy archive start date must not follow its end date."
            )
    else:
        start_date = None
        end_date = None

    underlying_key = UNDERLYING_KEYS.get(symbol)
    expected_underlying_keys = {symbol}
    if underlying_key:
        expected_underlying_keys.add(underlying_key)
    archive_directory = (
        Path(settings.PARQUET_DATA_DIR).expanduser().resolve()
        / "candle_archives"
    )
    underlying_manifests: list[dict[str, Any]] = []
    derivative_manifests: list[dict[str, Any]] = []
    invalid_archives = 0
    if archive_directory.exists():
        for manifest_path in archive_directory.glob("*.json"):
            archive_hash = manifest_path.stem
            if not re.fullmatch(r"[a-f0-9]{64}", archive_hash):
                continue
            try:
                manifest, _ = inspect_candle_archive(archive_hash)
            except CandleArchiveError:
                invalid_archives += 1
                continue
            if manifest.get("provider") != "upstox":
                continue
            if manifest.get("timeframe") != timeframe:
                continue
            if manifest.get("instrument_key") in expected_underlying_keys:
                if (
                    start_date is not None
                    and (
                        str(manifest.get("from_date", "")) > start_date.isoformat()
                        or str(manifest.get("to_date", "")) < end_date.isoformat()
                    )
                ):
                    continue
                underlying_manifests.append(manifest)
            elif start_date is None or (
                str(manifest.get("from_date", "")) <= end_date.isoformat()
                and str(manifest.get("to_date", "")) >= start_date.isoformat()
            ):
                derivative_manifests.append(manifest)

    requires_derivatives = any(
        str(leg.get("segment", "Option")).lower()
        in {"option", "futures", "future"}
        for case in config.get("cases", [])
        for leg in case.get("legs", [])
    )
    snapshots: list[tuple[str, dict[str, Any]]] = []
    invalid_snapshots = 0
    if requires_derivatives:
        directory = snapshot_directory()
        if directory.exists():
            for snapshot_path in directory.glob("*.json"):
                snapshot_hash = snapshot_path.stem
                if not re.fullmatch(r"[a-f0-9]{64}", snapshot_hash):
                    continue
                try:
                    payload = load_market_data_snapshot(snapshot_hash)
                except MarketDataSnapshotError:
                    invalid_snapshots += 1
                    continue
                if (
                    str(payload.get("provider", "")).casefold() == "upstox"
                    and str(payload.get("symbol", "")).strip().upper() == symbol
                    and (
                        not underlying_key
                        or payload.get("underlying_key") == underlying_key
                    )
                ):
                    snapshots.append((snapshot_hash, payload))
    else:
        snapshots.append(("", {}))

    sources: list[dict[str, Any]] = []
    for underlying_manifest in underlying_manifests:
        underlying_hash = str(underlying_manifest["archive_hash"])
        selected_start = start_date.isoformat() if start_date else str(
            underlying_manifest["from_date"]
        )
        selected_end = end_date.isoformat() if end_date else str(
            underlying_manifest["to_date"]
        )
        for snapshot_hash, snapshot in snapshots:
            contract_keys: set[str] = set()
            contracts = snapshot.get("contracts")
            if isinstance(contracts, dict):
                for rows in contracts.values():
                    if isinstance(rows, list):
                        contract_keys.update(
                            str(row["instrument_key"])
                            for row in rows
                            if isinstance(row, dict) and row.get("instrument_key")
                        )
            instrument_master = snapshot.get("instrument_master")
            if isinstance(instrument_master, list):
                contract_keys.update(
                    str(row["instrument_key"])
                    for row in instrument_master
                    if isinstance(row, dict) and row.get("instrument_key")
                )
            derivative_references = []
            if requires_derivatives:
                for manifest in derivative_manifests:
                    instrument_key = str(manifest.get("instrument_key") or "")
                    if instrument_key not in contract_keys:
                        continue
                    if (
                        str(manifest.get("from_date", "")) > selected_end
                        or str(manifest.get("to_date", "")) < selected_start
                    ):
                        continue
                    derivative_references.append({
                        "archive_hash": manifest["archive_hash"],
                        "instrument_key": instrument_key,
                        "timeframe": manifest["timeframe"],
                        "from_date": manifest["from_date"],
                        "to_date": manifest["to_date"],
                        "columns": manifest["columns"],
                    })
                if not derivative_references:
                    continue
            descriptor = {
                "strategy_version_id": strategy_version.id,
                "underlying": underlying_hash,
                "from_date": selected_start,
                "to_date": selected_end,
                "derivatives": sorted(
                    item["archive_hash"] for item in derivative_references
                ),
                "metadata_snapshot": snapshot_hash or None,
            }
            source_id = hashlib.sha256(
                json.dumps(
                    descriptor,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            sources.append({
                "source_id": source_id,
                "candle_archives": {
                    "underlying": underlying_hash,
                    "derivatives": derivative_references,
                    "underlying_by_timeframe": {timeframe: underlying_hash},
                },
                "market_data_snapshot_hash": snapshot_hash or None,
                "underlying_manifest": underlying_manifest,
                "from_date": selected_start,
                "to_date": selected_end,
                "derivative_count": len(derivative_references),
                "derivative_candle_count": sum(
                    int(manifest.get("row_count") or 0)
                    for manifest in derivative_manifests
                    if any(
                        item["instrument_key"] == manifest.get("instrument_key")
                        for item in derivative_references
                    )
                ),
            })

    sources.sort(
        key=lambda item: (
            -item["derivative_count"],
            item["underlying_manifest"]["archive_hash"],
            item["market_data_snapshot_hash"] or "",
        )
    )
    return sources, invalid_archives, invalid_snapshots


@register_tool(
    "get_application_context",
    "Discover current strategy schema, registered indicator types, conditions, template names, market limits, and tool capabilities. Use list_strategy_templates to retrieve a full template.",
    _object({}),
    "read",
)
async def get_application_context_tool(arguments: dict[str, Any], db: Any, conversation_id: str, progress_callback: ProgressCallback | None = None) -> dict[str, Any]:
    from backend.app.ai.context import build_context

    context = build_context()
    strategy = context["strategy"]
    return {
        "application": context["application"],
        "schema_version": context["schema_version"],
        "strategy": {
            "schema_version": strategy["schema_version"],
            "schema": strategy["schema"],
            "operators": strategy["operators"],
            "condition_fields": strategy["condition_fields"],
            "leg_fields": strategy["leg_fields"],
            "templates": [
                {
                    key: template.get(key)
                    for key in ("id", "name")
                }
                for template in strategy["templates"]
            ],
        },
        "indicators": sorted(context["indicators"]),
        "market_data": {
            "timeframes": context["market_data"]["timeframes"],
            "provider_notes": context["market_data"]["provider_notes"],
        },
        "application_capabilities": context["application_capabilities"],
        "tools": [tool["function"]["name"] for tool in context["tools"]],
        "note": (
            "Use get_indicator_registry for indicator parameters and outputs, "
            "and list_strategy_templates for full template configurations."
        ),
    }


@register_tool(
    "get_market_data",
    "Fetch actual current quote or historical candles using StockLab market-data services.",
    _object({
        "symbol": {"type": "string"},
        "kind": {"type": "string", "enum": ["quote", "candles"]},
        "timeframe": {"type": "string", "enum": ["1m", "3m", "5m", "10m", "15m", "30m", "1h", "1d"]},
        "days": {"type": "integer", "minimum": 1, "maximum": 30},
    }, ["symbol", "kind"]),
    "read",
)
async def get_market_data_tool(arguments: dict[str, Any], db: Any, conversation_id: str, progress_callback: ProgressCallback | None = None) -> dict[str, Any]:
    symbol = arguments["symbol"].strip()
    if arguments["kind"] == "quote":
        return await get_quote(symbol)
    timeframe = arguments.get("timeframe", "5m")
    days = max(1, min(int(arguments.get("days", 1)), 30))
    result = await get_candles(symbol, timeframe=timeframe, days=days, indicator_config="[]")
    payload = result.model_dump() if hasattr(result, "model_dump") else dict(result)
    payload["candles"] = payload.get("candles", [])[-500:]
    return payload


@register_tool(
    "list_strategy_templates",
    "List available legacy and predefined Algoverse templates; optionally filter by a search string.",
    _object({"search": {"type": "string"}}),
    "read",
)
async def list_strategy_templates_tool(arguments: dict[str, Any], db: Any, conversation_id: str, progress_callback: ProgressCallback | None = None) -> dict[str, Any]:
    templates = get_strategy_templates()
    search = str(arguments.get("search", "")).casefold()
    if search:
        templates = [
            item for item in templates
            if search in json.dumps(item, default=str).casefold()
        ]
    return {"count": len(templates), "templates": templates[:100]}


@register_tool(
    "list_saved_strategies",
    "List compact saved-strategy summaries without returning full configs. Results are paginated; use offset to read later pages. Deployed or non-execution-ready strategies cannot be snapshotted for optimization.",
    _object(
        {
            "limit": {"type": "integer", "minimum": 1, "maximum": 12},
            "offset": {"type": "integer", "minimum": 0},
        },
    ),
    "read",
)
async def list_saved_strategies_tool(arguments: dict[str, Any], db: Any, conversation_id: str, progress_callback: ProgressCallback | None = None) -> dict[str, Any]:
    limit = int(arguments.get("limit", 12))
    offset = int(arguments.get("offset", 0))
    if limit < 1 or limit > 12:
        raise ValueError("Saved-strategy page limit must be between 1 and 12.")
    if offset < 0:
        raise ValueError("Saved-strategy page offset cannot be negative.")
    total = int(
        await db.scalar(select(func.count()).select_from(StrategyConfig)) or 0
    )
    result = await db.execute(
        select(StrategyConfig)
        .order_by(StrategyConfig.created_at.desc(), StrategyConfig.id.desc())
        .offset(offset)
        .limit(limit + 1)
    )
    rows = result.scalars().all()
    has_more = len(rows) > limit
    strategies = []
    for item in rows[:limit]:
        config = item.config_json if isinstance(item.config_json, dict) else {}
        runtime = config.get("runtime")
        deployed = bool(runtime.get("deployed")) if isinstance(runtime, dict) else False
        validation = validate_canonical_strategy(config)
        execution_ready = bool(validation.get("execution_ready"))
        eligible = execution_ready and not deployed
        if deployed:
            eligibility_reason = (
                "Deployed strategies cannot be used as optimizer baselines."
            )
        elif not execution_ready:
            issues = validation.get("issues") or []
            descriptions = [
                str(issue.get("description", "Canonical validation failed."))[:120]
                for issue in issues[:2]
                if isinstance(issue, dict)
            ]
            eligibility_reason = "; ".join(descriptions) or (
                "Canonical validation did not mark this strategy execution-ready."
            )
        else:
            eligibility_reason = None
        strategies.append(
            {
                "id": item.id,
                "name": item.name,
                "description": str(item.description or "")[:120],
                "strategy_type": item.strategy_type,
                "instrument": config.get("instrument"),
                "timeframe": config.get("timeframe"),
                "deployed": deployed,
                "execution_ready": execution_ready,
                "snapshot_eligible": eligible,
                "eligibility_reason": eligibility_reason,
                "created_at": item.created_at.isoformat()
                if item.created_at
                else None,
            }
        )
    return {
        "total": total,
        "offset": offset,
        "limit": limit,
        "next_offset": offset + len(strategies) if has_more else None,
        "has_more": has_more,
        "strategies": strategies,
    }


@register_tool(
    "validate_strategy_config",
    "Validate an Algoverse JSON strategy against the current backend strategy and indicator registries. Does not save it.",
    _object({"config": {"type": "object"}}, ["config"]),
    "draft",
)
async def validate_strategy_tool(arguments: dict[str, Any], db: Any, conversation_id: str, progress_callback: ProgressCallback | None = None) -> dict[str, Any]:
    return validate_strategy_config(arguments["config"])


@register_tool(
    "create_strategy_draft",
    "Validate and save a new immutable AI strategy draft. It never overwrites existing strategies.",
    _object({"name": {"type": "string", "minLength": 1, "maxLength": 200}, "config": {"type": "object"}}, ["name", "config"]),
    "draft",
)
async def create_strategy_draft_tool(arguments: dict[str, Any], db: Any, conversation_id: str, progress_callback: ProgressCallback | None = None) -> dict[str, Any]:
    name = str(arguments.get("name", "")).strip()
    if not name:
        raise ValueError("A strategy draft name is required.")
    validation = validate_strategy_config(arguments["config"])
    if not validation["valid"]:
        return validation
    draft_id = str(uuid.uuid4())
    draft = AIStrategyDraft(
        id=draft_id,
        conversation_id=conversation_id,
        name=name[:200],
        config=validation["normalized_config"],
    )
    db.add(draft)
    await db.flush()
    return {
        "valid": True,
        "draft_id": draft_id,
        "name": draft.name,
        "config": draft.config,
        "saved_to_application_strategy_store": False,
        "next_step": "Show this draft for approval and load it into the Strategy Builder; it has not overwritten or saved an application strategy.",
    }


@register_tool(
    "search_instruments",
    "Search the current Upstox instrument catalog by category and return a bounded page of instruments.",
    _object({
        "query": {"type": "string", "maxLength": 50},
        "category": {"type": "string", "enum": ["all", "stocks", "indices", "commodities", "derivatives", "currencies", "mutual_funds", "other"]},
        "page": {"type": "integer", "minimum": 1},
        "page_size": {"type": "integer", "minimum": 1, "maximum": 50},
    }),
    "read",
)
async def search_instruments_tool(arguments: dict[str, Any], db: Any, conversation_id: str, progress_callback: ProgressCallback | None = None) -> dict[str, Any]:
    result = await search_instruments(
        query=str(arguments.get("query", ""))[:50],
        category=str(arguments.get("category", "stocks")),
        page=max(1, int(arguments.get("page", 1))),
        page_size=max(1, min(int(arguments.get("page_size", 20)), 50)),
    )
    return result


@register_tool(
    "get_instrument_details",
    "Fetch actual Upstox quote, supported fundamentals, and instrument-specific news by its Upstox instrument key.",
    _object({"instrument_key": {"type": "string", "minLength": 3, "maxLength": 120}}, ["instrument_key"]),
    "read",
)
async def get_instrument_details_tool(arguments: dict[str, Any], db: Any, conversation_id: str, progress_callback: ProgressCallback | None = None) -> dict[str, Any]:
    return await get_instrument_details(instrument_key=arguments["instrument_key"])


@register_tool(
    "get_market_news",
    "Fetch recent Upstox market news for the documented popular NSE index and liquid-equity coverage only.",
    _object({}),
    "read",
)
async def get_market_news_tool(arguments: dict[str, Any], db: Any, conversation_id: str, progress_callback: ProgressCallback | None = None) -> dict[str, Any]:
    return await get_market_news()


@register_tool(
    "get_indicator_registry",
    "List indicator types, supported parameters, outputs, and data requirements from the live StockLab indicator registry.",
    _object({}),
    "read",
)
async def get_indicator_registry_tool(arguments: dict[str, Any], db: Any, conversation_id: str, progress_callback: ProgressCallback | None = None) -> dict[str, Any]:
    return await get_indicator_registry()


@register_tool(
    "get_option_chain",
    "Fetch a current Upstox option chain for an underlying and optional expiry; reports provider errors without estimating unavailable contracts.",
    _object({
        "symbol": {"type": "string", "minLength": 1, "maxLength": 40},
        "expiry_date": {"type": "string", "maxLength": 40},
    }, ["symbol"]),
    "read",
)
async def get_option_chain_tool(arguments: dict[str, Any], db: Any, conversation_id: str, progress_callback: ProgressCallback | None = None) -> dict[str, Any]:
    return await get_option_chain(
        symbol=arguments["symbol"],
        expiry_date=arguments.get("expiry_date"),
    )


@register_tool(
    "get_option_expiries",
    "Fetch currently active Upstox option expiries for an underlying.",
    _object({"symbol": {"type": "string", "minLength": 1, "maxLength": 40}}, ["symbol"]),
    "read",
)
async def get_option_expiries_tool(arguments: dict[str, Any], db: Any, conversation_id: str, progress_callback: ProgressCallback | None = None) -> dict[str, Any]:
    return await get_option_expiries(symbol=arguments["symbol"])


@register_tool(
    "get_portfolio_state",
    "Read the latest persisted portfolio snapshot. Returns unavailable when no real snapshot exists; never supplies example or simulated portfolio values.",
    _object({}),
    "read",
)
async def get_portfolio_state_tool(arguments: dict[str, Any], db: Any, conversation_id: str, progress_callback: ProgressCallback | None = None) -> dict[str, Any]:
    state = (
        await db.execute(
            select(PortfolioState)
            .order_by(PortfolioState.snapshot_time.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if state is None:
        return {"available": False, "message": "No persisted portfolio snapshot is available."}
    return {
        "available": True,
        "snapshot_time": state.snapshot_time.isoformat() if state.snapshot_time else None,
        "cash": state.available_capital,
        "total_capital": state.total_capital,
        "daily_pnl": state.daily_pnl,
        "realized_pnl_total": state.realized_pnl_total,
        "unrealized_pnl": state.unrealized_pnl,
        "open_positions": state.open_positions,
        "used_margin": state.used_margin,
        "active_strategies": state.active_strategies,
    }


@register_tool(
    "list_paper_positions",
    "List actual currently open paper positions, bounded to 100 records; this tool does not place or change orders.",
    _object({}),
    "read",
)
async def list_paper_positions_tool(arguments: dict[str, Any], db: Any, conversation_id: str, progress_callback: ProgressCallback | None = None) -> dict[str, Any]:
    positions = await list_positions(db)
    return {"count": len(positions), "positions": positions[:100], "mode": "paper"}


@register_tool(
    "list_paper_trades",
    "List actual closed paper trades, with a bounded result limit.",
    _object({"limit": {"type": "integer", "minimum": 1, "maximum": 100}}),
    "read",
)
async def list_paper_trades_tool(arguments: dict[str, Any], db: Any, conversation_id: str, progress_callback: ProgressCallback | None = None) -> dict[str, Any]:
    limit = max(1, min(int(arguments.get("limit", 50)), 100))
    trades = await list_trades(limit=limit, db=db)
    return {"count": len(trades), "trades": trades, "mode": "paper"}


@register_tool(
    "list_deployed_strategies",
    "List persisted deployed paper/live strategies and their recorded metrics, read-only; does not activate or modify any strategy.",
    _object({}),
    "read",
)
async def list_deployed_strategies_tool(arguments: dict[str, Any], db: Any, conversation_id: str, progress_callback: ProgressCallback | None = None) -> dict[str, Any]:
    strategies = await list_strategies(db)
    return {"count": len(strategies), "strategies": strategies[:100]}


async def _run_backtest(config: dict[str, Any]) -> dict[str, Any]:
    validation = validate_strategy_config(config)
    if not validation["valid"]:
        raise ValueError("; ".join(validation["errors"]))
    result = await run_algoverse_strategy(validation["normalized_config"])
    if not isinstance(result, dict):
        raise RuntimeError("The Algoverse engine returned an unsupported result.")
    return result


def _summary(result: dict[str, Any]) -> dict[str, Any]:
    fields = (
        "run_name", "instrument", "timeframe", "initial_capital", "final_equity",
        "net_pnl", "total_return_pct", "total_trades", "winning_trades",
        "losing_trades", "win_rate", "profit_factor", "max_drawdown_pct",
        "sharpe_ratio", "sortino_ratio", "expectancy", "data_source",
        "underlying_data_source", "pricing_mode", "pricing_warning",
        "volume_data_source", "volume_data_warning", "actual_first_candle",
        "actual_last_candle", "requested_from_date", "requested_to_date",
        "reasons_breakdown", "diagnostics",
    )
    summary = {key: result[key] for key in fields if key in result}
    summary["trades"] = result.get("trades", [])[:100]
    summary["trade_count_returned"] = len(summary["trades"])
    summary["equity_curve"] = result.get("equity_curve", [])[-500:]
    for key in (
        "candle_archives",
        "market_data_snapshot_hash",
        "market_data_fingerprint",
        "underlying_data_fingerprint",
    ):
        if key in result:
            summary[key] = result[key]
    return summary


def _backtest_tool_summary(summary: dict[str, Any]) -> dict[str, Any]:
    response = dict(summary)
    archives = response.pop("candle_archives", None)
    if isinstance(archives, dict):
        derivatives = archives.get("derivatives")
        response["archive_references_persisted"] = bool(archives.get("underlying"))
        response["derivative_archive_count"] = (
            len(derivatives) if isinstance(derivatives, list) else 0
        )
    else:
        response["archive_references_persisted"] = False
        response["derivative_archive_count"] = 0
    return response


@register_tool(
    "run_strategy_backtest",
    "Run an actual historical Algoverse backtest using the existing StockLab quantitative engine.",
    _object({"config": {"type": "object"}}, ["config"]),
    "backtest",
)
async def run_strategy_backtest_tool(arguments: dict[str, Any], db: Any, conversation_id: str, progress_callback: ProgressCallback | None = None) -> dict[str, Any]:
    job = AIResearchJob(
        id=str(uuid.uuid4()),
        conversation_id=conversation_id,
        job_type="backtest",
        status="running",
        progress=5,
        request=arguments["config"],
    )
    db.add(job)
    await db.flush()
    await db.commit()
    try:
        if progress_callback:
            await progress_callback({"job_id": job.id, "status": "running", "progress": 5, "phase": "backtest"})
        result = await _run_backtest(arguments["config"])
        summary = _summary(result)
        job.status = "completed"
        job.progress = 100
        job.result = summary
        job.completed_at = datetime.now(timezone.utc)
        await db.flush()
        await db.commit()
        if progress_callback:
            await progress_callback({"job_id": job.id, "status": "completed", "progress": 100, "phase": "backtest"})
        return {"job_id": job.id, **_backtest_tool_summary(summary)}
    except asyncio.CancelledError:
        job.status = "cancelled"
        job.completed_at = datetime.now(timezone.utc)
        await db.flush()
        await db.commit()
        if progress_callback:
            await progress_callback({
                "job_id": job.id,
                "status": "cancelled",
                "progress": job.progress,
                "phase": "backtest",
            })
        raise
    except Exception as exc:
        job.status = "failed"
        job.error = str(exc)[:2000]
        job.completed_at = datetime.now(timezone.utc)
        await db.flush()
        if progress_callback:
            await progress_callback({"job_id": job.id, "status": "failed", "progress": job.progress, "phase": "backtest"})
        raise


_PATH_COMPONENT = re.compile(r"^[A-Za-z0-9_-]+$")
_OPTIMIZABLE_NAMES = {
    "period", "fast", "slow", "signal", "multiplier", "band_multiplier",
    "oversold", "overbought", "rsi_buy_min", "rsi_buy_max", "rsi_sell_min",
    "rsi_sell_max", "sl_mult", "rr_ratio", "transaction_sl_pct",
    "transaction_tp_pct", "stop_loss_pct", "take_profit_pct",
    "rhs_value", "rhs_upper_value", "start_hour", "start_min",
    "exit_hour", "exit_min", "trail_start_r", "trail_mult",
}


def _set_numeric_path(target: dict[str, Any], path: str, value: float) -> None:
    parts = path.split(".")
    if not parts or any(not _PATH_COMPONENT.fullmatch(part) for part in parts):
        raise ValueError(f"Invalid parameter path: {path}")
    if parts[-1] not in _OPTIMIZABLE_NAMES:
        raise ValueError(f"Parameter is not declared optimizable: {path}")
    current: Any = target
    for part in parts[:-1]:
        if isinstance(current, list):
            if not part.isdigit() or int(part) >= len(current):
                raise ValueError(f"Invalid list index in parameter path: {path}")
            current = current[int(part)]
        elif isinstance(current, dict) and part in current:
            current = current[part]
        else:
            raise ValueError(f"Parameter path does not exist: {path}")
    key = parts[-1]
    if isinstance(current, list):
        if not key.isdigit() or int(key) >= len(current):
            raise ValueError(f"Invalid list index in parameter path: {path}")
        current[int(key)] = value
    elif isinstance(current, dict) and key in current:
        current[key] = value
    else:
        raise ValueError(f"Parameter path does not exist: {path}")


def _metric_score(metrics: dict[str, Any], objective: str) -> float:
    mapping = {
        "return": ("total_return_pct", 1),
        "sharpe": ("sharpe_ratio", 1),
        "drawdown": ("max_drawdown_pct", -1),
    }
    if objective not in mapping:
        raise ValueError("objective must be return, sharpe, or drawdown.")
    name, direction = mapping[objective]
    value = metrics.get(name)
    if value is None:
        raise ValueError(f"Backtest did not return the objective metric {name}.")
    return float(value) * direction


@register_tool(
    "optimize_strategy",
    "Run a seeded, bounded parameter search. Each trial is measured by the existing historical backtest engine.",
    _object({
        "config": {"type": "object"},
        "search_space": {"type": "array", "maxItems": 5, "items": _object({
            "path": {"type": "string"},
            "min": {"type": "number"},
            "max": {"type": "number"},
            "step": {"type": "number", "exclusiveMinimum": 0},
        }, ["path", "min", "max", "step"])},
        "trials": {"type": "integer", "minimum": 1, "maximum": 5},
        "seed": {"type": "integer"},
        "objective": {"type": "string", "enum": ["return", "sharpe", "drawdown"]},
    }, ["config", "search_space"]),
    "legacy_optimizer_disabled",
)
async def optimize_strategy_tool(arguments: dict[str, Any], db: Any, conversation_id: str, progress_callback: ProgressCallback | None = None) -> dict[str, Any]:
    config = arguments["config"]
    validation = validate_strategy_config(config)
    if not validation["valid"]:
        return {"valid": False, "errors": validation["errors"], "trials": []}
    search_space = arguments["search_space"]
    if not search_space or len(search_space) > 5:
        raise ValueError("Provide between one and five optimizable parameters.")
    for item in search_space:
        if item["min"] >= item["max"] or item["step"] <= 0:
            raise ValueError(f"Invalid range for {item['path']}.")
        if (item["max"] - item["min"]) / item["step"] > 1000:
            raise ValueError(f"Search range for {item['path']} is too large.")

    trial_count = max(1, min(int(arguments.get("trials", 5)), 5))
    objective = arguments.get("objective", "return")
    seed = int(arguments.get("seed", 7))
    rng = random.Random(seed)
    job = AIResearchJob(
        id=str(uuid.uuid4()),
        conversation_id=conversation_id,
        job_type="optimization",
        status="running",
        progress=0,
        request={"config": config, "search_space": search_space, "trials": trial_count, "seed": seed, "objective": objective},
    )
    db.add(job)
    await db.flush()
    await db.commit()
    trials = []
    priority_token = current_work_priority.set(WorkPriority.LOWEST)
    try:
        for index in range(trial_count):
            trial_config = json.loads(json.dumps(validation["normalized_config"]))
            chosen = {}
            for parameter in search_space:
                count = int((parameter["max"] - parameter["min"]) / parameter["step"])
                value = parameter["min"] + rng.randint(0, count) * parameter["step"]
                _set_numeric_path(trial_config, parameter["path"], value)
                chosen[parameter["path"]] = value
            candidate_validation = validate_strategy_config(trial_config)
            if not candidate_validation["valid"]:
                trials.append({"trial": index + 1, "parameters": chosen, "status": "invalid", "errors": candidate_validation["errors"]})
            else:
                result = await _run_backtest(candidate_validation["normalized_config"])
                metrics = _summary(result)
                trial = {
                    "trial": index + 1,
                    "parameters": chosen,
                    "status": "completed",
                    "metrics": metrics,
                    "score": _metric_score(metrics, objective),
                }
                trials.append(trial)
            job.progress = int((index + 1) * 100 / trial_count)
            await db.commit()
            if progress_callback:
                await progress_callback({
                    "job_id": job.id,
                    "status": "running",
                    "progress": job.progress,
                    "trial": index + 1,
                    "trials": trial_count,
                    "phase": "optimization",
                })
        ranked = sorted(
            (trial for trial in trials if trial.get("status") == "completed"),
            key=lambda trial: trial["score"],
            reverse=True,
        )
        result = {
            "job_id": job.id,
            "seed": seed,
            "objective": objective,
            "trials_requested": trial_count,
            "completed_trials": len(ranked),
            "ranking_is_in_sample_only": True,
            "warning": "Candidates are ranked on the requested backtest period only. No out-of-sample validation was run.",
            "best_candidates": ranked[:5],
            "trials": trials,
        }
        job.status = "completed"
        job.progress = 100
        job.result = result
        job.completed_at = datetime.now(timezone.utc)
        await db.commit()
        if progress_callback:
            await progress_callback({
                "job_id": job.id,
                "status": "completed",
                "progress": 100,
                "phase": "optimization",
            })
        return result
    except asyncio.CancelledError:
        job.status = "cancelled"
        job.completed_at = datetime.now(timezone.utc)
        await db.flush()
        await db.commit()
        if progress_callback:
            await progress_callback({
                "job_id": job.id,
                "status": "cancelled",
                "progress": job.progress,
                "phase": "optimization",
            })
        raise
    except Exception as exc:
        job.status = "failed"
        job.error = str(exc)[:2000]
        job.completed_at = datetime.now(timezone.utc)
        await db.flush()
        if progress_callback:
            await progress_callback({
                "job_id": job.id,
                "status": "failed",
                "progress": job.progress,
                "phase": "optimization",
            })
        raise
    finally:
        current_work_priority.reset(priority_token)


@register_tool(
    "list_strategy_versions",
    "List immutable strategy versions available for optimization; does not change or deploy them.",
    _object({"strategy_id": {"type": "string"}}, ["strategy_id"]),
    "read",
)
async def list_strategy_versions_tool(
    arguments: dict[str, Any],
    db: Any,
    conversation_id: str,
    progress_callback: ProgressCallback | None = None,
) -> dict[str, Any]:
    versions = (
        await db.execute(
            select(StrategyVersion)
            .where(StrategyVersion.strategy_id == str(arguments["strategy_id"]))
            .order_by(StrategyVersion.version_number.desc())
            .limit(100)
        )
    ).scalars().all()
    return {
        "versions": [
            {
                "version_id": item.id,
                "version_number": item.version_number,
                "parent_version": item.parent_version,
                "fingerprint": item.fingerprint,
                "name": item.name,
                "created_at": item.created_at.isoformat()
                if item.created_at
                else None,
            }
            for item in versions
        ]
    }


@register_tool(
    "run_optimizer_baseline_backtest",
    "Run the selected immutable strategy version once through StockLab's existing historical backtest engine so its actual candle archives and metadata snapshot can be reused by optimization. This may request historical data from the configured provider; it never places orders.",
    _object(
        {"strategy_version_id": {"type": "string"}},
        ["strategy_version_id"],
    ),
    "backtest",
)
async def run_optimizer_baseline_backtest_tool(
    arguments: dict[str, Any],
    db: Any,
    conversation_id: str,
    progress_callback: ProgressCallback | None = None,
) -> dict[str, Any]:
    version_id = str(arguments["strategy_version_id"])
    version = await db.get(StrategyVersion, version_id)
    if version is None:
        raise ValueError("The exact immutable strategy version was not found.")
    result = await run_strategy_backtest_tool(
        {"config": deepcopy(version.strategy_config)},
        db,
        conversation_id,
        progress_callback,
    )
    job = await db.get(AIResearchJob, str(result["job_id"]))
    if job is None or job.status != "completed":
        raise RuntimeError(
            "The baseline backtest completed without a persisted result record."
        )
    job.request = {
        "purpose": "optimizer_baseline",
        "strategy_version_id": version.id,
        "strategy_version_fingerprint": version.fingerprint,
    }
    await db.commit()
    return {
        key: result[key]
        for key in (
            "job_id",
            "instrument",
            "timeframe",
            "requested_from_date",
            "requested_to_date",
            "actual_first_candle",
            "actual_last_candle",
            "total_trades",
            "net_pnl",
            "data_source",
            "archive_references_persisted",
            "derivative_archive_count",
            "market_data_snapshot_hash",
        )
        if key in result
    } | {
        "strategy_version_id": version.id,
        "archive_reuse": (
            "Actual backtest archive references are persisted with this job and "
            "can be selected by prepare_optimization."
        ),
    }


@register_tool(
    "discover_optimization_data_sources",
    "Find local Upstox candle archives and matching market-metadata snapshots for an immutable strategy version. This only inspects local manifests/snapshots; prepare_optimization verifies content and preflights every variant. If no suitable set exists, run the optimizer baseline backtest tool first.",
    _object(
        {
            "strategy_version_id": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 12},
            "offset": {"type": "integer", "minimum": 0},
        },
        ["strategy_version_id"],
    ),
    "optimization",
)
async def discover_optimization_data_sources_tool(
    arguments: dict[str, Any],
    db: Any,
    conversation_id: str,
    progress_callback: ProgressCallback | None = None,
) -> dict[str, Any]:
    version = await db.get(
        StrategyVersion,
        str(arguments["strategy_version_id"]),
    )
    if version is None:
        raise ValueError("The exact immutable strategy version was not found.")
    limit = int(arguments.get("limit", 6))
    offset = int(arguments.get("offset", 0))
    if limit < 1 or limit > 12:
        raise ValueError("Archive source page limit must be between 1 and 12.")
    if offset < 0:
        raise ValueError("Archive source page offset cannot be negative.")
    sources, invalid_archives, invalid_snapshots = _optimization_archive_sources(
        version
    )
    page = sources[offset : offset + limit]
    candidates = []
    for source in page:
        manifest = source["underlying_manifest"]
        candidates.append({
            "source_id": source["source_id"],
            "instrument": version.strategy_config.get("instrument"),
            "timeframe": manifest["timeframe"],
            "from_date": source["from_date"],
            "to_date": source["to_date"],
            "underlying_archive_hash": source["candle_archives"]["underlying"],
            "market_data_snapshot_hash": source["market_data_snapshot_hash"],
            "derivative_archive_count": source["derivative_count"],
            "derivative_candle_count": source["derivative_candle_count"],
            "content_verification": "performed during proposal preflight",
        })
    next_offset = offset + len(page)
    return {
        "status": "AVAILABLE" if sources else "NO_MATCHING_ARCHIVE_SET",
        "strategy_version_id": version.id,
        "total_sources": len(sources),
        "offset": offset,
        "limit": limit,
        "next_offset": next_offset if next_offset < len(sources) else None,
        "has_more": next_offset < len(sources),
        "invalid_archive_manifests_skipped": invalid_archives,
        "invalid_metadata_snapshots_skipped": invalid_snapshots,
        "sources": candidates,
        "next_step": (
            "Select a source_id and pass it to prepare_optimization. "
            "Its approval proposal will include the actual archive preflight."
            if sources
            else (
                "Run run_optimizer_baseline_backtest for this exact strategy "
                "version, then discover local sources again. The baseline uses "
                "the configured historical provider and does not place orders."
            )
        ),
    }


@register_tool(
    "snapshot_saved_strategy_version",
    "Create or retrieve an immutable optimizer baseline snapshot for an existing saved, non-deployed canonical strategy.",
    _object(
        {"strategy_config_id": {"type": "integer", "minimum": 1}},
        ["strategy_config_id"],
    ),
    "optimization",
)
async def snapshot_saved_strategy_version_tool(
    arguments: dict[str, Any],
    db: Any,
    conversation_id: str,
    progress_callback: ProgressCallback | None = None,
) -> dict[str, Any]:
    from backend.app.api.optimization import _snapshot_saved_strategy_version

    return await _snapshot_saved_strategy_version(
        int(arguments["strategy_config_id"]),
        db,
    )


@register_tool(
    "describe_optimization_capabilities",
    "Read the backend-verified optimization catalog in small pages. Filter by group, status, or search for relevant dimensions; use offset to continue. Does not run trials.",
    _object(
        {
            "search": {"type": "string", "maxLength": 80},
            "group": {"type": "string", "maxLength": 80},
            "status": {
                "type": "string",
                "enum": ["SUPPORTED", "PARTIAL", "NOT_SUPPORTED"],
            },
            "limit": {"type": "integer", "minimum": 1, "maximum": 12},
            "offset": {"type": "integer", "minimum": 0},
        },
    ),
    "optimization",
)
async def describe_optimization_capabilities_tool(
    arguments: dict[str, Any],
    db: Any,
    conversation_id: str,
    progress_callback: ProgressCallback | None = None,
) -> dict[str, Any]:
    from backend.app.optimization.variant_space import capability_catalog

    limit = int(arguments.get("limit", 10))
    offset = int(arguments.get("offset", 0))
    if limit < 1 or limit > 12:
        raise ValueError("Optimization catalog page limit must be between 1 and 12.")
    if offset < 0:
        raise ValueError("Optimization catalog page offset cannot be negative.")

    all_dimensions = capability_catalog()
    counts_by_status: dict[str, int] = {}
    for item in all_dimensions:
        status = str(item["status"])
        counts_by_status[status] = counts_by_status.get(status, 0) + 1
    search = str(arguments.get("search", "")).strip().casefold()
    group = str(arguments.get("group", "")).strip().casefold()
    status_filter = str(arguments.get("status", "")).strip().upper()
    filtered_dimensions = [
        item
        for item in all_dimensions
        if (not search or search in json.dumps(item, default=str).casefold())
        and (not group or str(item["group"]).casefold() == group)
        and (not status_filter or item["status"] == status_filter)
    ]
    page = filtered_dimensions[offset : offset + limit]
    next_offset = offset + len(page)
    return {
        "total_dimensions": len(filtered_dimensions),
        "catalog_dimensions": len(all_dimensions),
        "counts_by_status": counts_by_status,
        "filters": {
            "search": arguments.get("search") or None,
            "group": arguments.get("group") or None,
            "status": arguments.get("status") or None,
        },
        "offset": offset,
        "limit": limit,
        "next_offset": next_offset if next_offset < len(filtered_dimensions) else None,
        "has_more": next_offset < len(filtered_dimensions),
        "dimensions": page,
        "live_order_tool_available": False,
        "model_used_for_financial_calculation": False,
    }


@register_tool(
    "prepare_optimization",
    "Build an archive-preflighted optimizer proposal from an exact immutable strategy version. Creates a pending approval only; does not enqueue a job.",
    _object(
        {
            "strategy_version_id": {"type": "string"},
            "dimensions": {"type": "array", "items": {"type": "object"}},
            "candle_archives": {"type": "object"},
            "data_source_id": {"type": "string"},
            "source_backtest_job_id": {"type": "string"},
            "market_data_snapshot_hash": {"type": ["string", "null"]},
            "execution_mode": {
                "type": "string",
                "enum": ["full", "one_at_a_time", "seeded_sample", "condition_ablation"],
            },
            "sample_count": {"type": "integer", "minimum": 1},
            "sample_seed": {"type": "integer"},
            "objectives": {"type": "object"},
            "split_config": {"type": "object"},
            "max_trials": {"type": "integer", "minimum": 1},
            "max_runtime_seconds": {"type": "number", "exclusiveMinimum": 0},
            "max_memory_mib": {"type": "integer", "minimum": 1},
        },
        ["strategy_version_id", "dimensions", "objectives", "split_config"],
    ),
    "optimization",
)
async def prepare_optimization_tool(
    arguments: dict[str, Any],
    db: Any,
    conversation_id: str,
    progress_callback: ProgressCallback | None = None,
) -> dict[str, Any]:
    from backend.app.api.optimization import (
        OptimizationJobRequest,
        _archive_coverage_inventory,
        _preflight,
        _variant_coverage,
    )
    from backend.app.optimization.variant_space import (
        VariantDimension,
        VariantSpace,
        capability_catalog,
    )

    version_id = str(arguments["strategy_version_id"])
    version = await db.get(StrategyVersion, version_id)
    if version is None:
        raise ValueError("The exact immutable strategy version was not found.")
    base_strategy = deepcopy(version.strategy_config)
    candle_archives = arguments.get("candle_archives")
    snapshot_hash = arguments.get("market_data_snapshot_hash")
    source_backtest_job_id = arguments.get("source_backtest_job_id")
    data_source_id = arguments.get("data_source_id")
    if source_backtest_job_id and data_source_id:
        raise ValueError(
            "Choose either a persisted baseline backtest or a discovered local "
            "archive source, not both."
        )
    if source_backtest_job_id:
        baseline_job = await db.get(AIResearchJob, str(source_backtest_job_id))
        if (
            baseline_job is None
            or baseline_job.job_type != "backtest"
            or baseline_job.status != "completed"
            or not isinstance(baseline_job.result, dict)
        ):
            raise ValueError(
                "The selected baseline must be a completed persisted historical backtest."
            )
        baseline_request = (
            baseline_job.request
            if isinstance(baseline_job.request, dict)
            else {}
        )
        if (
            baseline_request.get("purpose") != "optimizer_baseline"
            or baseline_request.get("strategy_version_id") != version.id
            or baseline_request.get("strategy_version_fingerprint")
            != version.fingerprint
        ):
            raise ValueError(
                "The selected baseline backtest is not linked to this exact "
                "immutable strategy version."
            )
        baseline_result = baseline_job.result
        if (
            str(baseline_result.get("instrument", "")).strip().upper()
            != str(base_strategy.get("instrument", "")).strip().upper()
            or str(baseline_result.get("timeframe", ""))
            != str(base_strategy.get("timeframe", ""))
        ):
            raise ValueError(
                "The baseline backtest instrument and timeframe do not match "
                "the immutable strategy version."
            )
        for date_field in ("from_date", "to_date"):
            version_date = base_strategy.get(date_field)
            backtest_date = baseline_result.get(
                "requested_" + date_field
            )
            if version_date and backtest_date and str(version_date) != str(backtest_date):
                raise ValueError(
                    f"The baseline backtest {date_field} does not match the "
                    "immutable strategy version."
                )
            if not version_date:
                if not backtest_date:
                    raise ValueError(
                        "The baseline backtest did not persist its actual "
                        f"{date_field}; the archive range cannot be inferred."
                    )
                base_strategy[date_field] = str(backtest_date)
        candle_archives = baseline_result.get("candle_archives")
        snapshot_hash = baseline_result.get("market_data_snapshot_hash")
        if not isinstance(candle_archives, dict):
            raise ValueError(
                "The selected baseline has no persisted candle archive references. "
                "Run a historical baseline backtest that returns stored archive data."
            )
    elif data_source_id:
        sources, _, _ = _optimization_archive_sources(version)
        source = next(
            (item for item in sources if item["source_id"] == data_source_id),
            None,
        )
        if source is None:
            raise ValueError(
                "The selected local archive source is no longer available for "
                "this strategy version. Discover sources again."
            )
        candle_archives = source["candle_archives"]
        snapshot_hash = source["market_data_snapshot_hash"]
        base_strategy.setdefault("from_date", source["from_date"])
        base_strategy.setdefault("to_date", source["to_date"])
    if not isinstance(candle_archives, dict):
        raise ValueError(
            "Select a discovered local archive source or a completed baseline "
            "backtest before preparing optimization."
        )
    space = VariantSpace(
        spec_version=1,
        base_strategy=base_strategy,
        dimensions=[
            VariantDimension.model_validate(item)
            for item in arguments["dimensions"]
        ],
    )
    request_payload = {
        "strategy_id": version.strategy_id,
        "space": space.model_dump(mode="json"),
        "candle_archives": candle_archives,
        "market_data_snapshot_hash": snapshot_hash,
        "execution_mode": arguments.get("execution_mode", "full"),
        "sample_count": arguments.get("sample_count", 32),
        "sample_seed": arguments.get("sample_seed", 0),
        "objectives": arguments["objectives"],
        "split_config": arguments["split_config"],
        "max_trials": arguments.get("max_trials"),
        "max_runtime_seconds": arguments.get("max_runtime_seconds"),
        "max_memory_mib": arguments.get("max_memory_mib"),
    }
    request = OptimizationJobRequest.model_validate(request_payload)
    variants, candles, archive_context, fingerprint, runtime, memory = await asyncio.to_thread(
        _preflight,
        request,
    )
    coverage = [
        await _variant_coverage(item, candles, archive_context)
        for item in variants
    ]
    runnable = sum(bool(item["runnable"]) for item in coverage)
    full_archive_coverage = await _archive_coverage_inventory(
        candles,
        archive_context,
    )
    archive_coverage_summary = _compact_archive_coverage(full_archive_coverage)
    approval_id = str(uuid.uuid4())
    approval_payload = {
        "optimization_request": request.model_dump(mode="json"),
        "strategy_version_id": version.id,
        "strategy_version_fingerprint": version.fingerprint,
        "source_backtest_job_id": (
            str(source_backtest_job_id) if source_backtest_job_id else None
        ),
        "data_source_id": str(data_source_id) if data_source_id else None,
        "archive_fingerprint": fingerprint,
        "variant_count": len(variants),
        "runnable_count": runnable,
        "rejected_variants": [
            item for item in coverage if not item["runnable"]
        ],
        "estimated_runtime_seconds": round(runtime, 3),
        "estimated_memory_mib": round(memory, 2),
        "archive_coverage_summary": archive_coverage_summary,
        "objectives": request.objectives,
        "split_config": request.split_config,
    }
    db.add(
        AIApproval(
            id=approval_id,
            conversation_id=conversation_id,
            action="submit_optimization_job",
            payload=approval_payload,
            status="pending",
        )
    )
    await db.flush()
    dimension_catalog = {
        item["name"]: item
        for item in capability_catalog()
    }
    selected_dimensions = [
        {
            "name": item["name"],
            "group": dimension_catalog.get(item["name"], {}).get("group"),
            "status": dimension_catalog.get(item["name"], {}).get(
                "status", "NOT_FOUND"
            ),
            "reason": dimension_catalog.get(item["name"], {}).get("reason"),
            "proof_test": dimension_catalog.get(item["name"], {}).get("proof_test"),
        }
        for item in arguments["dimensions"]
    ]
    rejected_variants = approval_payload["rejected_variants"]
    rejection_preview_limit = 5
    rejected_preview = [
        {
            "variant_id": item.get("variant_id"),
            "reason": str(item.get("reason", ""))[:300],
        }
        for item in rejected_variants[:rejection_preview_limit]
    ]
    return {
        "approval_id": approval_id,
        "status": "AWAITING_EXPLICIT_USER_APPROVAL",
        "strategy_version_id": version.id,
        "variant_count": len(variants),
        "runnable_count": runnable,
        "rejected_variant_count": len(rejected_variants),
        "rejected_variants": rejected_preview,
        "rejected_variants_truncated": len(rejected_variants)
        > rejection_preview_limit,
        "estimated_runtime_seconds": approval_payload["estimated_runtime_seconds"],
        "estimated_memory_mib": approval_payload["estimated_memory_mib"],
        "archive_coverage": {
            "data_fingerprint": fingerprint,
            **archive_coverage_summary,
        },
        "selected_dimensions": selected_dimensions,
        "approval_action": (
            "The user must approve this exact proposal in the application before "
            "any persistent optimization job is submitted."
        ),
    }


@register_tool(
    "get_optimization_job_status",
    "Read persisted optimizer job status and progress. Progress counts come only from stored trials.",
    _object({"job_id": {"type": "string"}}, ["job_id"]),
    "optimization",
)
async def get_optimization_job_status_tool(
    arguments: dict[str, Any],
    db: Any,
    conversation_id: str,
    progress_callback: ProgressCallback | None = None,
) -> dict[str, Any]:
    job = await db.get(OptimizationJob, str(arguments["job_id"]))
    if job is None:
        raise ValueError("Optimization job was not found.")
    completed = sum(
        trial.status in {"completed", "rejected"}
        for trial in (
            await db.execute(
                select(OptimizationTrial).where(
                    OptimizationTrial.job_id == job.id
                )
            )
        ).scalars().all()
    )
    return {
        "job_id": job.id,
        "status": job.status,
        "completed_trials": completed,
        "total_trials": job.total_trials,
        "strategy_version": job.strategy_version,
        "search_method": job.search_method,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        "error": job.error,
    }


@register_tool(
    "get_optimization_job_results",
    "Read stored trial metrics, robustness assessments, provenance, and reasons. Never computes or invents financial results.",
    _object({"job_id": {"type": "string"}}, ["job_id"]),
    "optimization",
)
async def get_optimization_job_results_tool(
    arguments: dict[str, Any],
    db: Any,
    conversation_id: str,
    progress_callback: ProgressCallback | None = None,
) -> dict[str, Any]:
    job_id = str(arguments["job_id"])
    job = await db.get(OptimizationJob, job_id)
    if job is None:
        raise ValueError("Optimization job was not found.")
    rows = (
        await db.execute(
            select(OptimizationTrial).where(
                OptimizationTrial.job_id == job_id
            ).order_by(OptimizationTrial.variant_id)
        )
    ).scalars().all()
    return {
        "job_id": job_id,
        "status": job.status,
        "total_variants_tried": job.total_trials,
        "results": [
            {
                "variant_id": row.variant_id,
                "status": row.status,
                "metrics_by_segment": row.metrics_by_segment,
                "cost_basis": row.cost_basis,
                "provenance": row.provenance_summary,
                "rejection_reason": row.rejection_reason,
                "claim_labels": {
                    "metrics": "VERIFIED_ENGINE_RESULT",
                    "robustness": "STATISTICAL_OBSERVATION",
                    "conclusions": "INTERPRETATION",
                },
            }
            for row in rows
        ],
    }


async def execute_tool(
    name: str,
    arguments: dict[str, Any],
    db: Any,
    conversation_id: str,
    permissions: dict[str, bool],
    progress_callback: ProgressCallback | None = None,
) -> dict[str, Any]:
    function = _FUNCTIONS.get(name)
    if function is None:
        raise ValueError(f"Tool is not registered: {name}")
    permission = _TOOL_PERMISSIONS[name]
    if not permissions.get(permission, False):
        raise PermissionError(f"The {permission} permission is disabled for this AI tool.")
    try:
        result = await function(arguments, db, conversation_id, progress_callback)
        audit = AIToolAudit(
            conversation_id=conversation_id,
            tool_name=name,
            status="completed",
            arguments=arguments,
            result_summary=json.dumps(result, default=str)[:4000],
        )
        db.add(audit)
        await db.flush()
        return result
    except Exception as exc:
        db.add(AIToolAudit(
            conversation_id=conversation_id,
            tool_name=name,
            status="failed",
            arguments=arguments,
            result_summary=str(exc)[:1000],
        ))
        await db.flush()
        raise
