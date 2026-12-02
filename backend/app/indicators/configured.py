"""Compatibility exports for StockLab's centralized indicator engine."""

from .engine import (
    IndicatorCalculator,
    calculate_indicator_series,
    indicator_aliases,
    indicator_column,
    indicator_data_status,
    indicator_label,
    indicator_output_labels,
    indicator_registry,
    legacy_aliases,
    normalize_indicator_settings,
)
from .registry import (
    DEFAULT_INDICATORS,
    INDICATOR_PRESETS,
    INDICATOR_TYPES,
    PARAMETER_SCHEMAS,
    PRICE_SOURCES,
)

__all__ = [
    "DEFAULT_INDICATORS",
    "INDICATOR_PRESETS",
    "INDICATOR_TYPES",
    "PARAMETER_SCHEMAS",
    "PRICE_SOURCES",
    "IndicatorCalculator",
    "calculate_indicator_series",
    "indicator_aliases",
    "indicator_column",
    "indicator_data_status",
    "indicator_label",
    "indicator_output_labels",
    "indicator_registry",
    "legacy_aliases",
    "normalize_indicator_settings",
]
