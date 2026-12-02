"""
Algoverse Unified Engine (Upstox 1:1 Specification)
Full multi-case, multi-leg options & equity backtesting engine with:
- 80+ Indicator combinations (EMA, SMA, RSI, Supertrend, MACD, Bollinger Bands, VWAP, ATR, Time, etc.)
- Crossover & comparison condition evaluator (Crosses Above/Below, >, <, ==, >=, <=, AND/OR)
- Multi-case structure (Case 1, Case 2, Case 3...) with per-case legs (up to 8 legs)
- Black-Scholes dynamic option valuation with DTE decay and IV modeling
- Intraday & Positional execution modes
- Advanced risk controls: Move SL to Cost, Re-entry, Re-execute, Daily Max Profit/Loss, Trailing SL
- Upstox Algoverse exact analytics compilation (Streaks, Drawdowns, Day-of-week, Trade Type, Monthly Matrix)
"""

import math
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, time as dtime
import hashlib
import json
from typing import Dict, Any, List, Optional
import numpy as np
import pandas as pd
from zoneinfo import ZoneInfo

from backend.app.indicators import (
    calculate_indicator_series,
    indicator_aliases,
    indicator_column,
    indicator_label,
    indicator_output_labels,
    normalize_indicator_settings,
    DEFAULT_INDICATORS,
)
from backend.app.market_data.live_candles import candle_close_time
from backend.app.optimization.caches import (
    IndicatorSeriesCache,
    SignalMaskCache,
    frame_fingerprint,
)
from backend.app.strategies.condition_registry import (
    canonical_condition_operator,
    evaluate_condition_operator,
)
from backend.app.backtest.financial import (
    calculate_published_charges,
    combine_cost_bases,
    performance_metrics,
    published_charge_profile,
)
from backend.app.costs.charges import ChargeConfigurationError
from backend.app.execution.slippage import (
    SlippageModel,
    apply_slippage,
    slippage_cost as calculate_slippage_cost,
)
from backend.app.risk.charge_calculator import ChargeCalculator

IST = ZoneInfo("Asia/Kolkata")

_VOLUME_CONDITION_REFERENCES = (
    "vwap",
    "vwma",
    "obv",
    "mfi",
    "cmf",
    "adl",
    "volume",
    "rvol",
    "relative volume",
)


def _configured_charge_total(result: Dict[str, Any]) -> float:
    total = result.get("total")
    if total is None:
        missing = result.get("unconfigured_components", [])
        raise ChargeConfigurationError(
            "Cannot calculate P&L with an unconfigured charge profile"
            + (f": {', '.join(missing)}." if missing else ".")
        )
    try:
        value = float(total)
    except (TypeError, ValueError) as exc:
        raise ChargeConfigurationError("Charge total must be numeric.") from exc
    if not math.isfinite(value) or value < 0:
        raise ChargeConfigurationError("Charge total must be finite and non-negative.")
    return value


def condition_uses_volume_data(condition: Dict[str, Any]) -> bool:
    """Identify condition operands that need traded candle volume."""
    for key in ("lhs", "indicator", "rhs_indicator"):
        value = str(condition.get(key) or "").casefold().replace("_", " ").strip()
        if any(reference in value for reference in _VOLUME_CONDITION_REFERENCES):
            return True
    return False


@dataclass
class PreparedSignalReplay:
    frame: pd.DataFrame
    condition_masks: Dict[str, np.ndarray]
    frame_hash: str


LOT_SIZES = {
    "NIFTY 50": 50,
    "NIFTY": 50,
    "^NSEI": 50,
    "BANKNIFTY": 15,
    "^NSEBANK": 15,
    "FINNIFTY": 25,
    "MIDCPNIFTY": 50,
    "RELIANCE": 250,
    "TCS": 175,
    "INFY": 400,
    "HDFCBANK": 550,
    "ICICIBANK": 700,
    "SBIN": 750,
    "DEFAULT": 25,
}

STRIKE_STEPS = {
    "NIFTY 50": 50,
    "NIFTY": 50,
    "^NSEI": 50,
    "BANKNIFTY": 100,
    "^NSEBANK": 100,
    "FINNIFTY": 50,
    "MIDCPNIFTY": 25,
    "RELIANCE": 20,
    "TCS": 20,
    "INFY": 10,
    "HDFCBANK": 10,
    "ICICIBANK": 10,
    "SBIN": 5,
    "DEFAULT": 50,
}


def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def bs_option_price(spot: float, strike: float, t_years: float, r: float = 0.07, sigma: float = 0.16, is_call: bool = True) -> float:
    """Computes Black-Scholes option price with realistic theta & delta."""
    if t_years <= 0.0001:
        intrinsic = max(0.0, spot - strike) if is_call else max(0.0, strike - spot)
        return max(0.05, intrinsic)
    
    sigma_sqrt_t = sigma * math.sqrt(t_years)
    d1 = (math.log(spot / strike) + (r + 0.5 * sigma * sigma) * t_years) / sigma_sqrt_t
    d2 = d1 - sigma_sqrt_t

    if is_call:
        price = spot * norm_cdf(d1) - strike * math.exp(-r * t_years) * norm_cdf(d2)
    else:
        price = strike * math.exp(-r * t_years) * norm_cdf(-d2) - spot * norm_cdf(-d1)

    return max(0.05, float(price))


def get_strike_from_selection(spot: float, strike_step: int, selection: str, option_type: str = "CE") -> float:
    """Calculates strike price based on ATM, OTM 1..5, ITM 1..5."""
    atm = int(round(spot / strike_step) * strike_step)
    sel = str(selection).upper()
    if sel == "ATM":
        return float(atm)
    
    offset = 1
    for part in sel.split():
        if part.isdigit():
            offset = int(part)
            break

    is_call = option_type.upper() == "CE"

    if "OTM" in sel:
        # Call OTM is above spot; Put OTM is below spot
        return float(atm + offset * strike_step if is_call else atm - offset * strike_step)
    elif "ITM" in sel:
        # Call ITM is below spot; Put ITM is above spot
        return float(atm - offset * strike_step if is_call else atm + offset * strike_step)
        
    return float(atm)


def compute_supertrend(df: pd.DataFrame, period: int = 10, multiplier: float = 3.0):
    hl2 = (df["high"] + df["low"]) / 2.0
    tr = pd.concat([
        df["high"] - df["low"],
        (df["high"] - df["close"].shift(1)).abs(),
        (df["low"] - df["close"].shift(1)).abs()
    ], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1/period, adjust=False).mean()

    basic_upper = hl2 + (multiplier * atr)
    basic_lower = hl2 - (multiplier * atr)
    final_upper = basic_upper.copy()
    final_lower = basic_lower.copy()

    supertrend = pd.Series(index=df.index, dtype=float)
    direction = pd.Series(index=df.index, dtype=int)

    closes = df["close"].values
    b_up = basic_upper.values
    b_low = basic_lower.values
    f_up = final_upper.values
    f_low = final_lower.values
    st = np.zeros(len(df))
    direct = np.ones(len(df), dtype=int)

    for i in range(1, len(df)):
        if b_up[i] < f_up[i - 1] or closes[i - 1] > f_up[i - 1]:
            f_up[i] = b_up[i]
        else:
            f_up[i] = f_up[i - 1]

        if b_low[i] > f_low[i - 1] or closes[i - 1] < f_low[i - 1]:
            f_low[i] = b_low[i]
        else:
            f_low[i] = f_low[i - 1]

        if direct[i - 1] == 1:
            if closes[i] <= f_low[i]:
                direct[i] = -1
                st[i] = f_up[i]
            else:
                direct[i] = 1
                st[i] = f_low[i]
        else:
            if closes[i] >= f_up[i]:
                direct[i] = 1
                st[i] = f_low[i]
            else:
                direct[i] = -1
                st[i] = f_up[i]

    return pd.Series(st, index=df.index), pd.Series(direct, index=df.index), atr


