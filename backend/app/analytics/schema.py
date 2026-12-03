"""Typed report contract and JSON Schema export for analytics consumers."""

from __future__ import annotations

from typing import Any, TypedDict


class DataQuality(TypedDict):
    price_provenance: Any | None
    synthetic_fraction: float | None
    cost_basis: str | None
    data_verification: str | None


class AnalyticsReport(TypedDict):
    schema_version: int
    equity: dict[str, Any] | None
    realized_only_equity: dict[str, Any] | None
    performance: dict[str, Any] | None
    trade_statistics: dict[str, Any] | None
    calendar_stats: dict[str, Any] | None
    robustness: dict[str, Any] | None
    data_quality: DataQuality
    warnings: list[dict[str, Any]] | None
    definitions: dict[str, str]


def analytics_report_json_schema() -> dict[str, Any]:
    """Return the JSON Schema for the stable report envelope."""
    nullable_object = {"type": ["object", "null"], "additionalProperties": True}
    nullable_array = {"type": ["array", "null"], "items": {"type": "object"}}
    nullable_string = {"type": ["string", "null"]}
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "StockLab Analytics Report",
        "type": "object",
        "additionalProperties": False,
        "required": [
            "schema_version",
            "equity",
            "realized_only_equity",
            "performance",
            "trade_statistics",
            "calendar_stats",
            "robustness",
            "data_quality",
            "warnings",
            "definitions",
        ],
        "properties": {
            "schema_version": {"type": "integer", "const": 1},
            "equity": nullable_object,
            "realized_only_equity": nullable_object,
            "performance": nullable_object,
            "trade_statistics": nullable_object,
            "calendar_stats": nullable_object,
            "robustness": nullable_object,
            "data_quality": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "price_provenance",
                    "synthetic_fraction",
                    "cost_basis",
                    "data_verification",
                ],
                "properties": {
                    "price_provenance": {},
                    "synthetic_fraction": {"type": ["number", "null"]},
                    "cost_basis": nullable_string,
                    "data_verification": nullable_string,
                },
            },
            "warnings": nullable_array,
            "definitions": {
                "type": "object",
                "additionalProperties": {"type": "string"},
            },
        },
    }
