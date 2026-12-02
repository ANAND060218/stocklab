"""Build AI context from the live StockLab registries and APIs."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from backend.app.ai.strategy import strategy_capabilities
from backend.app.market_data.upstox_history import INSTRUMENT_KEYS
from backend.app.api.backtest import get_strategy_templates
from backend.app.api.market_data import DEFAULT_INSTRUMENTS


SUPPORTED_TIMEFRAMES = ["1m", "3m", "5m", "10m", "15m", "30m", "1h", "1d"]


def build_tool_schemas() -> list[dict[str, Any]]:
    from backend.app.ai.tools import tool_definitions

    return tool_definitions()


def build_context() -> dict[str, Any]:
    strategy = strategy_capabilities()
    templates = get_strategy_templates()
    tools = build_tool_schemas()
    context: dict[str, Any] = {
        "application": {"name": "StockLab", "mode": "single_operator", "live_order_tools": False},
        "strategy": {
            "schema_version": strategy["schema_version"],
            "schema": strategy["schema"],
            "operators": strategy["operators"],
            "condition_fields": strategy["condition_fields"],
            "leg_fields": strategy["leg_fields"],
            "templates": templates,
        },
        "indicators": strategy["indicators"],
        "market_data": {
            "instruments": DEFAULT_INSTRUMENTS,
            "upstox_instrument_symbols": sorted(INSTRUMENT_KEYS),
            "timeframes": SUPPORTED_TIMEFRAMES,
            "provider_notes": [
                "Market data tools return provider and date-range information where available.",
                "Historical option prices and Greeks may be unavailable; report this rather than infer.",
                "Index candle volume may be unavailable or an explicitly marked futures proxy.",
            ],
        },
        "application_capabilities": [
            "Existing Algoverse and Pine backtest engines",
            "Read-only registered tools for Upstox instruments, supported fundamentals/news, option chains/expiries, persisted portfolio snapshots, paper positions/trades, and deployed strategy summaries",
            "The broad market-news tool covers a documented popular-NSE watchlist; instrument-specific details are available for catalog entries with supported Upstox data",
            "The optimization API provides persistent archive-backed jobs, train/validation selection, held-out finalist evaluation, and persisted trials",
            "Optimization proposals require explicit user approval before a job is submitted",
            "The AI agent has no live-order tool and cannot place broker orders",
        ],
        "tools": tools,
    }
    encoded = json.dumps(context, sort_keys=True, default=str, separators=(",", ":")).encode("utf-8")
    context["schema_version"] = hashlib.sha256(encoded).hexdigest()[:16]
    return context