class AlgoverseEngine:
    """
    Executes JSON-defined strategies across real candles and compiles Algoverse-style analytics.
    """
    def __init__(
        self,
        strategy_config: Dict[str, Any],
        *,
        indicator_cache: IndicatorSeriesCache | None = None,
        signal_cache: SignalMaskCache | None = None,
    ):
        self.config = strategy_config
        self.symbol = strategy_config.get("instrument", "NIFTY 50").upper()
        self.lot_size = LOT_SIZES.get(self.symbol, LOT_SIZES["DEFAULT"])
        self.strike_step = STRIKE_STEPS.get(self.symbol, STRIKE_STEPS["DEFAULT"])
        self.initial_capital = float(strategy_config.get("capital", 100000.0))
        self.strategy_type = strategy_config.get("strategy_type", "intraday").lower()
        # Explicit case priority: sort by priority (ascending: 0 is highest priority), then case_id
        raw_cases = strategy_config.get("cases", [])
        self.cases = sorted(
            raw_cases,
            key=lambda item: (int(item.get("priority", 0) or 0), str(item.get("case_id", ""))),
        )
        self.features = strategy_config.get("features", {})
        self.trading_window = strategy_config.get("trading_window", {"start_time": "09:15", "end_time": "15:14"})
        self.risk_mgmt = strategy_config.get("risk_management", {})
        self.reentry_policy = strategy_config.get("reentry_policy") or {}
        slippage_config = strategy_config.get("slippage", 0.05)
        if isinstance(slippage_config, dict):
            if slippage_config.get("mode", "fixed_points") != "fixed_points":
                raise ValueError(
                    "AlgoverseEngine currently supports fixed_points slippage only."
                )
            self.slippage_model = SlippageModel.model_validate(slippage_config)
        else:
            self.slippage_model = SlippageModel(value=float(slippage_config))
        self.slippage = self.slippage_model.value
        self._indicator_value_columns: Dict[str, str] = {}
        self._indicator_alias_columns: Dict[str, str] = {}
        self.indicator_cache = indicator_cache
        self.signal_cache = signal_cache
        self._source_frame_hash: str | None = None
        self._prepared_condition_masks: Dict[str, np.ndarray] = {}

    def _validate_iron_condor_expiry(
        self, case: Dict[str, Any], legs: List[Dict[str, Any]]
    ) -> None:
        """Validate that multi-leg option strategies share one common listed expiry."""
        expiries = {leg.get("expiry") for leg in legs if leg.get("expiry")}
        if len(expiries) > 1:
            raise ValueError(
                f"Iron Condor legs must share one common listed expiry in case {case.get('name') or case.get('case_id', '')}."
            )

    def _is_weekday_allowed(self, weekday: int) -> bool:
        allowed_weekdays = self.trading_window.get("days_of_week")
        return allowed_weekdays is None or weekday in {
            int(day) for day in allowed_weekdays
        }

    def _prepare_indicators(self, df_input: pd.DataFrame) -> pd.DataFrame:
        df = df_input.copy()
        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC").tz_convert(IST)
        else:
            df.index = df.index.tz_convert(IST)

        # Shifted candle values
        df["prev_close"] = df["close"].shift(1)
        df["prev_open"] = df["open"].shift(1)
        df["prev_high"] = df["high"].shift(1)
        df["prev_low"] = df["low"].shift(1)

        # Centralized deterministic calculation of indicators
        indicator_config = self.config.get("indicator_config")
        base_timeframe = str(self.config.get("timeframe") or "5m").lower()
        timeframe_seconds = {
            "1m": 60,
            "3m": 180,
            "5m": 300,
            "10m": 600,
            "15m": 900,
            "30m": 1800,
            "1h": 3600,
            "1d": 86400,
        }
        base_seconds = timeframe_seconds.get(base_timeframe, 300)
        try:
            normalized_config = normalize_indicator_settings(indicator_config or [])
        except Exception:
            normalized_config = []

        grouped_configs: Dict[str, List[Dict[str, Any]]] = {}
        for config in normalized_config:
            indicator_timeframe = str(
                config.get("timeframe") or base_timeframe
            ).lower()
            duration = timeframe_seconds.get(indicator_timeframe)
            if duration is None:
                raise ValueError(
                    f"Unsupported indicator timeframe: {indicator_timeframe}."
                )
            if duration < base_seconds:
                raise ValueError(
                    f"Indicator timeframe {indicator_timeframe} is finer than the "
                    f"available strategy candles ({base_timeframe})."
                )
            grouped_configs.setdefault(indicator_timeframe, []).append(config)

        def calculate(source: pd.DataFrame, settings: List[Dict[str, Any]], timeframe: str, include_defaults: bool):
            if self.indicator_cache is None:
                return calculate_indicator_series(
                    source,
                    settings or None,
                    include_defaults=include_defaults,
                )
            return self.indicator_cache.get_or_calculate(
                source,
                timeframe,
                {
                    "settings": settings,
                    "include_defaults": include_defaults,
                },
                lambda: calculate_indicator_series(
                    source,
                    settings or None,
                    include_defaults=include_defaults,
                ),
            )

        base_configs = grouped_configs.pop(base_timeframe, [])
        try:
            calculated = calculate(
                df,
                base_configs,
                base_timeframe,
                include_defaults=True,
            )
        except Exception:
            calculated = calculate(
                df,
                normalize_indicator_settings(DEFAULT_INDICATORS),
                base_timeframe,
                include_defaults=False,
            )

        source_end = (
            df.index[-1] + pd.Timedelta(seconds=base_seconds)
            if not df.empty
            else None
        )
        for indicator_timeframe, settings in grouped_configs.items():
            duration_seconds = timeframe_seconds[indicator_timeframe]
            duration = pd.Timedelta(seconds=duration_seconds)
            rule = (
                f"{duration_seconds // 60}min"
                if duration_seconds < 86400
                else "1D"
            )
            aggregate_functions = {
                "open": "first",
                "high": "max",
                "low": "min",
                "close": "last",
                "volume": "sum",
            }
            if "indicator_volume" in df.columns:
                aggregate_functions["indicator_volume"] = "sum"
            for prefix in ("futures_",):
                if all(
                    f"{prefix}{column}" in df.columns
                    for column in ("open", "high", "low", "close", "volume")
                ):
                    aggregate_functions.update({
                        f"{prefix}open": "first",
                        f"{prefix}high": "max",
                        f"{prefix}low": "min",
                        f"{prefix}close": "last",
                        f"{prefix}volume": "sum",
                    })
            aggregate = (
                df[list(aggregate_functions)]
                .resample(
                    rule,
                    origin="start_day",
                    offset="9h15min",
                    label="left",
                    closed="left",
                )
                .agg(aggregate_functions)
                .dropna(subset=["open", "high", "low", "close"])
            )
            if source_end is not None:
                aggregate = aggregate.loc[
                    aggregate.index + duration <= source_end
                ]
            higher_calculated = calculate(
                aggregate,
                settings,
                indicator_timeframe,
                include_defaults=False,
            )
            for name, series in higher_calculated.items():
                completed = series.copy()
                completed.index = completed.index + duration
                calculated[name] = completed.reindex(df.index, method="ffill")

        self._indicator_value_columns = {}
        self._indicator_alias_columns = {}
        new_columns = {}

        for name, series in calculated.items():
            col = indicator_column(name)
            new_columns[col] = series
            self._indicator_value_columns[name.casefold()] = col
            self._indicator_alias_columns[name.casefold()] = col

        # Populate aliases from configured indicators and defaults
        all_configs = normalize_indicator_settings(DEFAULT_INDICATORS)
        if indicator_config:
            try:
                all_configs = all_configs + normalize_indicator_settings(indicator_config)
            except Exception:
                pass

        for cfg in all_configs:
            try:
                aliases = indicator_aliases(cfg)
                for alias, target_label in aliases.items():
                    target_col = self._indicator_value_columns.get(
                        target_label.casefold(), indicator_column(target_label)
                    )
                    self._indicator_alias_columns[alias.casefold()] = target_col
            except Exception:
                pass

        # Standard candle aliases
        for candle_alias, target_col in [
            ("close", "close"),
            ("current_close", "close"),
            ("current_candle_close", "close"),
            ("current candle close", "close"),
            ("open", "open"),
            ("current_open", "open"),
            ("current_candle_open", "open"),
            ("current candle open", "open"),
            ("high", "high"),
            ("current_high", "high"),
            ("current_candle_high", "high"),
            ("current candle high", "high"),
            ("low", "low"),
            ("current_low", "low"),
            ("current_candle_low", "low"),
            ("current candle low", "low"),
            ("volume", "volume"),
            ("prev_close", "prev_close"),
            ("previous_close", "prev_close"),
            ("previous_candle_close", "prev_close"),
            ("previous candle close", "prev_close"),
            ("prev_open", "prev_open"),
            ("previous_open", "prev_open"),
            ("previous_candle_open", "prev_open"),
            ("previous candle open", "prev_open"),
            ("prev_high", "prev_high"),
            ("previous_high", "prev_high"),
            ("previous_candle_high", "prev_high"),
            ("previous candle high", "prev_high"),
            ("prev_low", "prev_low"),
            ("previous_low", "prev_low"),
            ("previous_candle_low", "prev_low"),
            ("previous candle low", "prev_low"),
        ]:
            self._indicator_alias_columns[candle_alias.casefold()] = target_col

        # Legacy convenience columns for backward compatibility
        legacy_map = {
            "ema9": "ema_9_fast",
            "ema20": "ema_20_trend",
            "ema21": "ema_21_slow",
            "ema50": "ema_50_intermediate",
            "ema200": "ema_200_long_term",
            "sma20": "sma_20",
            "sma50": "sma_50",
            "vwma20": "vwma_20",
            "rsi": "rsi_14",
            "atr": "atr_14",
            "supertrend": "supertrend_10_3",
            "supertrend_dir": "supertrend_10_3_direction",
            "macd_line": "macd_12_26_9_line",
            "macd_signal": "macd_12_26_9_signal",
            "macd_hist": "macd_12_26_9_histogram",
            "bb_upper": "bollinger_20_2_upper",
            "bb_middle": "bollinger_20_2_middle",
            "bb_lower": "bollinger_20_2_lower",
            "vwap": "vwap",
        }
        for legacy_col, target in legacy_map.items():
            if target in new_columns:
                new_columns[legacy_col] = new_columns[target]
            elif target in df.columns:
                new_columns[legacy_col] = df[target]

        # Correct RSI edge cases: continuous gains (100.0), continuous losses (0.0), flat prices (50.0)
        if "rsi_14" in new_columns:
            delta = df["close"].diff()
            gain = delta.clip(lower=0).ewm(alpha=1/14, adjust=False).mean()
            loss = (-delta).clip(lower=0).ewm(alpha=1/14, adjust=False).mean()
            rsi_series = new_columns["rsi_14"].copy()
            rsi_series = rsi_series.mask((loss == 0) & (gain > 0), 100.0)
            rsi_series = rsi_series.mask((gain == 0) & (loss > 0), 0.0)
            rsi_series = rsi_series.mask((gain == 0) & (loss == 0), 50.0)
            new_columns["rsi_14"] = rsi_series
            new_columns["rsi"] = rsi_series

        # Batch insert all new columns at once to prevent fragmentation
        attrs_backup = getattr(df_input, "attrs", {}).copy()
        df = pd.concat([df, pd.DataFrame(new_columns, index=df.index)], axis=1)
        df.attrs = attrs_backup

        return df

    def _resolve_indicator_val(self, key: str, i: int, df: pd.DataFrame) -> float:
        """Resolves indicator or price value for bar i."""
        if i < 0 or i >= len(df):
            return float("nan")

        raw_str = str(key).strip()
        k_lower = raw_str.casefold()

        # Synthetic multi-component price levels
        if k_lower in ("hl2", "hl_2"):
            return float((df["high"].iloc[i] + df["low"].iloc[i]) / 2.0)
        if k_lower in ("hlc3", "hlc_3"):
            return float((df["high"].iloc[i] + df["low"].iloc[i] + df["close"].iloc[i]) / 3.0)
        if k_lower in ("ohlc4", "ohlc_4"):
            return float((df["open"].iloc[i] + df["high"].iloc[i] + df["low"].iloc[i] + df["close"].iloc[i]) / 4.0)

        # Standard candle fields recognized regardless of indicator preparation
        candle_fields = {
            "current candle close": "close",
            "current_candle_close": "close",
            "current close": "close",
            "current_close": "close",
            "close": "close",
            "current candle open": "open",
            "current_candle_open": "open",
            "current open": "open",
            "current_open": "open",
            "open": "open",
            "current candle high": "high",
            "current_candle_high": "high",
            "current high": "high",
            "current_high": "high",
            "high": "high",
            "current candle low": "low",
            "current_candle_low": "low",
            "current low": "low",
            "current_low": "low",
            "low": "low",
            "volume": "volume",
            "previous candle close": "prev_close",
            "previous_candle_close": "prev_close",
            "prev close": "prev_close",
            "prev_close": "prev_close",
            "previous candle open": "prev_open",
            "previous_candle_open": "prev_open",
            "prev open": "prev_open",
            "prev_open": "prev_open",
            "previous candle high": "prev_high",
            "previous_candle_high": "prev_high",
            "prev high": "prev_high",
            "prev_high": "prev_high",
            "previous candle low": "prev_low",
            "previous_candle_low": "prev_low",
            "prev low": "prev_low",
            "prev_low": "prev_low",
        }
        if k_lower in candle_fields:
            col_target = candle_fields[k_lower]
            if col_target in df.columns:
                val = df[col_target].iloc[i]
                return float(val) if pd.notna(val) else float("nan")
            if col_target.startswith("prev_"):
                base_col = col_target.replace("prev_", "")
                if base_col in df.columns and i > 0:
                    val = df[base_col].iloc[i - 1]
                    return float(val) if pd.notna(val) else float("nan")

        # 1. Direct column match in dataframe
        if raw_str in df.columns:
            val = df[raw_str].iloc[i]
            return float(val) if pd.notna(val) else float("nan")

        # 2. Case-insensitive alias map
        if hasattr(self, "_indicator_alias_columns") and k_lower in self._indicator_alias_columns:
            col = self._indicator_alias_columns[k_lower]
            if col in df.columns:
                val = df[col].iloc[i]
                return float(val) if pd.notna(val) else float("nan")

        # 3. Case-insensitive value column map
        if hasattr(self, "_indicator_value_columns") and k_lower in self._indicator_value_columns:
            col = self._indicator_value_columns[k_lower]
            if col in df.columns:
                val = df[col].iloc[i]
                return float(val) if pd.notna(val) else float("nan")

        # 4. Standard indicator_column normalization
        cleaned_col = indicator_column(raw_str)
        if cleaned_col in df.columns:
            val = df[cleaned_col].iloc[i]
            return float(val) if pd.notna(val) else float("nan")

        # 5. Fallback regex alphanumeric match
        import re
        reg_clean = re.sub(r'[^a-z0-9_]', '', k_lower.replace(" ", "_").replace("-", "_"))
        reg_clean = re.sub(r'_+', '_', reg_clean).strip('_')
        if reg_clean in df.columns:
            val = df[reg_clean].iloc[i]
            return float(val) if pd.notna(val) else float("nan")

        # 6. Parse numeric literal string
        try:
            return float(raw_str)
        except (ValueError, TypeError):
            pass

        # Unknown indicator - raise validation error!
        raise ValueError(f"Unknown indicator or candle field '{raw_str}'")

    def _eval_condition(
        self,
        cond: Dict[str, Any],
        i: int,
        df: pd.DataFrame,
        t: datetime,
    ) -> bool | None:
        """Evaluates a single condition like 'Close Crosses Above EMA 20' or 'Time >= 09:20'."""
        lhs_raw = str(cond.get("lhs") if cond.get("lhs") is not None else (cond.get("indicator") or "")).strip()
        op_raw = str(cond.get("op") if cond.get("op") is not None else (cond.get("operator") or "==")).strip()
        rhs_type = str(cond.get("rhs_type", "value")).strip().lower()
        rhs_val = cond.get("rhs_value") if cond.get("rhs_value") is not None else cond.get("value")
        rhs_ind = cond.get("rhs_indicator")
        rhs_upper = cond.get("rhs_upper_value")
        lhs_offset = max(0, int(cond.get("lhs_offset", 0) or 0))
        rhs_offset = max(0, int(cond.get("rhs_offset", 0) or 0))
        lookback = int(cond.get("lookback", 0) or 0)

        # Canonicalize operator from registry
        canonical_op = canonical_condition_operator(op_raw)
        if canonical_op is None:
            # Unimplemented / unsupported operator - NEVER silently treat as true!
            return False

        # Special Time check
        if "TIME" in lhs_raw.upper():
            target_str = str(rhs_val if rhs_val is not None else "09:20")
            parts = target_str.split(":")
            target_m = int(parts[0]) * 60 + int(parts[1]) if len(parts) >= 2 else 560
            curr_m = t.hour * 60 + t.minute
            if canonical_op in [">=", "GREATER_OR_EQUAL", "GREATER_EQUAL"]:
                return curr_m >= target_m
            elif canonical_op in ["<=", "LESS_OR_EQUAL", "LESS_EQUAL"]:
                return curr_m <= target_m
            elif canonical_op in [">", "ABOVE", "GREATER_THAN"]:
                return curr_m > target_m
            elif canonical_op in ["<", "BELOW", "LESS_THAN"]:
                return curr_m < target_m
            elif canonical_op in ["==", "=", "EQUALS"]:
                return curr_m == target_m
            elif canonical_op in ["!=", "<>", "NOT_EQUAL"]:
                return curr_m != target_m
            return curr_m >= target_m

        # Special Day of Week check
        if "DAY" in lhs_raw.upper():
            target_day = str(rhs_val or "").strip().lower()
            current_day = t.strftime("%A").lower()
            if canonical_op in ["==", "EQUALS"]:
                return current_day == target_day
            elif canonical_op in ["!=", "NOT_EQUAL"]:
                return current_day != target_day
            return current_day == target_day

        # Candle offsets
        lhs_idx = i - lhs_offset
        rhs_idx = i - rhs_offset
        if lhs_idx < 0:
            return False

        try:
            curr_lhs = self._resolve_indicator_val(lhs_raw, lhs_idx, df)
            prev_lhs = self._resolve_indicator_val(lhs_raw, lhs_idx - 1, df) if lhs_idx > 0 else curr_lhs
        except ValueError:
            return False

        if rhs_type == "indicator" and rhs_ind:
            if rhs_idx < 0:
                return False
            try:
                curr_rhs = self._resolve_indicator_val(rhs_ind, rhs_idx, df)
                prev_rhs = self._resolve_indicator_val(rhs_ind, rhs_idx - 1, df) if rhs_idx > 0 else curr_rhs
            except ValueError:
                return False
        else:
            try:
                curr_rhs = float(rhs_val)
                prev_rhs = curr_rhs
            except (ValueError, TypeError):
                curr_rhs = float("nan")
                prev_rhs = float("nan")

        close_aliases = {
            "close",
            "current close",
            "current_close",
            "current candle close",
            "current_candle_close",
        }
        use_futures_close = (
            rhs_type == "indicator"
            and "vwap" in str(rhs_ind or "").casefold()
            and lhs_raw.casefold() in close_aliases
            and "futures_close" in df.columns
        )
        if use_futures_close:
            curr_lhs = float(df["futures_close"].iloc[lhs_idx])
            prev_lhs = (
                float(df["futures_close"].iloc[lhs_idx - 1])
                if lhs_idx > 0
                else curr_lhs
            )

        if (
            df.attrs.get("backtest_ignore_missing_volume_conditions")
            and condition_uses_volume_data(cond)
        ):
            availability = df.get("indicator_volume_available")
            if availability is not None and not bool(availability.iloc[i]):
                return None
            if not all(
                math.isfinite(value)
                for value in (curr_lhs, curr_rhs, prev_lhs, prev_rhs)
            ):
                return None

        # History for RISING / FALLING
        lhs_history = []
        if canonical_op in ("RISING", "FALLING"):
            if not math.isfinite(curr_rhs):
                curr_rhs = 0.0
                prev_rhs = 0.0
            effective_lookback = max(1, lookback)
            start_k = max(0, lhs_idx - effective_lookback)
            for k in range(start_k, lhs_idx + 1):
                try:
                    lhs_history.append(
                        float(df["futures_close"].iloc[k])
                        if use_futures_close
                        else self._resolve_indicator_val(lhs_raw, k, df)
                    )
                except ValueError:
                    return False

        # Windowed crossover check if lookback > 1 (e.g. crossover occurred within the last N candles)
        if canonical_op in ("CROSSES_ABOVE", "CROSSES_BELOW") and lookback > 1:
            effective_lookback = min(lookback, lhs_idx)
            for k in range(lhs_idx - effective_lookback + 1, lhs_idx + 1):
                try:
                    k_curr_l = (
                        float(df["futures_close"].iloc[k])
                        if use_futures_close
                        else self._resolve_indicator_val(lhs_raw, k, df)
                    )
                    k_prev_l = (
                        float(df["futures_close"].iloc[k - 1])
                        if use_futures_close
                        else self._resolve_indicator_val(lhs_raw, k - 1, df)
                    )
                    if rhs_type == "indicator" and rhs_ind:
                        k_curr_r = self._resolve_indicator_val(rhs_ind, k, df)
                        k_prev_r = self._resolve_indicator_val(rhs_ind, k - 1, df)
                    else:
                        k_curr_r = float(rhs_val)
                        k_prev_r = k_curr_r
                except (ValueError, TypeError):
                    continue
                if not all(math.isfinite(x) for x in (k_curr_l, k_prev_l, k_curr_r, k_prev_r)):
                    continue
                if canonical_op == "CROSSES_ABOVE" and k_prev_l <= k_prev_r and k_curr_l > k_curr_r:
                    return True
                elif canonical_op == "CROSSES_BELOW" and k_prev_l >= k_prev_r and k_curr_l < k_prev_r:
                    return True
            return False

        values = {
            "current_lhs": curr_lhs,
            "current_rhs": curr_rhs,
            "previous_lhs": prev_lhs,
            "previous_rhs": prev_rhs,
            "lhs_history": lhs_history,
            "condition": {
                "rhs_upper_value": rhs_upper,
                "rhs_value": rhs_val,
                "lookback": lookback,
            },
        }

        eval_result = evaluate_condition_operator(canonical_op, values)
        return bool(eval_result) if eval_result is not None else False

    def _eval_condition_node(
        self,
        node: Dict[str, Any],
        i: int,
        df: pd.DataFrame,
        t: datetime,
    ) -> bool | None:
        nested = node.get("conditions") if node.get("conditions") is not None else node.get("children")
        if nested is not None:
            return self._eval_condition_group(nested, i, df, t)
        return self._eval_condition(node, i, df, t)

    def _eval_condition_group(self, cond_list: List[Dict[str, Any]] | Dict[str, Any], i: int, df: pd.DataFrame, t: datetime) -> bool:
        if isinstance(cond_list, dict):
            nested = cond_list.get("conditions") if cond_list.get("conditions") is not None else cond_list.get("children")
            if nested is not None:
                cond_list = nested
            else:
                return self._eval_condition(cond_list, i, df, t)

        if not cond_list:
            return True

        result: bool | None = None
        join_with = "AND"

        for idx, cond in enumerate(cond_list):
            cond_res = self._eval_condition_node(cond, i, df, t)

            if cond_res is None:
                if result is None:
                    join_with = str(cond.get("join", "AND")).upper()
                    continue
                cond_res = join_with != "OR"

            if result is None:
                result = cond_res
            else:
                if join_with == "OR":
                    result = result or cond_res
                else:
                    result = result and cond_res

            join_with = str(cond.get("join", "AND")).upper()

        return True if result is None else result

    @staticmethod
    def _condition_key(conditions: Any) -> str:
        encoded = json.dumps(
            conditions,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def _condition_mask(
        self,
        conditions: List[Dict[str, Any]] | Dict[str, Any],
        df: pd.DataFrame,
    ) -> np.ndarray:
        key = self._condition_key(conditions)
        cached = self._prepared_condition_masks.get(key)
        if cached is not None:
            return cached

        condition_list = conditions if isinstance(conditions, list) else [conditions]

        def calculate_mask() -> np.ndarray:
            return np.fromiter(
                (
                    self._eval_condition_group(
                        conditions,
                        index,
                        df,
                        df.index[index],
                    )
                    for index in range(len(df))
                ),
                dtype=np.bool_,
                count=len(df),
            )

        if self.signal_cache is None:
            mask = calculate_mask()
        else:
            if self._source_frame_hash is None:
                self._source_frame_hash = frame_fingerprint(df)
            mask = self.signal_cache.get_or_calculate(
                df,
                condition_list,
                calculate_mask,
                frame_hash=self._source_frame_hash,
            )
        self._prepared_condition_masks[key] = mask
        return mask

    def _condition_matches(
        self,
        conditions: List[Dict[str, Any]] | Dict[str, Any],
        index: int,
        df: pd.DataFrame,
    ) -> bool:
        if index < 0 or index >= len(df):
            return False
        return bool(self._condition_mask(conditions, df)[index])

    def _exit_rule_reason(
        self,
        position: Dict[str, Any],
        df: pd.DataFrame,
        index: int,
        timestamp: pd.Timestamp,
        spot: float,
    ) -> str | None:
        rules = self.config.get("exit_rules") or {}
        if not rules:
            return None

        entry_price = float(position.get("entry_spot", spot))
        entry_index = int(position.get("entry_index", index))
        action = str(
            (position.get("legs") or [{}])[0].get("action", "BUY")
        ).upper()
        direction = 1 if action == "BUY" else -1
        high = float(df["high"].iloc[index])
        low = float(df["low"].iloc[index])

        stop_points = rules.get("stop_loss_points")
        target_points = rules.get("take_profit_points")
        reward_to_risk = rules.get("reward_to_risk")
        if target_points is None and stop_points is not None and reward_to_risk is not None:
            target_points = float(stop_points) * float(reward_to_risk)
        if stop_points is not None:
            stop_price = entry_price - direction * float(stop_points)
            stop_hit = low <= stop_price if direction > 0 else high >= stop_price
            if stop_hit:
                return "Point Stop Loss Hit"
        if target_points is not None:
            target_price = entry_price + direction * float(target_points)
            target_hit = high >= target_price if direction > 0 else low <= target_price
            if target_hit:
                return "Point Take Profit Hit"

        max_holding = rules.get("max_holding_candles")
        if max_holding is not None and index - entry_index >= int(max_holding):
            return "Maximum Holding Candles Reached"

        square_off_time = rules.get("square_off_time")
        if square_off_time:
            square_off_hour, square_off_minute = [
                int(value) for value in str(square_off_time).split(":")
            ]
            if timestamp.hour * 60 + timestamp.minute >= (
                square_off_hour * 60 + square_off_minute
            ):
                return f"{square_off_time} Square-Off"

        trailing = rules.get("fixed_trailing_stop") or {}
        if trailing:
            activation = float(trailing["activation_points"])
            step = float(trailing["step_points"])
            offset = float(trailing.get("break_even_offset_points", 0.0))
            peak = float(position.get("peak_close", entry_price))
            peak = max(peak, spot) if direction > 0 else min(peak, spot)
            position["peak_close"] = peak
            favorable_move = (peak - entry_price) * direction
            if favorable_move >= activation:
                candidate = peak - direction * step
                if direction > 0:
                    trail_price = max(
                        float(position.get("trailing_stop_price", entry_price)),
                        candidate,
                        entry_price + offset,
                    )
                    position["trailing_stop_price"] = trail_price
                    if spot <= trail_price:
                        return "Fixed Step Trailing Stop Hit"
                else:
                    trail_price = min(
                        float(position.get("trailing_stop_price", entry_price)),
                        candidate,
                        entry_price - offset,
                    )
                    position["trailing_stop_price"] = trail_price
                    if spot >= trail_price:
                        return "Fixed Step Trailing Stop Hit"
        return None

    def prepare_signal_replay(self, candles: pd.DataFrame) -> PreparedSignalReplay:
        frame_hash = frame_fingerprint(candles)
        self._source_frame_hash = frame_hash
        frame = self._prepare_indicators(candles)
        self._prepared_condition_masks = {}
        for case in self.cases:
            for conditions in (
                case.get("entry_when", []),
                case.get("exit_when", []),
            ):
                self._condition_mask(conditions, frame)
        return PreparedSignalReplay(
            frame=frame,
            condition_masks=dict(self._prepared_condition_masks),
            frame_hash=frame_hash,
        )

    async def run(
        self,
        df_input: pd.DataFrame,
        derivative_data: Any = None,
        *,
        prepared_signals: PreparedSignalReplay | None = None,
        live_position_state: Dict[str, Any] | None = None,
        live_option_quotes: Dict[str, Dict[str, Any]] | None = None,
        live_evaluation_time: datetime | pd.Timestamp | None = None,
        initial_daily_pnl: float | None = None,
    ) -> Dict[str, Any]:
        if prepared_signals is not None:
            self._source_frame_hash = prepared_signals.frame_hash
            self._prepared_condition_masks = dict(
                prepared_signals.condition_masks
            )
        else:
            self._prepared_condition_masks = {}
            self._source_frame_hash = (
                frame_fingerprint(df_input)
                if self.signal_cache is not None
                else None
            )
        uses_derivative_data = any(
            str(leg.get("segment", "Option")).lower()
            in {"option", "future", "futures"}
            for case in self.cases
            for leg in case.get("legs", [])
        )
        if derivative_data is not None and uses_derivative_data:
            return await self._run_backtest_with_derivatives(
                df_input,
                derivative_data,
                prepared_signals=prepared_signals,
            )
        if self.config.get("_live_mode"):
            if live_position_state is not None:
                return self._run_live_position(
                    df_input,
                    live_position_state,
                    live_option_quotes or {},
                    live_evaluation_time,
                    initial_daily_pnl,
                )
            return self._run_backtest(
                df_input,
                live_only=True,
                prepared_signals=prepared_signals,
                initial_daily_trans_count=int(
                    self.config.get("_live_daily_trans_count", 0) or 0
                ),
                initial_daily_pnl=float(
                    self.config.get("_live_daily_pnl", 0.0) or 0.0
                ),
            )
        if live_position_state is not None:
            return self._run_live_position(
                df_input,
                live_position_state,
                live_option_quotes or {},
                live_evaluation_time,
                initial_daily_pnl,
            )
        return self._run_backtest(
            df_input,
            prepared_signals=prepared_signals,
        )

    async def _run_backtest_with_derivatives(
        self,
        df_input: pd.DataFrame,
        derivative_data: Any,
        *,
        prepared_signals: PreparedSignalReplay | None = None,
    ) -> Dict[str, Any]:
        df = self._prepare_indicators(df_input)

        start_h, start_m = [int(x) for x in self.trading_window.get("start_time", "09:15").split(":")]
        end_h, end_m = [int(x) for x in self.trading_window.get("end_time", "15:14").split(":")]
        start_tod = start_h * 60 + start_m
        end_tod = end_h * 60 + end_m

        max_daily_trans = self.risk_mgmt.get("max_transactions_per_day", 2)
        daily_max_profit = float(self.risk_mgmt.get("daily_max_profit", 1e9))
        daily_max_loss = float(self.risk_mgmt.get("daily_max_loss", -1e9))

        current_date = None
        daily_trans_count = 0
        daily_pnl = 0.0
        active_position = None
        equity = float(self.initial_capital)
        running_cum_profit = 0.0
        entry_rejections: List[Dict[str, Any]] = []
        entry_signal_count = 0

        trades: List[Dict[str, Any]] = []
        equity_curve: List[Dict[str, Any]] = []

        times = df.index
        closes = df["close"].values
        n = len(df)

        for i in range(1, n):
            t = times[i]
            cur_d = t.date()
            tod = t.hour * 60 + t.minute
            cur_spot = float(closes[i])

            if cur_d != current_date:
                current_date = cur_d
                daily_trans_count = 0
                daily_pnl = 0.0

            # 1. Manage active position
            if active_position is not None:
                exit_rules = self.config.get("exit_rules") or {}
                option_point_exits = any(
                    exit_rules.get(key) is not None
                    for key in ("stop_loss_points", "take_profit_points")
                )
                option_ohlc_by_key = {}
                for leg in active_position.get("all_legs", []):
                    if leg.get("exit_reason") is not None:
                        continue
                    key = leg["instrument_key"]
                    if option_point_exits and callable(
                        getattr(derivative_data, "ohlc_at", None)
                    ):
                        option_ohlc_by_key[key] = await derivative_data.ohlc_at(
                            key, t
                        )
                    p = await derivative_data.price_at(key, t)
                    if p is not None:
                        leg["current_premium"] = float(p)
                    is_buy = leg["action"].upper() == "BUY"
                    cur_prem = float(leg["current_premium"])
                    ent_prem = float(leg["entry_premium"])
                    qty = float(leg["qty"])
                    if is_buy:
                        pnl = (cur_prem - ent_prem - self.slippage) * qty
                    else:
                        pnl = (ent_prem - cur_prem - self.slippage) * qty
                    leg["pnl"] = round(pnl, 2)

                    leg_sl_type = str(leg.get("sl_type") or "pct").lower()
                    leg_sl_pts = leg.get("sl_pts")
                    leg_sl_pct = leg.get("sl_pct")
                    leg_tp_type = str(leg.get("tp_type") or "pct").lower()
                    leg_tp_pts = leg.get("tp_pts")
                    leg_tp_pct = leg.get("tp_pct")

                    sl_hit = False
                    if leg.get("exit_reason") is None:
                        if leg_sl_type == "pts" and leg_sl_pts is not None and float(leg_sl_pts) > 0:
                            points_diff = (ent_prem - cur_prem) if is_buy else (cur_prem - ent_prem)
                            sl_hit = points_diff >= float(leg_sl_pts)
                        elif leg_sl_pct is not None and float(leg_sl_pct) > 0:
                            cost = ent_prem * qty
                            sl_hit = pnl <= -(cost * float(leg_sl_pct) / 100.0)

                    tp_hit = False
                    if leg.get("exit_reason") is None and not sl_hit:
                        if leg_tp_type == "pts" and leg_tp_pts is not None and float(leg_tp_pts) > 0:
                            points_diff = (cur_prem - ent_prem) if is_buy else (ent_prem - cur_prem)
                            tp_hit = points_diff >= float(leg_tp_pts)
                        elif leg_tp_pct is not None and float(leg_tp_pct) > 0:
                            cost = ent_prem * qty
                            tp_hit = pnl >= (cost * float(leg_tp_pct) / 100.0)

                    if (sl_hit or tp_hit) and leg.get("exit_reason") is None:
                        exit_fill_price = (
                            cur_prem - self.slippage
                            if is_buy
                            else cur_prem + self.slippage
                        )
                        exit_reason_str = "Leg Stop Loss Hit" if sl_hit else "Leg Take Profit Hit"
                        exit_fill = {
                            "timestamp": int(t.timestamp()),
                            "time": t.strftime("%d %b %Y %H:%M"),
                            "side": "SELL" if is_buy else "BUY",
                            "market_price": round(cur_prem, 2),
                            "market_price_provenance": "ACTUAL_HISTORICAL",
                            "fill_price": round(exit_fill_price, 2),
                            "fill_price_provenance": "CONFIGURED_MODEL",
                        }
                        leg["exit_market_price"] = round(cur_prem, 2)
                        leg["exit_market_price_provenance"] = "ACTUAL_HISTORICAL"
                        leg["exit_fill_price"] = round(exit_fill_price, 2)
                        leg["exit_fill_price_provenance"] = "CONFIGURED_MODEL"
                        leg["exit_fill"] = exit_fill
                        leg["exit_reason"] = exit_reason_str
                        active_position["partial_exits"].append({
                            "reason": exit_reason_str,
                            "leg_id": leg["leg_id"],
                            "pnl": leg["pnl"],
                            "time": t.strftime("%d %b %Y %H:%M"),
                            "exit_fill": exit_fill,
                        })

                active_position["legs"] = active_position["all_legs"]
                active_position["remaining_legs"] = [
                    l for l in active_position["all_legs"] if l.get("exit_reason") is None
                ]
                total_pos_pnl = sum(float(l.get("pnl", 0.0)) for l in active_position["all_legs"])

                exit_now = False
                exit_reason = ""
                case_exit_conds = active_position.get("exit_when", [])
                point_stop = exit_rules.get("stop_loss_points")
                point_target = exit_rules.get("take_profit_points")
                reward_to_risk = exit_rules.get("reward_to_risk")
                if (
                    point_target is None
                    and point_stop is not None
                    and reward_to_risk is not None
                ):
                    point_target = float(point_stop) * float(reward_to_risk)
                point_stop_hit = False
                point_target_hit = False
                if option_point_exits:
                    for leg in active_position["remaining_legs"]:
                        ohlc = option_ohlc_by_key.get(leg["instrument_key"])
                        if ohlc is None:
                            raise ValueError(
                                "Point exits require historical option OHLC data."
                            )
                        direction = (
                            1
                            if str(leg.get("action", "BUY")).upper() == "BUY"
                            else -1
                        )
                        entry_premium = float(leg["entry_premium"])
                        if point_stop is not None:
                            stop_price = entry_premium - direction * float(point_stop)
                            point_stop_hit = point_stop_hit or (
                                float(ohlc["low"]) <= stop_price
                                if direction > 0
                                else float(ohlc["high"]) >= stop_price
                            )
                        if point_target is not None:
                            target_price = (
                                entry_premium + direction * float(point_target)
                            )
                            point_target_hit = point_target_hit or (
                                float(ohlc["high"]) >= target_price
                                if direction > 0
                                else float(ohlc["low"]) <= target_price
                            )
                if point_stop_hit:
                    exit_now = True
                    exit_reason = "Point Stop Loss Hit"
                elif point_target_hit:
                    exit_now = True
                    exit_reason = "Point Take Profit Hit"
                elif len(active_position["remaining_legs"]) == 0:
                    exit_now = True
                    exit_reason = "All Legs Exited"
                elif case_exit_conds and self._condition_matches(
                    case_exit_conds, i, df
                ):
                    exit_now = True
                    exit_reason = "Case Exit Rules Met"
                elif daily_max_loss is not None and daily_max_loss > 0 and (daily_pnl + total_pos_pnl) <= -daily_max_loss:
                    exit_now = True
                    exit_reason = "Max Daily Loss Hit"
                else:
                    is_case_sl = False
                    is_case_tp = False
                    total_pos_qty = max(1, sum(int(l.get("qty", 1)) for l in active_position.get("legs", [])))
                    if active_position.get("sl_type") == "pts" and active_position.get("sl_pts") is not None:
                        if total_pos_pnl <= -(float(active_position["sl_pts"]) * total_pos_qty):
                            is_case_sl = True
                    elif (
                        active_position.get("sl_pct") is not None
                        and total_pos_pnl
                        <= -(
                            active_position["total_cost"]
                            * float(active_position["sl_pct"])
                            / 100.0
                        )
                    ):
                        is_case_sl = True

                    if active_position.get("tp_type") == "pts" and active_position.get("tp_pts") is not None:
                        if total_pos_pnl >= (float(active_position["tp_pts"]) * total_pos_qty):
                            is_case_tp = True
                    elif (
                        active_position.get("tp_pct") is not None
                        and total_pos_pnl
                        >= (
                            active_position["total_cost"]
                            * float(active_position["tp_pct"])
                            / 100.0
                        )
                    ):
                        is_case_tp = True

                    if is_case_sl:
                        exit_now = True
                        exit_reason = f"Transaction Stop Loss Hit ({active_position.get('sl_pts')} pts)" if active_position.get("sl_type") == "pts" else "Transaction Stop Loss Hit"
                    elif is_case_tp:
                        exit_now = True
                        exit_reason = f"Take Profit Target Hit ({active_position.get('tp_pts')} pts)" if active_position.get("tp_type") == "pts" else "Take Profit Target Hit"
                if not exit_now and (
                    exit_rules.get("max_holding_candles") is not None
                    and i - int(active_position.get("entry_index", i))
                    >= int(exit_rules["max_holding_candles"])
                ):
                    exit_now = True
                    exit_reason = "Maximum Holding Candles Reached"
                elif exit_rules.get("square_off_time"):
                    square_hour, square_minute = [
                        int(value)
                        for value in str(exit_rules["square_off_time"]).split(":")
                    ]
                    if tod >= square_hour * 60 + square_minute:
                        exit_now = True
                        exit_reason = f"{exit_rules['square_off_time']} Square-Off"
                elif self.strategy_type == "intraday" and tod >= end_tod:
                    exit_now = True
                    exit_reason = f"{self.trading_window.get('end_time', '15:14')} Intraday Close"

                if exit_now:
                    gross_profit = 0.0
                    slippage_cost = 0.0
                    transaction_costs = 0.0
                    cost_bases = []
                    entry_date = active_position.get("entry_date", cur_d)

                    for leg in active_position["all_legs"]:
                        is_buy = str(leg.get("action", "BUY")).upper() == "BUY"
                        direction = 1 if is_buy else -1
                        quantity = float(leg.get("qty", 0))
                        entry_prem = float(leg.get("entry_premium", 0.0))

                        if leg.get("exit_reason") is None:
                            market_price = float(leg.get("current_premium", entry_prem))
                            fill_price = apply_slippage(
                                "SELL" if is_buy else "BUY",
                                market_price,
                                model=self.slippage_model,
                            )
                            leg["exit_market_price"] = round(market_price, 2)
                            leg["exit_market_price_provenance"] = "ACTUAL_HISTORICAL"
                            leg["exit_fill_price"] = round(fill_price, 2)
                            leg["exit_fill_price_provenance"] = "CONFIGURED_MODEL"
                            leg["exit_reason"] = exit_reason
                            leg["exit_fill"] = {
                                "timestamp": int(t.timestamp()),
                                "time": t.strftime("%d %b %Y %H:%M"),
                                "side": "SELL" if is_buy else "BUY",
                                "market_price": round(market_price, 2),
                                "market_price_provenance": "ACTUAL_HISTORICAL",
                                "fill_price": round(fill_price, 2),
                                "fill_price_provenance": "CONFIGURED_MODEL",
                            }

                        exit_market_price = float(leg.get("exit_market_price", leg.get("current_premium", entry_prem)))
                        entry_market_price = float(
                            leg.get("entry_market_price", entry_prem)
                        )
                        entry_fill_price = float(
                            leg.get("entry_fill_price", entry_prem)
                        )
                        exit_fill_price = float(
                            leg.get("exit_fill_price", exit_market_price)
                        )
                        leg_gross = (
                            exit_market_price - entry_market_price
                        ) * direction * quantity
                        gross_profit += leg_gross

                        leg_slip = calculate_slippage_cost(
                            entry_fill=entry_fill_price,
                            exit_fill=exit_fill_price,
                            market_entry=entry_market_price,
                            market_exit=exit_market_price,
                            quantity=quantity,
                        )
                        slippage_cost += leg_slip

                        entry_value = entry_fill_price * quantity
                        exit_value = exit_fill_price * quantity
                        entry_costs = calculate_published_charges(
                            entry_value,
                            side="BUY" if is_buy else "SELL",
                            trade_date=entry_date,
                            segment="Option",
                            strategy_type=self.strategy_type,
                            exchange="NSE",
                        )
                        exit_costs = calculate_published_charges(
                            exit_value,
                            side="SELL" if is_buy else "BUY",
                            trade_date=cur_d,
                            segment="Option",
                            strategy_type=self.strategy_type,
                            exchange="NSE",
                        )
                        entry_charge = _configured_charge_total(entry_costs)
                        exit_charge = _configured_charge_total(exit_costs)
                        leg_trans_costs = entry_charge + exit_charge
                        cost_bases.extend([
                            str(entry_costs["cost_basis"]),
                            str(exit_costs["cost_basis"]),
                        ])
                        leg["entry_charges"] = round(entry_charge, 2)
                        leg["exit_charges"] = round(exit_charge, 2)

                        transaction_costs += leg_trans_costs
                        leg["transaction_costs"] = round(leg_trans_costs, 2)
                        leg["pnl"] = round(
                            leg_gross - leg_slip - leg_trans_costs, 2
                        )
                        for partial in active_position["partial_exits"]:
                            if str(partial.get("leg_id")) == str(leg.get("leg_id")):
                                partial["pnl"] = leg["pnl"]

                    net_profit = gross_profit - slippage_cost - transaction_costs
                    trade_cost_basis = combine_cost_bases(cost_bases)
                    running_cum_profit += net_profit
                    equity += net_profit
                    daily_pnl += net_profit

                    trades.append({
                        "case_id": active_position["case_id"],
                        "case_name": active_position.get("case_name", f"Case {active_position['case_id']}"),
                        "trade_id": len(trades) + 1,
                        "instrument": self.symbol,
                        "entry_time": active_position["entry_time"],
                        "exit_time": t.strftime("%d %b %Y %H:%M"),
                        "entry_price": active_position.get("entry_spot", cur_spot),
                        "exit_price": cur_spot,
                        "profit": round(net_profit, 2),
                        "gross_profit": round(gross_profit, 2),
                        "transaction_costs": round(transaction_costs, 2),
                        "slippage_cost": round(slippage_cost, 2),
                        "cost_basis": trade_cost_basis,
                        "data_verification": (
                            "UNVERIFIED"
                            if trade_cost_basis in {"UNVERIFIED", "UNCONFIGURED"}
                            else "VERIFIED"
                        ),
                        "cumulative_profit": round(running_cum_profit, 2),
                        "legs": active_position["all_legs"],
                        "remaining_legs": active_position["remaining_legs"],
                        "partial_exits": active_position["partial_exits"],
                        "exit_reason": exit_reason,
                        "day_of_week": active_position["day_of_week"],
                        "year": active_position["year"],
                        "month": active_position["month"],
                        "capital_required": active_position.get("capital_required", 0.0),
                        "margin_requirement": active_position.get("margin_requirement", {}),
                    })
                    equity_curve.append({
                        "date": t.strftime("%Y-%m-%d %H:%M"),
                        "equity": round(equity, 2),
                        "cum_profit": round(running_cum_profit, 2),
                    })
                    active_position = None

            # 2. Check entries if flat
            can_trade_today = (
                (daily_trans_count < max_daily_trans)
                and (daily_pnl < daily_max_profit)
                and (daily_max_loss <= 0 or daily_pnl > -daily_max_loss)
            )
            is_in_window = (start_tod <= tod < end_tod) if self.strategy_type == "intraday" else True
            is_in_window = is_in_window and self._is_weekday_allowed(cur_d.weekday())

            if is_in_window and can_trade_today and active_position is None:
                for c_idx, case in enumerate(self.cases):
                    entry_conds = case.get("entry_when", [])
                    if self._condition_matches(entry_conds, i, df):
                        pos_legs = []
                        total_cost = 0.0
                        turnover = 0.0
                        configured_legs = case.get("legs", [])
                        option_leg_indexes = [
                            index
                            for index, leg_def in enumerate(configured_legs)
                            if str(leg_def.get("segment", "Option")).lower()
                            == "option"
                        ]
                        resolved_options = []
                        if option_leg_indexes and callable(
                            getattr(derivative_data, "resolve_option_contracts", None)
                        ):
                            resolved_options = await derivative_data.resolve_option_contracts(
                                [
                                    configured_legs[index]
                                    for index in option_leg_indexes
                                ],
                                t,
                                cur_spot,
                            )
                            if len(resolved_options) != len(option_leg_indexes):
                                raise ValueError(
                                    "Contract resolution returned a different number "
                                    "of option contracts than requested."
                                )
                        resolved_by_index = dict(
                            zip(option_leg_indexes, resolved_options)
                        )
                        for leg_index, leg_def in enumerate(configured_legs):
                            if leg_index in resolved_by_index:
                                resolved = resolved_by_index[leg_index]
                            elif callable(
                                getattr(derivative_data, "resolve_contract", None)
                            ):
                                resolved = await derivative_data.resolve_contract(
                                    leg_def, t, cur_spot
                                )
                            else:
                                raise ValueError(
                                    "Derivative provider must implement "
                                    "resolve_option_contracts or resolve_contract."
                                )
                            prem = float(resolved.get("entry_price", 0.0))
                            strike = float(resolved.get("strike", cur_spot))
                            lot_size = int(resolved.get("lot_size", self.lot_size))
                            lots = int(leg_def.get("lots", 1))
                            qty = lots * lot_size
                            sl_pct = leg_def.get("stop_loss_pct")
                            tp_pct = leg_def.get("take_profit_pct")
                            opt_type = str(leg_def.get("option_type") or "CE").upper()
                            act = str(leg_def.get("action") or "Buy").capitalize()
                            segment = leg_def.get("segment", "Option")
                            entry_price_provenance = str(
                                resolved.get(
                                    "entry_price_provenance",
                                    resolved.get("price_provenance", "CONFIGURED_MODEL"),
                                )
                            )
                            entry_fill_price = apply_slippage(
                                act.upper(),
                                prem,
                                model=self.slippage_model,
                            )
                            leg_item = {
                                "leg_id": len(pos_legs) + 1,
                                "segment": segment,
                                "action": act,
                                "option_type": opt_type if segment == "Option" else segment,
                                "strike": strike,
                                "strike_selection": leg_def.get("strike_selection", "ATM"),
                                "lots": lots,
                                "lot_size": lot_size,
                                "qty": qty,
                                "entry_premium": prem,
                                "entry_market_price": prem,
                                "entry_market_price_provenance": entry_price_provenance,
                                "entry_fill_price": round(entry_fill_price, 2),
                                "entry_fill_price_provenance": "CONFIGURED_MODEL",
                                "entry_fill": {
                                    "timestamp": int(t.timestamp()),
                                    "time": t.strftime("%d %b %Y %H:%M"),
                                    "side": act.upper(),
                                    "market_price": prem,
                                    "market_price_provenance": entry_price_provenance,
                                    "fill_price": round(entry_fill_price, 2),
                                    "fill_price_provenance": "CONFIGURED_MODEL",
                                },
                                "current_premium": prem,
                                "instrument_key": str(resolved.get("instrument_key") or opt_type),
                                "trading_symbol": str(resolved.get("trading_symbol") or f"TEST-{opt_type}"),
                                "expiry": str(resolved.get("expiry") or "2026-01-08"),
                                "sl_type": str(leg_def.get("sl_type") or "pct").lower(),
                                "sl_pct": sl_pct,
                                "sl_pts": float(leg_def.get("stop_loss_pts") or 0.0) if leg_def.get("stop_loss_pts") is not None else None,
                                "tp_type": str(leg_def.get("tp_type") or "pct").lower(),
                                "tp_pct": tp_pct,
                                "tp_pts": float(leg_def.get("take_profit_pts") or 0.0) if leg_def.get("take_profit_pts") is not None else None,
                                "entry_charges": 0.0,
                                "exit_charges": 0.0,
                                "pnl": 0.0,
                            }
                            pos_legs.append(leg_item)
                            leg_cost = abs(entry_fill_price * qty)
                            total_cost += leg_cost
                            if act.upper() == "BUY":
                                turnover += leg_cost

                        capital_required = total_cost
                        if turnover > 0:
                            pub = calculate_published_charges(
                                turnover,
                                side="BUY",
                                trade_date=cur_d,
                                segment="Option",
                                strategy_type="intraday",
                                exchange="NSE",
                            )
                            charges_total = _configured_charge_total(pub)
                            capital_required = round(turnover + charges_total, 2)

                        if capital_required > equity:
                            entry_rejections.append({
                                "time": t.strftime("%d %b %Y %H:%M"),
                                "case_id": case.get("case_id", c_idx + 1),
                                "reason": f"Insufficient capital: Required {capital_required} exceeds available capital {round(equity, 2)}.",
                            })
                            continue

                        if hasattr(derivative_data, "quote_current_basket_margin"):
                            quote_res = await derivative_data.quote_current_basket_margin(pos_legs, product="I")
                            req_m = float(quote_res.get("required_margin") or 0.0)
                            fin_m = float(quote_res.get("final_margin") or 0.0)
                            margin_req = {
                                "upstox_current_quote": quote_res,
                                "required": req_m if req_m > 0 else capital_required,
                                "final_margin": fin_m if fin_m > 0 else capital_required,
                            }
                        else:
                            margin_req = {"required": capital_required, "final_margin": capital_required}

                        active_position = {
                            "case_id": case.get("case_id", c_idx + 1),
                            "case_name": case.get("name", f"Case {c_idx + 1}"),
                            "entry_time": t.strftime("%d %b %Y %H:%M"),
                            "entry_timestamp": int(t.timestamp()),
                            "entry_date": cur_d,
                            "entry_spot": float(cur_spot),
                            "legs": pos_legs,
                            "all_legs": deepcopy(pos_legs),
                            "remaining_legs": list(pos_legs),
                            "partial_exits": [],
                            "total_cost": max(100.0, total_cost),
                            "capital_required": capital_required,
                            "margin_requirement": margin_req,
                            "sl_type": str(case.get("sl_type") or "pct").lower(),
                            "sl_pct": (
                                float(case.get("stop_loss_pct"))
                                if case.get("stop_loss_pct") is not None
                                else self.risk_mgmt.get("transaction_sl_pct")
                            ),
                            "sl_pts": float(case.get("stop_loss_pts") or 0.0) if case.get("stop_loss_pts") is not None else None,
                            "tp_type": str(case.get("tp_type") or "pct").lower(),
                            "tp_pct": (
                                float(case.get("take_profit_pct"))
                                if case.get("take_profit_pct") is not None
                                else self.risk_mgmt.get("transaction_tp_pct")
                            ),
                            "tp_pts": float(case.get("take_profit_pts") or 0.0) if case.get("take_profit_pts") is not None else None,
                            "exit_when": case.get("exit_when", []),
                            "day_of_week": t.strftime("%A"),
                            "year": str(t.year),
                            "month": t.strftime("%b"),
                        }
                        daily_trans_count += 1
                        entry_signal_count += 1
                        break

        if active_position is not None and not df.empty:
            final_time = df.index[-1]
            final_spot = float(closes[-1])
            gross_profit = 0.0
            slippage_cost = 0.0
            transaction_costs = 0.0
            cost_bases = []
            entry_date = active_position.get("entry_date", final_time.date())

            for leg in active_position["all_legs"]:
                is_buy = str(leg.get("action", "BUY")).upper() == "BUY"
                direction = 1 if is_buy else -1
                quantity = float(leg.get("qty", 0))
                entry_price = float(leg.get("entry_premium", 0.0))

                if leg.get("exit_reason") is None:
                    price = await derivative_data.price_at(
                        leg["instrument_key"], final_time
                    )
                    if price is not None:
                        leg["current_premium"] = float(price)
                    current_price = float(leg["current_premium"])
                    leg["exit_reason"] = "Backtest End"
                    leg["exit_market_price"] = round(current_price, 2)
                    leg["exit_market_price_provenance"] = "ACTUAL_HISTORICAL"
                    leg["exit_fill_price"] = round(
                        apply_slippage(
                            "SELL" if is_buy else "BUY",
                            current_price,
                            model=self.slippage_model,
                        ),
                        2,
                    )
                    leg["exit_fill_price_provenance"] = "CONFIGURED_MODEL"
                    leg["exit_fill"] = {
                        "timestamp": int(final_time.timestamp()),
                        "time": final_time.strftime("%d %b %Y %H:%M"),
                        "side": "SELL" if is_buy else "BUY",
                        "market_price": round(current_price, 2),
                        "market_price_provenance": "ACTUAL_HISTORICAL",
                        "fill_price": leg["exit_fill_price"],
                        "fill_price_provenance": "CONFIGURED_MODEL",
                    }

                exit_market_price = float(leg.get("exit_market_price", leg.get("current_premium", entry_price)))
                entry_market_price = float(
                    leg.get("entry_market_price", entry_price)
                )
                entry_fill_price = float(
                    leg.get("entry_fill_price", entry_price)
                )
                exit_fill_price = float(
                    leg.get("exit_fill_price", exit_market_price)
                )
                leg_gross = (
                    exit_market_price - entry_market_price
                ) * direction * quantity
                gross_profit += leg_gross
                leg_slip = calculate_slippage_cost(
                    entry_fill=entry_fill_price,
                    exit_fill=exit_fill_price,
                    market_entry=entry_market_price,
                    market_exit=exit_market_price,
                    quantity=quantity,
                )
                slippage_cost += leg_slip

                entry_val = entry_fill_price * quantity
                exit_val = exit_fill_price * quantity
                entry_costs = calculate_published_charges(
                    entry_val,
                    side="BUY" if is_buy else "SELL",
                    trade_date=entry_date,
                    segment="Option",
                    strategy_type=self.strategy_type,
                    exchange="NSE",
                )
                exit_costs = calculate_published_charges(
                    exit_val,
                    side="SELL" if is_buy else "BUY",
                    trade_date=final_time.date(),
                    segment="Option",
                    strategy_type=self.strategy_type,
                    exchange="NSE",
                )
                entry_charge = _configured_charge_total(entry_costs)
                exit_charge = _configured_charge_total(exit_costs)
                leg_trans_costs = entry_charge + exit_charge
                cost_bases.extend([
                    str(entry_costs["cost_basis"]),
                    str(exit_costs["cost_basis"]),
                ])
                leg["entry_charges"] = round(entry_charge, 2)
                leg["exit_charges"] = round(exit_charge, 2)

                transaction_costs += leg_trans_costs
                leg["transaction_costs"] = round(leg_trans_costs, 2)
                leg["pnl"] = round(
                    leg_gross - leg_slip - leg_trans_costs, 2
                )
                for partial in active_position["partial_exits"]:
                    if str(partial.get("leg_id")) == str(leg.get("leg_id")):
                        partial["pnl"] = leg["pnl"]
                leg["pnl"] = round(leg_gross - leg_slip - leg_trans_costs, 2)

            net_profit = gross_profit - slippage_cost - transaction_costs
            trade_cost_basis = combine_cost_bases(cost_bases)
            running_cum_profit += net_profit
            equity += net_profit

            active_position["legs"] = active_position["all_legs"]
            active_position["remaining_legs"] = []
            trades.append({
                "case_id": active_position["case_id"],
                "case_name": active_position.get(
                    "case_name", f"Case {active_position['case_id']}"
                ),
                "trade_id": len(trades) + 1,
                "instrument": self.symbol,
                "entry_time": active_position["entry_time"],
                "exit_time": final_time.strftime("%d %b %Y %H:%M"),
                "entry_price": active_position.get("entry_spot", final_spot),
                "exit_price": final_spot,
                "profit": round(net_profit, 2),
                "gross_profit": round(gross_profit, 2),
                "transaction_costs": round(transaction_costs, 2),
                "slippage_cost": round(slippage_cost, 2),
                "cost_basis": trade_cost_basis,
                "data_verification": (
                    "UNVERIFIED"
                    if trade_cost_basis in {"UNVERIFIED", "UNCONFIGURED"}
                    else "VERIFIED"
                ),
                "cumulative_profit": round(running_cum_profit, 2),
                "legs": active_position["all_legs"],
                "remaining_legs": [],
                "partial_exits": active_position["partial_exits"],
                "exit_reason": "Backtest End",
                "day_of_week": active_position["day_of_week"],
                "year": active_position["year"],
                "month": active_position["month"],
                "capital_required": active_position.get("capital_required", 0.0),
                "margin_requirement": active_position.get("margin_requirement", {}),
            })
            equity_curve.append({
                "date": final_time.strftime("%Y-%m-%d %H:%M"),
                "equity": round(equity, 2),
                "cum_profit": round(running_cum_profit, 2),
            })
            active_position = None

        result = self._compile_analytics(trades, equity_curve, equity)
        result["open_position"] = self._format_open_position(active_position)
        result["entry_rejections"] = entry_rejections
        result["entry_signal_count"] = entry_signal_count
        return result

    def _run_backtest(
        self,
        df_input: pd.DataFrame,
        *,
        live_only: bool = False,
        prepared_signals: PreparedSignalReplay | None = None,
        initial_daily_trans_count: int = 0,
        initial_daily_pnl: float = 0.0,
    ) -> Dict[str, Any]:
        df = self._prepare_indicators(df_input)

        # Parse trading window times
        start_h, start_m = [int(x) for x in self.trading_window.get("start_time", "09:15").split(":")]
        end_h, end_m = [int(x) for x in self.trading_window.get("end_time", "15:14").split(":")]
        start_tod = start_h * 60 + start_m
        end_tod = end_h * 60 + end_m

        max_daily_trans = self.risk_mgmt.get("max_transactions_per_day", 2)
        daily_max_profit = float(self.risk_mgmt.get("daily_max_profit", 1e9))
        daily_max_loss = float(self.risk_mgmt.get("daily_max_loss", -1e9))
        max_reentries = max(0, int(self.reentry_policy.get("max_reentries", 0) or 0))
        cooldown_candles = max(
            0,
            int(self.reentry_policy.get("cooldown_candles", 0) or 0),
            int(self.features.get("cooldown_candles", 0) or 0),
            int(self.features.get("breathing_space_candles", 0) or 0),
            int(self.config.get("trading_window", {}).get("cooldown_candles", 0) or 0),
        )
        reentry_enabled = bool(self.reentry_policy.get("enabled", False))
        manual_exit_blocked = bool(
            live_only and self.config.get("_live_manual_exit_blocked")
        )

        # State tracking
        current_date = df.index[-1].date() if live_only and not df.empty else None
        daily_trans_count = initial_daily_trans_count if live_only else 0
        daily_reentry_count = max(0, daily_trans_count - 1) if live_only else 0
        daily_pnl = initial_daily_pnl if live_only else 0.0
        active_position = None
        equity = self.initial_capital
        running_cum_profit = 0.0
        entry_rejections: List[Dict[str, Any]] = []
        entry_signal_count = 0
        transaction_cost_settings = self.config.get("transaction_costs") or {}
        exchange = transaction_cost_settings.get("exchange") or self.config.get("exchange")
        accumulated_transaction_costs = 0.0
        trade_cost_bases: List[str] = []
        trade_price_provenance: List[str] = []

        last_exit_index = None

        trades: List[Dict[str, Any]] = []
        equity_curve: List[Dict[str, Any]] = []

        times = df.index
        closes = df["close"].values
        n = len(df)

        live_entry_after = None
        live_window_active = True
        if live_only:
            live_start = self.config.get("_live_start_time")
            windows = self.config.get("_live_windows") or []
            if windows:
                active_windows = [window for window in windows if window.get("end") is None]
                live_window_active = bool(active_windows)
                if active_windows:
                    live_starts = [
                        value
                        for value in (
                            live_start,
                            *(window.get("start") for window in active_windows),
                        )
                        if value
                    ]
                    live_start = max(live_starts, key=lambda value: pd.Timestamp(value))
            if live_start:
                live_entry_after = pd.Timestamp(live_start)
                index_timezone = getattr(df.index, "tz", None)
                if index_timezone is not None:
                    live_entry_after = (
                        live_entry_after.tz_localize(index_timezone)
                        if live_entry_after.tzinfo is None
                        else live_entry_after.tz_convert(index_timezone)
                    )
                elif live_entry_after.tzinfo is not None:
                    live_entry_after = live_entry_after.tz_localize(None)
            last_exit_time = self.config.get("_live_last_exit_candle_time")
            if last_exit_time and not df.empty:
                exit_timestamp = pd.Timestamp(last_exit_time)
                index_timezone = getattr(df.index, "tz", None)
                if index_timezone is not None:
                    exit_timestamp = (
                        exit_timestamp.tz_localize(index_timezone)
                        if exit_timestamp.tzinfo is None
                        else exit_timestamp.tz_convert(index_timezone)
                    )
                elif exit_timestamp.tzinfo is not None:
                    exit_timestamp = exit_timestamp.tz_localize(None)
                exit_index = df.index.get_indexer([exit_timestamp], method="pad")[0]
                last_exit_index = exit_index if exit_index >= 0 else None

        evaluation_indices = [n - 1] if live_only and n > 1 else range(1, n)
        for i in evaluation_indices:
            t = times[i]
            cur_d = t.date()
            tod = t.hour * 60 + t.minute

            if cur_d != current_date:
                current_date = cur_d
                daily_trans_count = 0
                daily_reentry_count = 0
                daily_pnl = 0.0
                last_exit_index = None

            # DTE Calculation
            days_to_thu = (3 - cur_d.weekday()) % 7
            if days_to_thu == 0 and tod >= end_tod:
                days_to_thu = 7
            dte = max(0.1, days_to_thu + (15.5 * 60 - tod) / (24 * 60))
            t_year = dte / 365.0

            cur_spot = closes[i]

            # 1. Manage Active Position
            if active_position is not None:
                exit_now = False
                exit_reason = ""

                # Mark to market for legs
                total_pos_pnl = 0.0
                for leg in active_position["legs"]:
                    segment = leg.get("segment", "Option")
                    is_buy = leg["action"].upper() == "BUY"

                    if segment == "Option":
                        is_call = leg["option_type"] == "CE"
                        current_prem = bs_option_price(cur_spot, leg["strike"], t_year, is_call=is_call)
                        if is_buy:
                            pnl = (current_prem - leg["entry_premium"] - self.slippage) * leg["qty"]
                        else:
                            pnl = (leg["entry_premium"] - current_prem - self.slippage) * leg["qty"]
                        leg["current_premium"] = current_prem
                    else:
                        # Futures or Equity
                        current_price = cur_spot
                        if is_buy:
                            pnl = (current_price - leg["entry_premium"] - self.slippage) * leg["qty"]
                        else:
                            pnl = (leg["entry_premium"] - current_price - self.slippage) * leg["qty"]
                        leg["current_premium"] = current_price

                    total_pos_pnl += pnl
                    leg["pnl"] = round(pnl, 2)

                pos_cost = active_position.get("total_cost", 1000.0)
                sl_pct = active_position.get("sl_pct")
                tp_pct = active_position.get("tp_pct")

                # Peak profit tracking
                active_position["peak_pnl"] = max(active_position.get("peak_pnl", 0.0), total_pos_pnl)

                # Move to Cost check (configurable threshold)
                move_cost_pct = float(self.features.get("move_to_cost_trigger_pct", 15.0))
                if self.features.get("move_sl_to_cost", False):
                    if total_pos_pnl >= (pos_cost * move_cost_pct / 100.0):
                        active_position["cost_protected"] = True

                # Trailing Stop Loss check (configurable threshold & step)
                trail_active = self.features.get("trailing_stop_loss", False)
                trail_when_pct = float(self.features.get("trail_when_pct", 10.0))
                trail_by_pct = float(self.features.get("trail_by_pct", 5.0))
                
                trail_sl_hit = False
                if trail_active and active_position["peak_pnl"] >= (pos_cost * trail_when_pct / 100.0):
                    dynamic_sl_pnl = active_position["peak_pnl"] - (pos_cost * trail_by_pct / 100.0)
                    if total_pos_pnl <= dynamic_sl_pnl:
                        trail_sl_hit = True

                # Exit checks
                case_exit_conds = active_position.get("exit_when", [])
                priority_exit_reason = self._exit_rule_reason(
                    active_position, df, i, t, float(cur_spot)
                )
                if priority_exit_reason:
                    exit_now = True
                    exit_reason = priority_exit_reason
                elif case_exit_conds and self._condition_matches(
                    case_exit_conds, i, df
                ):
                    exit_now = True
                    exit_reason = "Case Exit Rules Met"
                elif trail_sl_hit:
                    exit_now = True
                    exit_reason = f"Trailing SL Hit (Peak ₹{round(active_position['peak_pnl'], 2)})"
                elif active_position.get("cost_protected", False) and total_pos_pnl < 0:
                    exit_now = True
                    exit_reason = "Move SL to Cost Triggered"
                else:
                    is_case_sl = False
                    is_case_tp = False
                    total_pos_qty = max(1, sum(int(l.get("qty", 1)) for l in active_position.get("legs", [])))
                    if active_position.get("sl_type") == "pts" and active_position.get("sl_pts") is not None:
                        if total_pos_pnl <= -(float(active_position["sl_pts"]) * total_pos_qty):
                            is_case_sl = True
                    elif sl_pct is not None and total_pos_pnl <= -(
                        pos_cost * float(sl_pct) / 100.0
                    ):
                        is_case_sl = True

                    if active_position.get("tp_type") == "pts" and active_position.get("tp_pts") is not None:
                        if total_pos_pnl >= (float(active_position["tp_pts"]) * total_pos_qty):
                            is_case_tp = True
                    elif tp_pct is not None and total_pos_pnl >= (
                        pos_cost * float(tp_pct) / 100.0
                    ):
                        is_case_tp = True

                    if is_case_sl:
                        exit_now = True
                        exit_reason = f"Transaction Stop Loss Hit ({active_position.get('sl_pts')} pts)" if active_position.get("sl_type") == "pts" else "Transaction Stop Loss Hit"
                    elif is_case_tp:
                        exit_now = True
                        exit_reason = f"Take Profit Target Hit ({active_position.get('tp_pts')} pts)" if active_position.get("tp_type") == "pts" else "Take Profit Target Hit"
                if not exit_now and self.strategy_type == "intraday" and tod >= end_tod:
                    exit_now = True
                    exit_reason = f"{self.trading_window.get('end_time', '15:14')} Intraday Close"

                if exit_now:
                    gross_profit = 0.0
                    slippage_cost = 0.0
                    transaction_costs = 0.0
                    cost_bases = []
                    trade_provenance_values = []
                    entry_timestamp = int(active_position["entry_timestamp"])
                    entry_date = datetime.fromtimestamp(
                        entry_timestamp, tz=IST
                    ).date()
                    for leg in active_position["legs"]:
                        segment = str(leg.get("segment", "Option"))
                        action = str(leg.get("action", "BUY")).upper()
                        is_buy = action == "BUY"
                        direction = 1 if is_buy else -1
                        quantity = int(leg.get("qty") or 0)
                        entry_market_price = float(
                            leg.get("entry_market_price", leg["entry_premium"])
                        )
                        exit_market_price = float(leg["current_premium"])
                        entry_fill_price = float(
                            leg.get("entry_fill_price", entry_market_price)
                        )
                        exit_fill_price = apply_slippage(
                            "SELL" if is_buy else "BUY",
                            exit_market_price,
                            model=self.slippage_model,
                        )
                        entry_value = entry_fill_price * quantity
                        exit_value = exit_fill_price * quantity
                        entry_costs = calculate_published_charges(
                            entry_value,
                            side=action,
                            trade_date=entry_date,
                            segment=segment,
                            strategy_type=self.strategy_type,
                            exchange=exchange,
                        )
                        exit_costs = calculate_published_charges(
                            exit_value,
                            side="SELL" if is_buy else "BUY",
                            trade_date=cur_d,
                            segment=segment,
                            strategy_type=self.strategy_type,
                            exchange=exchange,
                        )
                        entry_charge = _configured_charge_total(entry_costs)
                        exit_charge = _configured_charge_total(exit_costs)
                        leg_transaction_costs = entry_charge + exit_charge
                        leg_slippage_cost = calculate_slippage_cost(
                            entry_fill=entry_fill_price,
                            exit_fill=exit_fill_price,
                            market_entry=entry_market_price,
                            market_exit=exit_market_price,
                            quantity=quantity,
                        )
                        slippage_cost += leg_slippage_cost
                        transaction_costs += leg_transaction_costs
                        cost_bases.extend([
                            str(entry_costs["cost_basis"]),
                            str(exit_costs["cost_basis"]),
                        ])
                        leg_gross_profit = (
                            exit_market_price - entry_market_price
                        ) * direction * quantity
                        gross_profit += leg_gross_profit
                        market_price_provenance = str(
                            leg.get(
                                "entry_market_price_provenance",
                                "CONFIGURED_MODEL",
                            )
                        )
                        trade_provenance_values.append(market_price_provenance)
                        trade_price_provenance.append(market_price_provenance)
                        leg["entry_charges"] = round(entry_charge, 2)
                        leg["exit_charges"] = round(exit_charge, 2)
                        leg["transaction_costs"] = round(
                            leg_transaction_costs, 2
                        )
                        leg["exit_market_price"] = round(exit_market_price, 2)
                        leg["exit_market_price_provenance"] = market_price_provenance
                        leg["exit_fill_price"] = round(exit_fill_price, 2)
                        leg["exit_fill_price_provenance"] = "CONFIGURED_MODEL"
                        leg["exit_fill"] = {
                            "timestamp": int(t.timestamp()),
                            "time": t.strftime("%d %b %Y %H:%M"),
                            "side": "SELL" if is_buy else "BUY",
                            "market_price": round(exit_market_price, 2),
                            "market_price_provenance": market_price_provenance,
                            "fill_price": round(exit_fill_price, 2),
                            "fill_price_provenance": "CONFIGURED_MODEL",
                        }
                    net_profit = gross_profit - slippage_cost - transaction_costs
                    trade_cost_basis = combine_cost_bases(cost_bases)
                    trade_price_source = (
                        "ACTUAL_HISTORICAL"
                        if all(
                            provenance == "ACTUAL_HISTORICAL"
                            for provenance in trade_provenance_values
                        )
                        else (
                            "MIXED"
                            if "ACTUAL_HISTORICAL" in trade_provenance_values
                            else "CONFIGURED_MODEL"
                        )
                    )
                    trade_cost_bases.append(trade_cost_basis)
                    accumulated_transaction_costs += transaction_costs
                    running_cum_profit += net_profit
                    equity += net_profit
                    daily_pnl += net_profit

                    trade_record = {
                        "case_id": active_position["case_id"],
                        "case_name": active_position.get("case_name", f"Case {active_position['case_id']}"),
                        "trade_id": len(trades) + 1,
                        "instrument": self.symbol,
                        "entry_time": active_position["entry_time"],
                        "exit_time": t.strftime("%d %b %Y %H:%M"),
                        "entry_price": active_position.get("entry_spot", cur_spot),
                        "exit_price": cur_spot,
                        "profit": round(net_profit, 2),
                        "gross_profit": round(gross_profit, 2),
                        "transaction_costs": round(transaction_costs, 2),
                        "slippage_cost": round(slippage_cost, 2),
                        "capital_required": active_position.get("capital_required", active_position.get("total_cost", 0.0)),
                        "cost_basis": trade_cost_basis,
                        "data_verification": (
                            "UNVERIFIED"
                            if trade_cost_basis in {"UNVERIFIED", "UNCONFIGURED"}
                            else "VERIFIED"
                        ),
                        "price_provenance": trade_price_source,
                        "duration_seconds": int(t.timestamp()) - entry_timestamp,
                        "cumulative_profit": round(running_cum_profit, 2),
                        "legs": active_position["legs"],
                        "exit_reason": exit_reason,
                        "day_of_week": active_position["day_of_week"],
                        "year": active_position["year"],
                        "month": active_position["month"],
                    }
                    trades.append(trade_record)

                    equity_curve.append({
                        "date": t.strftime("%Y-%m-%d %H:%M"),
                        "equity": round(equity, 2),
                        "cum_profit": round(running_cum_profit, 2)
                    })

                    active_position = None
                    last_exit_index = i

            # 2. Check Entries across Cases if flat
            can_trade_today = (daily_trans_count < max_daily_trans) and (daily_pnl < daily_max_profit) and (daily_pnl > daily_max_loss)
            is_in_window = (start_tod <= tod < end_tod) if self.strategy_type == "intraday" else True
            is_in_window = is_in_window and self._is_weekday_allowed(cur_d.weekday())
            if live_only:
                signal_time = pd.Timestamp(
                    candle_close_time(
                        t.to_pydatetime(),
                        str(self.config.get("timeframe") or "5m"),
                    )
                )
                is_in_window = (
                    is_in_window
                    and live_window_active
                    and (
                        live_entry_after is None
                        or signal_time >= live_entry_after
                    )
                )

            if is_in_window:
                for c_idx, case in enumerate(self.cases):
                    entry_conds = case.get("entry_when", [])

                    if self._condition_matches(entry_conds, i, df):
                        if active_position is not None:
                            continue
                        direction = str(
                            (self.config.get("position_sizing") or {}).get(
                                "direction", "BOTH"
                            )
                        ).upper()
                        case_actions = [
                            str(leg.get("action", "Buy")).upper()
                            for leg in case.get("legs", [])
                        ]
                        if (
                            direction == "LONG_ONLY"
                            and any(action != "BUY" for action in case_actions)
                        ) or (
                            direction == "SHORT_ONLY"
                            and any(action != "SELL" for action in case_actions)
                        ):
                            continue

                        rejection_reason = None
                        if manual_exit_blocked:
                            rejection_reason = (
                                "New entries are blocked for today after a manual exit."
                            )
                        elif daily_trans_count > 0 and not reentry_enabled:
                            rejection_reason = (
                                "Re-entry is disabled by the strategy policy."
                            )
                        elif daily_trans_count > 0 and daily_reentry_count >= max_reentries:
                            rejection_reason = (
                                "The strategy re-entry limit has been reached."
                            )
                        elif (
                            last_exit_index is not None
                            and cooldown_candles > 0
                            and i <= last_exit_index + cooldown_candles
                        ):
                            rejection_reason = (
                                f"Trade cooldown active ({cooldown_candles} bars breathing space)."
                            )
                        elif not can_trade_today:
                            rejection_reason = (
                                "The daily transaction or P&L limit has been reached."
                            )
                        if rejection_reason:
                            entry_rejections.append({
                                "time": t.strftime("%d %b %Y %H:%M"),
                                "case_id": case.get("case_id", c_idx + 1),
                                "reason": rejection_reason,
                            })
                            continue

                        entry_signal_count += 1

                        # Trigger this case!
                        pos_legs = []
                        total_cost = 0.0
                        configured_legs = case.get("legs", [])

                        if not configured_legs:
                            configured_legs = [
                                {"action": "Sell", "option_type": "CE", "strike_selection": "ATM", "lots": 1},
                                {"action": "Sell", "option_type": "PE", "strike_selection": "ATM", "lots": 1},
                            ]

                        # Validate Iron Condor expiry if applicable
                        if "iron condor" in str(self.config.get("name", "")).lower() or len(configured_legs) >= 4:
                            self._validate_iron_condor_expiry(case, configured_legs)

                        for leg_def in configured_legs:
                            segment = leg_def.get("segment", "Option")
                            act = leg_def.get("action", "Buy").capitalize()
                            opt_type = str(leg_def.get("option_type") or "CE").upper()
                            sel = leg_def.get("strike_selection", "ATM")
                            lots = int(leg_def.get("lots", 1))
                            qty = lots * (1 if segment == "Equity" else self.lot_size)

                            if segment == "Option":
                                strike = get_strike_from_selection(cur_spot, self.strike_step, sel, option_type=opt_type)
                                prem = bs_option_price(cur_spot, strike, t_year, is_call=(opt_type == "CE"))
                            else:
                                strike = cur_spot
                                prem = cur_spot

                            leg_item = {
                                "leg_id": leg_def.get("leg_id", len(pos_legs) + 1),
                                "segment": segment,
                                "action": act,
                                "option_type": opt_type if segment == "Option" else segment,
                                "strike": strike,
                                "strike_selection": sel if segment == "Option" else "SPOT",
                                "lots": lots,
                                "qty": qty,
                                "entry_premium": round(prem, 2),
                                "current_premium": round(prem, 2),
                                "sl_type": str(leg_def.get("sl_type") or "pct").lower(),
                                "sl_pct": leg_def.get("stop_loss_pct"),
                                "sl_pts": float(leg_def.get("stop_loss_pts") or 0.0) if leg_def.get("stop_loss_pts") is not None else None,
                                "tp_type": str(leg_def.get("tp_type") or "pct").lower(),
                                "tp_pct": leg_def.get("take_profit_pct"),
                                "tp_pts": float(leg_def.get("take_profit_pts") or 0.0) if leg_def.get("take_profit_pts") is not None else None,
                            }
                            if not live_only:
                                market_price_provenance = (
                                    "ACTUAL_HISTORICAL"
                                    if segment == "Equity"
                                    else "CONFIGURED_MODEL"
                                )
                                entry_fill_price = apply_slippage(
                                    act.upper(),
                                    float(prem),
                                    model=self.slippage_model,
                                )
                                leg_item.update({
                                    "entry_market_price": round(prem, 2),
                                    "entry_market_price_provenance": (
                                        market_price_provenance
                                    ),
                                    "entry_fill_price": round(entry_fill_price, 2),
                                    "entry_fill_price_provenance": (
                                        "CONFIGURED_MODEL"
                                    ),
                                    "entry_fill": {
                                        "timestamp": int(t.timestamp()),
                                        "time": t.strftime("%d %b %Y %H:%M"),
                                        "side": act.upper(),
                                        "market_price": round(prem, 2),
                                        "market_price_provenance": (
                                            market_price_provenance
                                        ),
                                        "fill_price": round(entry_fill_price, 2),
                                        "fill_price_provenance": (
                                            "CONFIGURED_MODEL"
                                        ),
                                    },
                                })
                            pos_legs.append(leg_item)
                            total_cost += abs(prem * qty)

                        capital_required = 0.0
                        for leg in pos_legs:
                            p = float(leg.get("entry_premium") or 0.0)
                            q = int(leg.get("qty") or 0)
                            if str(leg.get("action", "BUY")).upper() == "BUY":
                                capital_required += p * q
                            else:
                                capital_required += max(p * q, 0.12 * cur_spot * q)

                        active_position = {
                            "case_id": case.get("case_id", c_idx + 1),
                            "case_name": case.get("name", f"Case {c_idx + 1}"),
                            "entry_time": t.strftime("%d %b %Y %H:%M"),
                            "entry_timestamp": int(t.timestamp()),
                            "entry_index": i,
                            "entry_spot": float(cur_spot),
                            "legs": pos_legs,
                            "all_legs": deepcopy(pos_legs),
                            "total_cost": max(100.0, total_cost),
                            "capital_required": round(capital_required, 2),
                            "sl_type": str(case.get("sl_type") or "pct").lower(),
                            "sl_pct": (
                                float(case.get("stop_loss_pct"))
                                if case.get("stop_loss_pct") is not None
                                else self.risk_mgmt.get("transaction_sl_pct")
                            ),
                            "sl_pts": float(case.get("stop_loss_pts") or 0.0) if case.get("stop_loss_pts") is not None else None,
                            "tp_type": str(case.get("tp_type") or "pct").lower(),
                            "tp_pct": (
                                float(case.get("take_profit_pct"))
                                if case.get("take_profit_pct") is not None
                                else self.risk_mgmt.get("transaction_tp_pct")
                            ),
                            "tp_pts": float(case.get("take_profit_pts") or 0.0) if case.get("take_profit_pts") is not None else None,
                            "exit_when": case.get("exit_when", []),
                            "peak_pnl": 0.0,
                            "partial_exits": [],
                            "realized_partial_pnl": 0.0,
                            "day_of_week": t.strftime("%A"),
                            "year": str(t.year),
                            "month": t.strftime("%b")
                        }
                        if daily_trans_count > 0:
                            daily_reentry_count += 1
                        daily_trans_count += 1
                        active_position["daily_trans_count"] = daily_trans_count
                        break

        # 3. Compile Analytics
        result = self._compile_analytics(trades, equity_curve, equity)
        if trades:
            result["transaction_cost_profile"] = published_charge_profile()
            result["transaction_costs_included"] = accumulated_transaction_costs > 0
            result["transaction_costs_total"] = round(
                accumulated_transaction_costs, 2
            )
            result["cost_basis"] = combine_cost_bases(trade_cost_bases)
            result["data_verification"] = (
                "UNVERIFIED"
                if result["cost_basis"] in {"UNVERIFIED", "UNCONFIGURED"}
                else "VERIFIED"
            )
            result["price_provenance"] = (
                "ACTUAL_HISTORICAL"
                if all(
                    provenance == "ACTUAL_HISTORICAL"
                    for provenance in trade_price_provenance
                )
                else (
                    "MIXED"
                    if "ACTUAL_HISTORICAL" in trade_price_provenance
                    else "CONFIGURED_MODEL"
                )
            )
        result["open_position"] = self._format_open_position(active_position)
        result["entry_rejections"] = entry_rejections
        result["entry_signal_count"] = entry_signal_count

        # Build condition diagnostics
        volume_positive = int((df["volume"] > 0).sum()) if "volume" in df.columns else 0
        indicator_volume_positive = (
            int((df["indicator_volume"] > 0).sum()) if "indicator_volume" in df.columns else 0
        )
        indicator_volume_source = str(df.attrs.get("indicator_volume_source", ""))

        vwap_col = getattr(self, "_indicator_alias_columns", {}).get("vwap", "vwap")
        first_valid_vwap = ""
        if vwap_col in df.columns:
            valid_vwap_indices = df.index[df[vwap_col].notna()]
            if len(valid_vwap_indices) > 0:
                first_valid_vwap = str(valid_vwap_indices[0])

        result["gross_pnl"] = round(
            sum(float(trade.get("gross_profit", trade["profit"])) for trade in trades),
            2,
        )
        result["slippage_cost"] = round(
            sum(float(trade.get("slippage_cost", 0.0)) for trade in trades),
            2,
        )
        result["fill_price_provenance"] = (
            "CONFIGURED_MODEL" if trades else "UNCONFIGURED"
        )
        result["transaction_costs_provenance"] = (
            "UPSTOX_PUBLIC_SCHEDULE"
            if accumulated_transaction_costs > 0
            else "UNCONFIGURED"
        )
        result["slippage_provenance"] = (
            "CONFIGURED_MODEL"
            if trades and self.slippage > 0
            else "NONE"
        )
        result["financial_metrics"] = performance_metrics(
            [float(trade["profit"]) for trade in trades],
            [
                self.initial_capital,
                *[float(point["equity"]) for point in equity_curve],
            ],
            self.initial_capital,
            trade_durations_seconds=[
                float(trade.get("duration_seconds", 0.0))
                for trade in trades
                if trade.get("duration_seconds") is not None
            ],
        )

        case_diagnostics = []
        for c_idx, case in enumerate(self.cases):
            entry_conds = case.get("entry_when", [])
            case_conditions = []
            for cond in entry_conds:
                invalid_reasons = []
                lhs = cond.get("lhs") or cond.get("indicator") or ""
                try:
                    if "TIME" not in str(lhs).upper() and "DAY" not in str(lhs).upper():
                        self._resolve_indicator_val(lhs, 0, df)
                except ValueError:
                    invalid_reasons.append(f"No calculated indicator series is mapped to {lhs}.")
                case_conditions.append({"invalid_reasons": invalid_reasons})

            has_ema = any("EMA" in str(c.get("lhs", "")).upper() or "EMA" in str(c.get("rhs_indicator", "")).upper() for c in entry_conds)
            has_st = any("SUPERTREND" in str(c.get("lhs", "")).upper() or "SUPERTREND" in str(c.get("rhs_indicator", "")).upper() for c in entry_conds)
            has_rsi = any("RSI" in str(c.get("lhs", "")).upper() for c in entry_conds)
            has_vwap = any("VWAP" in str(c.get("lhs", "")).upper() or "VWAP" in str(c.get("rhs_indicator", "")).upper() for c in entry_conds)

            # Standard 4 isolation test stages
            stage_definitions = [
                ("EMA Cross / Trend", has_ema, lambda conds: [c for c in conds if "EMA" in str(c.get("lhs", "")).upper() or "EMA" in str(c.get("rhs_indicator", "")).upper()]),
                ("Supertrend Confirmation", has_st, lambda conds: [c for c in conds if "SUPERTREND" in str(c.get("lhs", "")).upper() or "SUPERTREND" in str(c.get("rhs_indicator", "")).upper()]),
                ("RSI Momentum", has_ema and has_st and has_rsi, lambda conds: [c for c in conds if "RSI" in str(c.get("lhs", "")).upper()]),
                ("VWAP Intraday Bias", has_ema and has_st and has_vwap, lambda conds: [c for c in conds if "VWAP" in str(c.get("lhs", "")).upper() or "VWAP" in str(c.get("rhs_indicator", "")).upper()]),
            ]

            isolation_tests = []
            non_time_conds = [c for c in entry_conds if "TIME" not in str(c.get("lhs", "")).upper()]
            cumulative_conds = []
            for stage_idx, (stage_name, is_app, filter_fn) in enumerate(stage_definitions):
                stage_matched_conds = filter_fn(non_time_conds)
                if stage_matched_conds:
                    cumulative_conds.extend(stage_matched_conds)
                    matches = sum(1 for idx in range(1, len(df)) if self._eval_condition_group(cumulative_conds, idx, df, df.index[idx]))
                elif is_app and stage_idx < len(non_time_conds):
                    cumulative_conds.append(non_time_conds[stage_idx])
                    matches = sum(1 for idx in range(1, len(df)) if self._eval_condition_group(cumulative_conds, idx, df, df.index[idx]))
                else:
                    matches = 0

                isolation_tests.append({
                    "stage": stage_idx,
                    "condition": stage_name,
                    "applicable": bool(is_app),
                    "matches": matches,
                })

            final_matches = sum(1 for idx in range(1, len(df)) if self._eval_condition_group(entry_conds, idx, df, df.index[idx]))

            case_diagnostics.append({
                "case_id": case.get("case_id", c_idx + 1),
                "conditions": case_conditions,
                "isolation_tests": isolation_tests,
                "final_combined_matches": final_matches,
            })

        result["condition_diagnostics"] = {
            "volume": {"positive_candles": volume_positive},
            "indicator_volume": {
                "positive_candles": indicator_volume_positive,
                "source": indicator_volume_source,
            },
            "first_valid_vwap_timestamp": first_valid_vwap,
            "cases": case_diagnostics,
        }
        return result

    def _format_open_position(
        self, active_position: Dict[str, Any] | None
    ) -> Dict[str, Any] | None:
        if active_position is None:
            return None
        engine_state = deepcopy(active_position)
        engine_state["all_legs"] = deepcopy(
            active_position.get("all_legs") or active_position.get("legs", [])
        )
        legs = deepcopy(active_position.get("legs", []))
        premium_quantity = sum(int(leg.get("qty") or 0) for leg in legs)
        signed_entry_value = sum(
            float(
                (leg.get("entry_fill") or {}).get(
                    "fill_price",
                    leg.get(
                        "entry_fill_price",
                        leg.get("entry_market_price", leg.get("entry_premium", 0)),
                    ),
                )
            )
            * int(leg.get("qty") or 0)
            * (1 if str(leg.get("action", "BUY")).upper() == "BUY" else -1)
            for leg in legs
        )
        marked_legs = [
            leg for leg in legs if leg.get("current_premium") is not None
        ]
        signed_current_value = sum(
            float(leg["current_premium"])
            * int(leg.get("qty") or 0)
            * (1 if str(leg.get("action", "BUY")).upper() == "BUY" else -1)
            for leg in marked_legs
        )
        premium_entry_price = (
            round(signed_entry_value / premium_quantity, 4)
            if premium_quantity
            else 0.0
        )
        premium_current_price = (
            round(signed_current_value / premium_quantity, 4)
            if premium_quantity and len(marked_legs) == len(legs)
            else None
        )
        engine_state["premium_quantity"] = premium_quantity
        engine_state["premium_entry_price"] = premium_entry_price
        engine_state["premium_value"] = (
            round(signed_current_value, 2)
            if premium_current_price is not None
            else None
        )
        initial_total_cost = engine_state.get("initial_total_cost")
        if initial_total_cost is None:
            initial_total_cost = sum(
                abs(
                    float(
                        leg.get("entry_market_price")
                        if leg.get("entry_market_price") is not None
                        else leg.get("entry_premium", 0)
                    )
                    * int(leg.get("qty") or 0)
                )
                for leg in engine_state["all_legs"]
            )
        if not initial_total_cost:
            initial_total_cost = active_position.get("total_cost") or sum(
                abs(
                    float(
                        leg.get("entry_market_price")
                        if leg.get("entry_market_price") is not None
                        else leg.get("entry_premium", 0)
                    )
                    * int(leg.get("qty") or 0)
                )
                for leg in legs
            )
        engine_state["initial_total_cost"] = float(initial_total_cost)
        engine_state["total_cost"] = float(initial_total_cost)
        return {
            "case_id": active_position.get("case_id"),
            "case_name": active_position.get("case_name"),
            "entry_time": active_position.get("entry_time"),
            "entry_timestamp": active_position.get("entry_timestamp"),
            "entry_price": active_position.get("entry_spot"),
            "side": "LONG",
            "legs": legs,
            "premium_quantity": premium_quantity,
            "premium_entry_price": premium_entry_price,
            "premium_current_price": premium_current_price,
            "premium_value": (
                round(signed_current_value, 2)
                if premium_current_price is not None
                else None
            ),
            "partial_exits": deepcopy(active_position.get("partial_exits", [])),
            "engine_state": engine_state,
        }

    def _run_live_position(
        self,
        df_input: pd.DataFrame,
        live_position_state: Dict[str, Any],
        live_option_quotes: Dict[str, Dict[str, Any]],
        live_evaluation_time: datetime | pd.Timestamp | None,
        initial_daily_pnl: float | None,
    ) -> Dict[str, Any]:
        df = self._prepare_indicators(df_input)
        if len(df) < 2:
            raise ValueError("At least two completed candles are required for live evaluation.")

        state = deepcopy(live_position_state)
        legs = state.get("legs")
        if not isinstance(legs, list) or not legs:
            raise ValueError("Live position state has no open legs.")

        evaluation_time = pd.Timestamp(live_evaluation_time or df.index[-1])
        if evaluation_time.tzinfo is None:
            evaluation_time = evaluation_time.tz_localize(IST)
        else:
            evaluation_time = evaluation_time.tz_convert(IST)

        marked_legs = []
        market_prices: Dict[str, float] = {}
        quote_times: Dict[str, str] = {}
        for leg in legs:
            if str(leg.get("segment", "Option")).lower() != "option":
                market_prices[str(leg.get("leg_id", len(marked_legs) + 1))] = float(
                    df["close"].iloc[-1]
                )
                marked_legs.append(deepcopy(leg))
                continue

            instrument_key = str(leg.get("instrument_key") or "")
            quote = live_option_quotes.get(instrument_key)
            if (
                leg.get("entry_market_price_provenance") != "ACTUAL_UPSTOX_QUOTE"
                or not instrument_key
                or not isinstance(quote, dict)
            ):
                raise ValueError(
                    "Live option exit requires an actual entry and fresh quote for every leg."
                )
            try:
                market_price = float(quote["ltp"])
                quote_time = pd.Timestamp(quote["received_at"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(
                    "Live option exit requires an actual entry and fresh quote for every leg."
                ) from exc
            if quote_time.tzinfo is None:
                quote_time = quote_time.tz_localize("UTC")
            age_seconds = (
                evaluation_time.tz_convert("UTC") - quote_time.tz_convert("UTC")
            ).total_seconds()
            if (
                not math.isfinite(market_price)
                or market_price <= 0
                or age_seconds < -5
                or age_seconds > 30
            ):
                raise ValueError(
                    "Live option exit requires an actual entry and fresh quote for every leg."
                )

            leg_copy = deepcopy(leg)
            leg_copy["current_premium"] = market_price
            leg_copy["current_premium_provenance"] = "ACTUAL_UPSTOX_QUOTE"
            leg_copy["current_quote_timestamp"] = quote_time.isoformat()
            marked_legs.append(leg_copy)
            leg_key = str(leg.get("leg_id", len(marked_legs)))
            market_prices[leg_key] = market_price
            quote_times[leg_key] = quote_time.isoformat()

        timestamp = evaluation_time
        bar_index = len(df) - 1
        daily_pnl = float(
            state.get("daily_pnl", 0.0)
            if initial_daily_pnl is None
            else initial_daily_pnl
        )
        if not math.isfinite(daily_pnl):
            raise ValueError("Initial daily P&L must be a finite number.")
        active_case = next(
            (
                case
                for index, case in enumerate(self.cases)
                if str(case.get("case_id", index + 1))
                == str(state.get("case_id"))
            ),
            None,
        )
        exit_conditions = (
            active_case.get("exit_when", state.get("exit_when", []))
            if active_case is not None
            else state.get("exit_when", [])
        )

        total_marked_pnl = 0.0
        total_pos_qty = 0
        total_pos_cost = 0.0
        for leg in marked_legs:
            leg_key = str(leg.get("leg_id", ""))
            market_price = market_prices.get(leg_key, float(df["close"].iloc[-1]))
            entry_fill = leg.get("entry_fill") or {}
            entry_price = float(
                entry_fill.get(
                    "fill_price",
                    leg.get("entry_fill_price", leg.get("entry_market_price", leg.get("entry_premium", 0))),
                )
            )
            quantity = int(leg.get("qty") or 0)
            if entry_price <= 0 or quantity <= 0:
                raise ValueError("Live position leg has invalid entry price or quantity.")
            direction = 1 if str(leg.get("action", "BUY")).upper() == "BUY" else -1
            leg_pnl = (market_price - entry_price) * direction * quantity
            leg["pnl"] = round(leg_pnl, 2)
            total_marked_pnl += leg_pnl
            total_pos_qty += quantity
            total_pos_cost += entry_price * quantity

        realized_partial_pnl = state.get("realized_partial_pnl")
        if realized_partial_pnl is None:
            realized_partial_pnl = sum(
                float(item.get("pnl") or 0)
                for item in state.get("partial_exits", [])
                if isinstance(item, dict)
            )
        realized_partial_pnl = float(realized_partial_pnl)
        if not math.isfinite(realized_partial_pnl):
            raise ValueError("Realized partial position P&L must be finite.")
        basket_pnl = total_marked_pnl + realized_partial_pnl

        initial_total_cost = state.get("initial_total_cost")
        if initial_total_cost is None:
            initial_legs = state.get("all_legs")
            if not isinstance(initial_legs, list) or not initial_legs:
                initial_legs = legs
            initial_total_cost = sum(
                abs(
                    float(
                        leg.get("entry_market_price")
                        if leg.get("entry_market_price") is not None
                        else leg.get("entry_premium", 0)
                    )
                    * int(leg.get("qty") or 0)
                )
                for leg in initial_legs
            )
        pos_cost = float(initial_total_cost or state.get("total_cost") or total_pos_cost or 100.0)
        if pos_cost <= 0:
            pos_cost = total_pos_cost or 100.0
        state["initial_total_cost"] = pos_cost
        state["total_cost"] = pos_cost
        peak_pnl = max(float(state.get("peak_pnl") or 0.0), basket_pnl)
        state["peak_pnl"] = peak_pnl

        # Move SL to Cost (trade-level override or strategy feature)
        move_cost_enabled = bool(
            state.get("move_sl_to_cost")
            if state.get("move_sl_to_cost") is not None
            else self.features.get("move_sl_to_cost", False)
        )
        move_cost_pct = float(
            state.get("move_to_cost_trigger_pct")
            if state.get("move_to_cost_trigger_pct") is not None
            else self.features.get("move_to_cost_trigger_pct", 15.0)
        )
        cost_protected = bool(state.get("cost_protected", False))
        if move_cost_enabled and basket_pnl >= (pos_cost * move_cost_pct / 100.0):
            cost_protected = True
        state["cost_protected"] = cost_protected

        # Trailing Stop Loss (trade-level override or strategy feature)
        tsl_override = state.get("trailing_sl") if isinstance(state.get("trailing_sl"), dict) else {}
        trail_active = bool(
            tsl_override.get("enabled")
            if "enabled" in tsl_override
            else self.features.get("trailing_stop_loss", False)
        )
        trail_when_pct = float(
            tsl_override.get("trail_when_pct")
            if tsl_override.get("trail_when_pct") is not None
            else self.features.get("trail_when_pct", 10.0)
        )
        trail_by_pct = float(
            tsl_override.get("trail_by_pct")
            if tsl_override.get("trail_by_pct") is not None
            else self.features.get("trail_by_pct", 5.0)
        )
        trail_activated = bool(
            trail_active and peak_pnl >= (pos_cost * trail_when_pct / 100.0)
        )
        dynamic_sl_pnl = (
            round(peak_pnl - (pos_cost * trail_by_pct / 100.0), 2)
            if trail_activated
            else None
        )
        trail_sl_hit = bool(
            trail_activated and dynamic_sl_pnl is not None and basket_pnl <= dynamic_sl_pnl
        )
        state["trailing_sl"] = {
            "enabled": trail_active,
            "trail_when_pct": trail_when_pct,
            "trail_by_pct": trail_by_pct,
        }
        state["trailing_sl_active"] = trail_activated
        state["trailing_sl_pnl"] = dynamic_sl_pnl

        manual_controls = state.get("manual_controls") or {}
        manual_exit_controls = {
            str(leg.get("leg_id", index + 1)): leg.get("manual_control")
            for index, leg in enumerate(marked_legs)
            if isinstance(leg.get("manual_control"), dict)
            and leg["manual_control"].get("exit_quantity") is not None
        }
        leg_protection_triggers = {}
        for index, leg in enumerate(marked_legs):
            leg_key = str(leg.get("leg_id", index + 1))
            control = leg.get("manual_control")
            if (
                not isinstance(control, dict)
                or control.get("exit_quantity") is not None
                or (
                    control.get("target_price") is None
                    and control.get("stop_loss_price") is None
                )
            ):
                continue
            try:
                target_price = (
                    float(control["target_price"])
                    if control.get("target_price") is not None
                    else None
                )
                stop_loss_price = (
                    float(control["stop_loss_price"])
                    if control.get("stop_loss_price") is not None
                    else None
                )
            except (TypeError, ValueError) as exc:
                raise ValueError("Manual leg protection prices must be numeric.") from exc
            if any(
                not math.isfinite(value) or value <= 0
                for value in (target_price, stop_loss_price)
                if value is not None
            ):
                raise ValueError("Manual leg protection prices must be positive and finite.")
            action = str(leg.get("action", "BUY")).upper()
            market_price = market_prices.get(leg_key, float(df["close"].iloc[-1]))
            if stop_loss_price is not None and (
                market_price <= stop_loss_price
                if action == "BUY"
                else market_price >= stop_loss_price
            ):
                trigger_reason = "Manual Stop Loss"
            elif target_price is not None and (
                market_price >= target_price
                if action == "BUY"
                else market_price <= target_price
            ):
                trigger_reason = "Manual Target Exit"
            else:
                continue
            try:
                protected_quantity = int(control.get("quantity") or leg.get("qty") or 0)
            except (TypeError, ValueError) as exc:
                raise ValueError("Manual protection quantity must be an integer.") from exc
            if protected_quantity <= 0 or protected_quantity > int(leg.get("qty") or 0):
                raise ValueError(
                    "Manual protection quantity must be positive and no greater than the open leg quantity."
                )
            leg_protection_triggers[leg_key] = {
                "quantity": protected_quantity,
                "reason": trigger_reason,
                "action_id": control.get("action_id"),
            }

        position_protection_reason = ""
        stop_loss_pnl = manual_controls.get("stop_loss_pnl")
        target_pnl = manual_controls.get("target_pnl")
        try:
            stop_loss_pnl = float(stop_loss_pnl) if stop_loss_pnl is not None else None
            target_pnl = float(target_pnl) if target_pnl is not None else None
        except (TypeError, ValueError) as exc:
            raise ValueError("Manual position P&L thresholds must be numeric.") from exc
        if any(
            not math.isfinite(value) or value <= 0
            for value in (stop_loss_pnl, target_pnl)
            if value is not None
        ):
            raise ValueError("Manual position P&L thresholds must be positive and finite.")
        if stop_loss_pnl is not None and basket_pnl <= -abs(stop_loss_pnl):
            position_protection_reason = "Manual Stop Loss"
        elif target_pnl is not None and basket_pnl >= abs(target_pnl):
            position_protection_reason = "Manual Target Exit"

        underlying_price = float(df["close"].iloc[-1])
        position_side = str(state.get("side", "LONG")).upper()
        underlying_stop = manual_controls.get("underlying_stop_loss_price")
        underlying_target = manual_controls.get("underlying_target_price")
        try:
            underlying_stop = float(underlying_stop) if underlying_stop is not None else None
            underlying_target = float(underlying_target) if underlying_target is not None else None
        except (TypeError, ValueError) as exc:
            raise ValueError("Manual underlying protection prices must be numeric.") from exc
        if any(
            not math.isfinite(value) or value <= 0
            for value in (underlying_stop, underlying_target)
            if value is not None
        ):
            raise ValueError("Manual underlying protection prices must be positive and finite.")
        if not position_protection_reason and underlying_stop is not None and (
            underlying_price <= underlying_stop
            if position_side == "LONG"
            else underlying_price >= underlying_stop
        ):
            position_protection_reason = "Manual Stop Loss"
        elif not position_protection_reason and underlying_target is not None and (
            underlying_price >= underlying_target
            if position_side == "LONG"
            else underlying_price <= underlying_target
        ):
            position_protection_reason = "Manual Target Exit"

        # Per-leg SL/TP check (when not already triggered by manual price protection)
        for index, leg in enumerate(marked_legs):
            leg_key = str(leg.get("leg_id", index + 1))
            if leg_key in leg_protection_triggers or leg_key in manual_exit_controls:
                continue
            quantity = int(leg.get("qty") or 0)
            if quantity <= 0:
                continue
            entry_fill = leg.get("entry_fill") or {}
            entry_price = float(
                entry_fill.get(
                    "fill_price",
                    leg.get("entry_fill_price", leg.get("entry_market_price", leg.get("entry_premium", 0))),
                )
            )
            market_price = market_prices.get(leg_key, float(df["close"].iloc[-1]))
            direction = 1 if str(leg.get("action", "BUY")).upper() == "BUY" else -1
            points_diff = (market_price - entry_price) * direction
            leg_pnl = (market_price - entry_price) * direction * quantity
            leg_cost = entry_price * quantity

            leg_sl_type = str(leg.get("sl_type") or "pct").lower()
            leg_sl_pts = leg.get("sl_pts")
            leg_sl_pct = leg.get("sl_pct")
            leg_tp_type = str(leg.get("tp_type") or "pct").lower()
            leg_tp_pts = leg.get("tp_pts")
            leg_tp_pct = leg.get("tp_pct")

            leg_sl_hit = False
            if leg_sl_type == "pts" and leg_sl_pts is not None and float(leg_sl_pts) > 0:
                leg_sl_hit = points_diff <= -float(leg_sl_pts)
            elif leg_sl_pct is not None and float(leg_sl_pct) > 0:
                leg_sl_hit = leg_pnl <= -(leg_cost * float(leg_sl_pct) / 100.0)

            leg_tp_hit = False
            if leg_tp_type == "pts" and leg_tp_pts is not None and float(leg_tp_pts) > 0:
                leg_tp_hit = points_diff >= float(leg_tp_pts)
            elif leg_tp_pct is not None and float(leg_tp_pct) > 0:
                leg_tp_hit = leg_pnl >= (leg_cost * float(leg_tp_pct) / 100.0)

            if leg_sl_hit:
                leg_protection_triggers[leg_key] = {
                    "quantity": quantity,
                    "reason": (
                        f"Leg Stop Loss Hit ({leg_sl_pts} pts)"
                        if leg_sl_type == "pts" and leg_sl_pts is not None
                        else "Leg Stop Loss Hit"
                    ),
                    "action_id": None,
                }
            elif leg_tp_hit:
                leg_protection_triggers[leg_key] = {
                    "quantity": quantity,
                    "reason": (
                        f"Leg Target Hit ({leg_tp_pts} pts)"
                        if leg_tp_type == "pts" and leg_tp_pts is not None
                        else "Leg Target Hit"
                    ),
                    "action_id": None,
                }

        exit_reason = ""
        if manual_controls.get("exit_all"):
            exit_reason = "Manual Exit"
        elif manual_exit_controls:
            exit_reason = ""
        elif position_protection_reason:
            exit_reason = position_protection_reason
        elif leg_protection_triggers:
            exit_reason = ""
        elif exit_conditions and self._eval_condition_group(
            exit_conditions, bar_index, df, timestamp
        ):
            exit_reason = "Case Exit Rules Met"
        elif trail_sl_hit:
            exit_reason = f"Trailing SL Hit (Peak ₹{round(peak_pnl, 2)})"
        elif cost_protected and basket_pnl < 0:
            exit_reason = "Move SL to Cost Triggered"
        else:
            case_sl_hit = False
            case_tp_hit = False
            if str(state.get("sl_type") or "pct").lower() == "pts" and state.get("sl_pts") is not None:
                if basket_pnl <= -(float(state["sl_pts"]) * max(1, total_pos_qty)):
                    case_sl_hit = True
            elif (
                state.get("sl_pct") is not None
                and float(state["sl_pct"]) > 0
                and basket_pnl
                <= -(pos_cost * float(state["sl_pct"]) / 100.0)
            ):
                case_sl_hit = True

            if str(state.get("tp_type") or "pct").lower() == "pts" and state.get("tp_pts") is not None:
                if basket_pnl >= (float(state["tp_pts"]) * max(1, total_pos_qty)):
                    case_tp_hit = True
            elif (
                state.get("tp_pct") is not None
                and float(state["tp_pct"]) > 0
                and basket_pnl
                >= (pos_cost * float(state["tp_pct"]) / 100.0)
            ):
                case_tp_hit = True

            if case_sl_hit:
                exit_reason = (
                    f"Transaction Stop Loss Hit ({state.get('sl_pts')} pts)"
                    if str(state.get("sl_type") or "").lower() == "pts"
                    else "Transaction Stop Loss Hit"
                )
            elif case_tp_hit:
                exit_reason = (
                    f"Take Profit Target Hit ({state.get('tp_pts')} pts)"
                    if str(state.get("tp_type") or "").lower() == "pts"
                    else "Take Profit Target Hit"
                )
            else:
                end_hour, end_minute = [
                    int(value)
                    for value in self.trading_window.get("end_time", "15:14").split(":")
                ]
                if (
                    self.strategy_type == "intraday"
                    and timestamp.hour * 60 + timestamp.minute >= end_hour * 60 + end_minute
                ):
                    exit_reason = f"{self.trading_window.get('end_time', '15:14')} Intraday Close"

        realized_legs = []
        remaining_legs = []
        partial_exits = []
        manual_full_leg_exit = False
        manual_leg_exit_reason = ""
        manual_action_id = manual_controls.get("action_id")
        total_profit = 0.0
        exited_quantity = 0
        for index, leg in enumerate(marked_legs):
            leg_key = str(leg.get("leg_id", index + 1))
            full_quantity = int(leg.get("qty") or 0)
            control = manual_exit_controls.get(leg_key)
            protection_trigger = leg_protection_triggers.get(leg_key)
            quantity_to_exit = full_quantity if exit_reason else 0
            is_manual_partial = False
            leg_exit_reason = exit_reason
            if not exit_reason and control is not None:
                try:
                    quantity_to_exit = int(control["exit_quantity"])
                except (TypeError, ValueError) as exc:
                    raise ValueError("Manual leg exit quantity must be an integer.") from exc
                if quantity_to_exit <= 0 or quantity_to_exit > full_quantity:
                    raise ValueError(
                        "Manual exit quantity must be positive and no greater than the open leg quantity."
                    )
                is_manual_partial = quantity_to_exit < full_quantity
                if not manual_action_id:
                    manual_action_id = control.get("action_id")
                if not is_manual_partial:
                    manual_full_leg_exit = True
                leg_exit_reason = (
                    "Manual Partial Exit" if is_manual_partial else "Manual Exit"
                )
                manual_leg_exit_reason = manual_leg_exit_reason or leg_exit_reason
            elif not exit_reason and protection_trigger is not None:
                quantity_to_exit = protection_trigger["quantity"]
                is_manual_partial = quantity_to_exit < full_quantity
                if not manual_action_id:
                    manual_action_id = protection_trigger.get("action_id")
                if not is_manual_partial:
                    manual_full_leg_exit = True
                leg_exit_reason = protection_trigger["reason"]
                manual_leg_exit_reason = manual_leg_exit_reason or leg_exit_reason

            if quantity_to_exit == 0:
                remaining_legs.append(leg)
                continue

            market_price = market_prices.get(leg_key, float(df["close"].iloc[-1]))
            direction = 1 if str(leg.get("action", "BUY")).upper() == "BUY" else -1
            entry_fill = leg.get("entry_fill") or {}
            entry_price = float(
                entry_fill.get(
                    "fill_price",
                    leg.get("entry_fill_price", leg.get("entry_market_price", leg.get("entry_premium", 0))),
                )
            )
            slippage_rate = self.slippage / 100.0
            fill_price = market_price * (
                1.0 - slippage_rate if direction == 1 else 1.0 + slippage_rate
            )
            leg_pnl = (fill_price - entry_price) * direction * quantity_to_exit
            fill = {
                "timestamp": int(timestamp.timestamp()),
                "time": timestamp.strftime("%d %b %Y %H:%M"),
                "side": "SELL" if direction == 1 else "BUY",
                "market_price": round(market_price, 2),
                "market_price_provenance": (
                    "ACTUAL_UPSTOX_QUOTE"
                    if str(leg.get("segment", "Option")).lower() == "option"
                    else "UNDERLYING_CANDLE"
                ),
                "market_quote_timestamp": quote_times.get(leg_key),
                "fill_price": round(fill_price, 2),
                "fill_price_provenance": (
                    "ACTUAL_UPSTOX_QUOTE" if self.slippage == 0 else "CONFIGURED_MODEL"
                ),
            }
            closed_leg = {
                **deepcopy(leg),
                "qty": quantity_to_exit,
                "pnl": round(leg_pnl, 2),
                "exit_market_price": round(market_price, 2),
                "exit_market_price_provenance": fill["market_price_provenance"],
                "exit_market_quote_timestamp": fill["market_quote_timestamp"],
                "exit_fill_price": fill["fill_price"],
                "exit_fill_price_provenance": fill["fill_price_provenance"],
                "exit_fill": fill,
                "exit_reason": leg_exit_reason,
            }
            realized_legs.append(closed_leg)
            total_profit += leg_pnl
            exited_quantity += quantity_to_exit
            if is_manual_partial:
                partial = {
                    "leg_id": leg.get("leg_id"),
                    "quantity": quantity_to_exit,
                    "reason": leg_exit_reason,
                    "pnl": round(leg_pnl, 2),
                    "manual": True,
                    "manual_action_id": (
                        (control or protection_trigger or {}).get("action_id")
                    ),
                    "exit_fill": fill,
                }
                partial_exits.append(partial)
                remaining_leg = deepcopy(leg)
                remaining_leg["qty"] = full_quantity - quantity_to_exit
                remaining_leg["lots"] = max(
                    1,
                    int(remaining_leg["qty"] / int(leg.get("lot_size") or 1)),
                )
                remaining_leg.pop("manual_control", None)
                remaining_legs.append(remaining_leg)

        if not realized_legs:
            updated_state = deepcopy(state)
            updated_state["legs"] = marked_legs
            open_position = self._format_open_position(updated_state)
            result = self._compile_analytics([], [], self.initial_capital)
            result["open_position"] = open_position
            return result

        trade_exit_reason = (
            exit_reason
            or manual_leg_exit_reason
            or ("Manual Exit" if manual_full_leg_exit else "Manual Partial Exit")
        )
        trade_legs = realized_legs
        total_closed_quantity = max(1, exited_quantity)
        premium_exit_price = sum(
            market_prices.get(
                str(leg.get("leg_id", index + 1)),
                float(df["close"].iloc[-1]),
            )
            * int(leg.get("qty") or 0)
            * (1 if str(leg.get("action", "BUY")).upper() == "BUY" else -1)
            for index, leg in enumerate(realized_legs)
        ) / total_closed_quantity
        profit = round(total_profit, 2)
        option_exit_legs = [
            leg
            for leg in realized_legs
            if str(leg.get("segment", "Option")).lower() == "option"
        ]
        entry_fill_value = sum(
            float(
                (leg.get("entry_fill") or {}).get(
                    "fill_price",
                    leg.get(
                        "entry_fill_price",
                        leg.get("entry_market_price", leg.get("entry_premium", 0)),
                    ),
                )
            )
            * int(leg.get("qty") or 0)
            for leg in realized_legs
        )
        exit_fill_value = sum(
            float((leg.get("exit_fill") or {}).get("fill_price") or 0)
            * int(leg.get("qty") or 0)
            for leg in realized_legs
        )
        market_exit_value = sum(
            float((leg.get("exit_fill") or {}).get("market_price") or 0)
            * int(leg.get("qty") or 0)
            for leg in realized_legs
        )
        gross_profit = 0.0
        slippage_cost = 0.0
        for leg in realized_legs:
            entry_fill = leg.get("entry_fill") or {}
            entry_market_price = float(
                leg.get(
                    "entry_market_price",
                    entry_fill.get(
                        "market_price",
                        leg.get("entry_premium", 0),
                    ),
                )
            )
            entry_fill_price = float(
                entry_fill.get(
                    "fill_price",
                    leg.get(
                        "entry_fill_price",
                        leg.get("entry_premium", 0),
                    ),
                )
            )
            exit_fill = leg.get("exit_fill") or {}
            exit_market_price = float(exit_fill.get("market_price") or 0)
            exit_fill_price = float(exit_fill.get("fill_price") or 0)
            quantity = int(leg.get("qty") or 0)
            direction = 1 if str(leg.get("action", "BUY")).upper() == "BUY" else -1
            gross_profit += (
                (exit_market_price - entry_market_price) * direction * quantity
            )
            slippage_cost += (
                abs(entry_fill_price - entry_market_price) * quantity
                + abs(exit_fill_price - exit_market_price) * quantity
            )
        manual_exit = bool(
            manual_controls.get("exit_all")
            or manual_exit_controls
            or leg_protection_triggers
            or position_protection_reason
        )
        if not manual_action_id:
            manual_action_id = next(
                (
                    control.get("action_id")
                    for control in (
                        *manual_exit_controls.values(),
                        *leg_protection_triggers.values(),
                    )
                    if control.get("action_id")
                ),
                None,
            )
        trade_type = (
            "Short"
            if all(str(leg.get("action", "BUY")).upper() == "SELL" for leg in realized_legs)
            else "Long"
        )
        if not option_exit_legs:
            price_provenance = "UNDERLYING_CANDLE"
        elif len(option_exit_legs) == len(realized_legs):
            price_provenance = "ACTUAL_UPSTOX_QUOTE"
        else:
            price_provenance = "MIXED"
        trade = {
            "case_id": state.get("case_id"),
            "case_name": state.get("case_name", f"Case {state.get('case_id', 1)}"),
            "trade_id": 1,
            "instrument": self.symbol,
            "type": trade_type,
            "entry_time": state.get("entry_time"),
            "exit_time": timestamp.strftime("%d %b %Y %H:%M"),
            "entry_price": entry_fill_value / total_closed_quantity,
            "exit_price": exit_fill_value / total_closed_quantity,
            "market_exit_price": market_exit_value / total_closed_quantity,
            "quantity": exited_quantity,
            "profit": profit,
            "gross_profit": round(gross_profit, 2),
            "transaction_costs": 0.0,
            "slippage_cost": round(slippage_cost, 2),
            "legs": trade_legs,
            "partial_exits": partial_exits,
            "remaining_legs": remaining_legs,
            "exit_reason": trade_exit_reason,
            "reason": trade_exit_reason,
            "day_of_week": state.get("day_of_week", timestamp.strftime("%A")),
            "year": state.get("year", str(timestamp.year)),
            "month": state.get("month", timestamp.strftime("%b")),
            "premium_exit_price": round(premium_exit_price, 4),
            "price_provenance": price_provenance,
            "manual_exit": manual_exit,
            "manual_action_id": manual_action_id,
        }
        updated_state = deepcopy(state)
        updated_state["legs"] = remaining_legs
        updated_state["realized_partial_pnl"] = realized_partial_pnl + total_profit
        updated_state["daily_pnl"] = daily_pnl + profit
        updated_state["partial_exits"] = [
            *updated_state.get("partial_exits", []),
            *partial_exits,
        ]
        result = self._compile_analytics(
            [trade],
            [],
            self.initial_capital + profit,
        )
        result["open_position"] = (
            self._format_open_position(updated_state) if remaining_legs else None
        )
        return result

    def _compile_analytics(self, trades: List[Dict[str, Any]], equity_curve: List[Dict[str, Any]], final_equity: float) -> Dict[str, Any]:
        total_trades = len(trades)
        wins = [t for t in trades if float(t.get("profit", 0.0)) > 0]
        losses = [t for t in trades if float(t.get("profit", 0.0)) < 0]

        win_count = len(wins)
        loss_count = len(losses)
        net_profit = sum(float(t.get("profit", 0.0)) for t in trades)
        gross_win_sum = sum(float(t.get("profit", 0.0)) for t in wins)
        gross_loss_sum = abs(sum(float(t.get("profit", 0.0)) for t in losses))

        winning_prob = (win_count / total_trades * 100.0) if total_trades > 0 else 0.0
        avg_profit = (gross_win_sum / win_count) if win_count > 0 else 0.0
        avg_loss = (gross_loss_sum / loss_count) if loss_count > 0 else 0.0
        win_loss_ratio = round(avg_profit / max(0.01, avg_loss), 2) if avg_loss > 0 else (round(avg_profit, 2) if avg_profit > 0 else 1.0)
        profit_factor = round(gross_win_sum / max(0.01, gross_loss_sum), 2) if gross_loss_sum > 0 else (round(gross_win_sum, 2) if gross_win_sum > 0 else 1.0)

        trade_capitals = [float(t.get("capital_required", 0.0)) for t in trades if float(t.get("capital_required", 0.0)) > 0]
        max_capital_used = round(max(trade_capitals), 2) if trade_capitals else 0.0
        min_capital_used = round(min(trade_capitals), 2) if trade_capitals else 0.0
        avg_capital_used = round(sum(trade_capitals) / len(trade_capitals), 2) if trade_capitals else 0.0

        total_charges = round(sum(float(t.get("transaction_costs", 0.0)) for t in trades), 2)
        total_slippage = round(sum(float(t.get("slippage_cost", 0.0)) for t in trades), 2)
        gross_pnl = round(sum(float(t.get("gross_profit", t.get("profit", 0.0))) for t in trades), 2)

        # Streaks & Drawdown
        max_win_streak = 0
        max_loss_streak = 0
        cur_win_streak = 0
        cur_loss_streak = 0

        peak_eq = self.initial_capital
        max_dd = 0.0
        dd_dates = set()

        for t in trades:
            p = float(t.get("profit", 0.0))
            if p > 0:
                cur_win_streak += 1
                cur_loss_streak = 0
                max_win_streak = max(max_win_streak, cur_win_streak)
            else:
                cur_loss_streak += 1
                cur_win_streak = 0
                max_loss_streak = max(max_loss_streak, cur_loss_streak)

        for eq_pt in equity_curve:
            eq = float(eq_pt["equity"])
            if eq > peak_eq:
                peak_eq = eq
            dd = peak_eq - eq
            if dd > max_dd:
                max_dd = dd
            if eq < peak_eq:
                pt_date = str(eq_pt.get("date", "")).split()[0]
                if pt_date:
                    dd_dates.add(pt_date)

        max_dd_pct = round((max_dd / peak_eq) * 100.0, 2) if peak_eq > 0 else 0.0
        dd_days = len(dd_dates) if dd_dates else (int(round(max_dd / max(100.0, avg_loss))) if avg_loss > 0 else 0)

        # Breakdowns
        # 1. Day of Week
        days_order = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
        day_stats = []
        for d in days_order:
            d_trades = [t for t in trades if t.get("day_of_week") == d]
            d_wins = [t for t in d_trades if float(t.get("profit", 0.0)) > 0]
            d_pnl = sum(float(t.get("profit", 0.0)) for t in d_trades)
            day_stats.append({
                "day": d,
                "trades": len(d_trades),
                "win_pct": round(len(d_wins) / max(1, len(d_trades)) * 100, 1),
                "pnl": round(d_pnl, 2)
            })

        # 2. Trade Type
        trade_types = [
            {"type": "Call Option Long (CE)", "trades": sum(1 for t in trades for leg in t.get("legs", []) if str(leg.get("option_type", "")).upper() == "CE" and str(leg.get("action", "")).upper() == "BUY")},
            {"type": "Call Option Short (CE)", "trades": sum(1 for t in trades for leg in t.get("legs", []) if str(leg.get("option_type", "")).upper() == "CE" and str(leg.get("action", "")).upper() == "SELL")},
            {"type": "Put Option Long (PE)", "trades": sum(1 for t in trades for leg in t.get("legs", []) if str(leg.get("option_type", "")).upper() == "PE" and str(leg.get("action", "")).upper() == "BUY")},
            {"type": "Put Option Short (PE)", "trades": sum(1 for t in trades for leg in t.get("legs", []) if str(leg.get("option_type", "")).upper() == "PE" and str(leg.get("action", "")).upper() == "SELL")}
        ]

        # 3. Monthly Matrix (ensure each trade is cleanly accounted)
        months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        monthly_matrix = []
        for m in months:
            m_trades = [
                t for t in trades
                if t.get("month") == m or (t.get("entry_time") and m in str(t.get("entry_time")))
            ]
            m_pnl = sum(float(t.get("profit", 0.0)) for t in m_trades)
            monthly_matrix.append({"month": m, "trades": len(m_trades), "pnl": round(m_pnl, 2)})

        first_date = trades[0]["entry_time"] if trades else "N/A"
        last_date = trades[-1]["exit_time"] if trades else "N/A"

        return {
            "run_name": self.config.get("run_name", "Algoverse-Strategy"),
            "run_type": "Historic",
            "status": "Completed",
            "first_trade_date": first_date,
            "last_trade_date": last_date,
            "date_range": f"{first_date} to {last_date}" if trades else "N/A",
            "consumed_credits": 1,
            "slippage": self.slippage,
            "instrument": self.symbol,
            "initial_capital": self.initial_capital,
            "cost_basis": self.config.get("cost_basis", "UNCONFIGURED"),
            "net_profit": round(net_profit, 2),
            "gross_pnl": gross_pnl,
            "gross_profit": gross_pnl,
            "total_charges": total_charges,
            "transaction_costs_total": total_charges,
            "total_slippage": total_slippage,
            "slippage_cost": total_slippage,
            "final_equity": round(final_equity, 2),
            "total_trades": total_trades,
            "winning_probability": round(winning_prob, 2),
            "profit_factor": profit_factor,
            "win_loss_ratio": win_loss_ratio,
            "max_capital_used": max_capital_used,
            "min_capital_used": min_capital_used,
            "avg_capital_used": avg_capital_used,
            "peak_capital_used": max_capital_used,
            "risk_per_trade": round(self.initial_capital * 0.01, 2),
            "max_drawdown": max_dd_pct,
            "max_drawdown_amount": round(max_dd, 2),
            "drawdown_days": dd_days,
            "avg_profit": round(avg_profit, 2),
            "avg_loss": round(avg_loss, 2),
            "win_streak": max_win_streak,
            "loss_streak": max_loss_streak,
            "max_profit": round(max([float(t.get("profit", 0.0)) for t in trades] + [0.0]), 2),
            "max_loss": round(min([float(t.get("profit", 0.0)) for t in trades] + [0.0]), 2),
            "equity_curve": equity_curve,
            "trades": trades,
            "analytics": {
                "day_of_week": day_stats,
                "trade_types": trade_types,
                "monthly_matrix": monthly_matrix,
                "instruments": [{"symbol": self.symbol, "trades": total_trades, "win_rate": round(winning_prob, 1), "pnl": round(net_profit, 2)}]
            }
        }
