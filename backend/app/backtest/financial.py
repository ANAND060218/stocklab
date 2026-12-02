"""Deterministic execution-cost, margin, and performance calculations."""

from __future__ import annotations

import json
import math
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any


CHARGE_FIELDS = (
    "brokerage_rate",
    "exchange_transaction_rate",
    "gst_rate",
    "stt_rate",
    "sebi_rate",
    "stamp_duty_rate",
    "ipft_rate",
    "other_rate",
)
CHARGE_PROFILE_METADATA = (
    "profile_name",
    "source",
    "effective_from",
    "effective_to",
)
UPSTOX_CHARGE_PROFILE_PATH = (
    Path(__file__).parent / "charge_profiles" / "upstox_2026_11_14.json"
)


@lru_cache(maxsize=1)
def _load_upstox_charge_profile() -> dict[str, Any]:
    profile = json.loads(UPSTOX_CHARGE_PROFILE_PATH.read_text(encoding="utf-8"))
    if profile.get("profile_id") != "upstox_public_schedule":
        raise ValueError("Upstox charge profile has an unexpected profile_id.")
    date.fromisoformat(profile["copied_date"])
    return profile


def published_charge_profile() -> dict[str, Any]:
    profile = _load_upstox_charge_profile()
    return {
        "status": "loaded",
        "schema_version": profile["schema_version"],
        "profile_id": profile["profile_id"],
        "profile_name": profile["profile_name"],
        "source_url": profile["source_url"],
        "copied_date": profile["copied_date"],
        "cost_basis": "UNCONFIGURED",
        "has_nonzero_rates": True,
        "warnings": [],
    }


def combine_cost_bases(labels: list[str]) -> str:
    if not labels or "UNCONFIGURED" in labels:
        return "UNCONFIGURED"
    if "APPROXIMATED_WITH_CURRENT_RATES" in labels:
        return "APPROXIMATED_WITH_CURRENT_RATES"
    if all(label == "EXACT_DATED_RATES" for label in labels):
        return "EXACT_DATED_RATES"
    return "UNCONFIGURED"


def _select_effective_period(
    periods: list[dict[str, Any]],
    trade_date: date,
) -> tuple[dict[str, Any], bool]:
    if not periods:
        raise ValueError("Charge schedule has no effective periods.")
    parsed = [
        (
            date.fromisoformat(period["effective_from"]),
            date.fromisoformat(period["effective_to"])
            if period.get("effective_to")
            else None,
            period,
        )
        for period in periods
    ]
    parsed.sort(key=lambda item: item[0])
    for index, (start, end, _) in enumerate(parsed):
        if end is not None and end < start:
            raise ValueError("Charge schedule effective_to precedes effective_from.")
        if index + 1 < len(parsed):
            next_start = parsed[index + 1][0]
            if end is None or next_start <= end:
                raise ValueError("Charge schedule effective periods overlap.")
    if trade_date < parsed[0][0]:
        return parsed[0][2], True
    for start, end, period in parsed:
        if trade_date >= start and (end is None or trade_date <= end):
            return period, False
    raise ValueError(f"No effective charge rate covers {trade_date.isoformat()}.")


def _instrument_charge_key(segment: str, strategy_type: str) -> str:
    normalized = segment.strip().lower()
    if normalized in {"option", "options"}:
        return "equity_options"
    if normalized in {"future", "futures"}:
        return "equity_futures"
    if normalized in {"equity", "stock"}:
        return (
            "equity_intraday"
            if strategy_type.strip().lower() == "intraday"
            else "equity_delivery"
        )
    raise ValueError(f"Unsupported fee instrument segment: {segment!r}.")


def calculate_published_charges(
    turnover: float,
    *,
    side: str,
    trade_date: date,
    segment: str,
    strategy_type: str,
    exchange: str | None,
    order_count: int = 1,
    include_demat_charge: bool = True,
) -> dict[str, Any]:
    """Apply the loaded Upstox schedule for one dated fill/order."""
    profile = _load_upstox_charge_profile()
    turnover = float(turnover)
    if not math.isfinite(turnover) or turnover < 0:
        raise ValueError("turnover must be a finite, non-negative amount.")
    side = side.upper()
    if side not in {"BUY", "SELL"}:
        raise ValueError("side must be BUY or SELL.")
    if order_count < 1:
        raise ValueError("order_count must be at least one.")
    if isinstance(trade_date, str):
        trade_date = date.fromisoformat(trade_date)
    if not isinstance(trade_date, date):
        raise ValueError("trade_date must be a date or ISO date string.")

    copied_date = date.fromisoformat(profile["copied_date"])
    after_copy_date = trade_date > copied_date

    try:
        instrument_key = _instrument_charge_key(segment, strategy_type)
    except ValueError as exc:
        return {
            "total": 0.0,
            "cost_basis": "UNCONFIGURED",
            "unconfigured_components": ["instrument"],
            "warnings": [str(exc)],
            "profile_id": profile["profile_id"],
            "source_url": profile["source_url"],
            "copied_date": profile["copied_date"],
        }
    rates = profile["instruments"].get(instrument_key)
    if rates is None:
        return {
            "total": 0.0,
            "cost_basis": "UNCONFIGURED",
            "unconfigured_components": ["instrument"],
            "warnings": [f"No published rates are configured for {instrument_key}."],
            "profile_id": profile["profile_id"],
            "source_url": profile["source_url"],
            "copied_date": profile["copied_date"],
        }

    normalized_exchange = str(exchange or "").upper()
    transaction_periods = rates.get("transaction_periods", {}).get(
        normalized_exchange
    )
    missing: list[str] = []
    approximate = after_copy_date
    if not normalized_exchange:
        missing.append("exchange")
    elif transaction_periods is None:
        missing.append("exchange_transaction")
    else:
        transaction_period, used_earliest_transaction = _select_effective_period(
            transaction_periods, trade_date
        )
        approximate = approximate or used_earliest_transaction

    stt_period, used_earliest_stt = _select_effective_period(
        rates["stt_periods"], trade_date
    )
    approximate = approximate or used_earliest_stt
    if not normalized_exchange or transaction_periods is None:
        exchange_transaction = 0.0
    else:
        exchange_transaction = turnover * float(transaction_period["percent"]) / 100

    brokerage_model = rates["brokerage"]
    fixed_brokerage = float(brokerage_model["fixed_per_order"])
    if "maximum_rate_percent" in brokerage_model:
        maximum_rate = float(brokerage_model["maximum_rate_percent"]) / 100
        brokerage = min(fixed_brokerage, turnover * maximum_rate / order_count)
        brokerage *= order_count
    else:
        brokerage = fixed_brokerage * order_count
    stt = (
        turnover * float(stt_period[f"{side.lower()}_percent"]) / 100
    )
    stamp_duty = (
        turnover * float(rates["stamp_duty_buy_percent"]) / 100
        if side == "BUY"
        else 0.0
    )
    ipft = turnover * float(profile["ipft_per_crore"]) / 10_000_000
    sebi = turnover * float(profile["sebi_per_crore"]) / 10_000_000
    demat = (
        float(rates.get("demat_sell_per_scrip_day", 0.0))
        if include_demat_charge and side == "SELL"
        else 0.0
    )
    gst = (
        brokerage + exchange_transaction + ipft
    ) * float(profile["gst_rate_percent"]) / 100
    total = (
        brokerage + exchange_transaction + gst + stt + stamp_duty + ipft + sebi + demat
    )
    cost_basis = (
        "UNCONFIGURED"
        if missing
        else (
            "APPROXIMATED_WITH_CURRENT_RATES"
            if approximate
            else "EXACT_DATED_RATES"
        )
    )
    warnings = []
    if "exchange_transaction" in missing:
        warnings.append(
            f"{normalized_exchange or 'Unknown'} transaction charges are not specified "
            f"for {instrument_key}; configure a verified scrip-group rate if applicable."
        )
    if "exchange" in missing:
        warnings.append(
            "Exchange could not be determined from the contract key or strategy configuration."
        )
    if approximate:
        if after_copy_date:
            warnings.append(
                "The trade date is after the profile copy date; the latest known "
                "published rates were applied as an approximation."
            )
        else:
            warnings.append(
                "The trade date predates the schedule; the earliest known rates "
                "were applied as an approximation."
            )
    return {
        "brokerage": round(brokerage, 8),
        "exchange_transaction": round(exchange_transaction, 8),
        "gst": round(gst, 8),
        "stt": round(stt, 8),
        "stamp_duty": round(stamp_duty, 8),
        "ipft": round(ipft, 8),
        "sebi": round(sebi, 8),
        "demat": round(demat, 8),
        "other": 0.0,
        "total": round(total, 2),
        "cost_basis": cost_basis,
        "unconfigured_components": missing,
        "warnings": warnings,
        "profile_id": profile["profile_id"],
        "source_url": profile["source_url"],
        "copied_date": profile["copied_date"],
    }


def transaction_cost_profile(
    config: dict[str, Any] | None = None,
    *,
    as_of: date | None = None,
) -> dict[str, Any]:
    """Describe whether configured transaction charges are complete and current."""
    settings = config or {}
    rates = {
        field: float(settings.get(field, 0.0) or 0.0)
        for field in CHARGE_FIELDS
    }
    for field, value in rates.items():
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"{field} must be a finite, non-negative percentage.")

    missing_rates = [
        field for field in CHARGE_FIELDS
        if field not in settings or settings[field] is None
    ]
    zero_rates = [field for field, value in rates.items() if value == 0]
    profile_name = str(settings.get("profile_name") or "").strip()
    source = str(settings.get("source") or "").strip()
    effective_from_text = str(settings.get("effective_from") or "").strip()
    effective_to_text = str(settings.get("effective_to") or "").strip()
    today = as_of or date.today()
    warnings: list[str] = []
    status = "configured"
    warnings.append(
        "No effective-dated per-instrument, exchange, and side fee schedule is loaded; "
        "cost basis is UNCONFIGURED."
    )

    if not any(value > 0 for value in rates.values()):
        status = "zero_cost"
        warnings.append(
            "All transaction charge rates are zero; net P&L excludes transaction charges."
        )
    elif missing_rates:
        status = "incomplete"
        warnings.append(
            "Transaction charge profile is incomplete; unspecified rate fields are treated as zero."
        )
    elif not profile_name or not source or not effective_from_text or not effective_to_text:
        status = "unverified"
        warnings.append(
            "Transaction charge rates lack a profile name, source, or effective-date range."
        )
    else:
        try:
            effective_from = date.fromisoformat(effective_from_text)
            effective_to = date.fromisoformat(effective_to_text)
        except ValueError:
            status = "invalid_dates"
            warnings.append("Transaction charge profile has invalid effective dates.")
        else:
            if effective_from > effective_to:
                status = "invalid_dates"
                warnings.append(
                    "Transaction charge profile effective_from is after effective_to."
                )
            elif today < effective_from:
                status = "not_yet_effective"
                warnings.append(
                    "Transaction charge profile is not yet effective; review before use."
                )
            elif today > effective_to:
                status = "stale"
                warnings.append(
                    "Transaction charge profile is past its effective_to date and may be stale."
                )
            elif zero_rates:
                status = "configured_with_zero_rates"
                warnings.append(
                    "Some transaction charge rates are explicitly zero: "
                    + ", ".join(zero_rates)
                    + "."
                )

    return {
        "status": status,
        "profile_name": profile_name or None,
        "source": source or None,
        "effective_from": effective_from_text or None,
        "effective_to": effective_to_text or None,
        "rates": rates,
        "missing_rate_fields": missing_rates,
        "zero_rate_fields": zero_rates,
        "has_nonzero_rates": any(value > 0 for value in rates.values()),
        "basis": "configured_rates_applied_to_historical_trades",
        "cost_basis": "UNCONFIGURED",
        "warnings": warnings,
    }


def _provider_value(value: Any, field: str) -> float:
    parsed = float(value or 0.0)
    if not math.isfinite(parsed) or parsed < 0:
        raise ValueError(f"provider charge {field} must be finite and non-negative.")
    return parsed


def _rate(config: dict[str, Any], name: str) -> float:
    value = float(config.get(name, 0.0) or 0.0)
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be a finite, non-negative percentage.")
    return value / 100.0


def calculate_charges(
    turnover: float,
    *,
    side: str,
    config: dict[str, Any] | None = None,
    provider_charges: dict[str, Any] | None = None,
) -> dict[str, float]:
    """Calculate configured charges as percentages of turnover.

    Rates are percentages, not decimals. GST applies only to brokerage,
    exchange transaction charges, and IPFT.
    """
    if provider_charges is not None:
        if provider_charges.get("historical"):
            raise ValueError(
                "Current Upstox charges cannot be used as historical backtest rates."
            )
        charges = provider_charges.get("charges", provider_charges)
        if not isinstance(charges, dict) or "total" not in charges:
            raise ValueError("provider_charges must contain Upstox charges.total.")
        taxes = charges.get("taxes") or {}
        other = charges.get("other_charges") or charges.get("otherTaxes") or {}
        return {
            "brokerage": _provider_value(charges.get("brokerage"), "brokerage"),
            "exchange_transaction": _provider_value(
                other.get("transaction"), "transaction"
            ),
            "gst": _provider_value(taxes.get("gst"), "gst"),
            "stt": _provider_value(taxes.get("stt"), "stt"),
            "sebi": _provider_value(other.get("sebi_turnover"), "sebi_turnover"),
            "ipft": _provider_value(other.get("ipft"), "ipft"),
            "stamp_duty": _provider_value(taxes.get("stamp_duty"), "stamp_duty"),
            "other": _provider_value(other.get("clearing"), "clearing"),
            "total": _provider_value(charges["total"], "total"),
        }
    settings = config or {}
    turnover = float(turnover)
    if not math.isfinite(turnover) or turnover < 0:
        raise ValueError("turnover must be a finite, non-negative amount.")
    side = side.upper()
    if side not in {"BUY", "SELL"}:
        raise ValueError("side must be BUY or SELL.")

    brokerage = turnover * _rate(settings, "brokerage_rate")
    exchange = turnover * _rate(settings, "exchange_transaction_rate")
    sebi = turnover * _rate(settings, "sebi_rate")
    ipft = turnover * _rate(settings, "ipft_rate")
    other = turnover * _rate(settings, "other_rate")
    stt = turnover * _rate(settings, "stt_rate") if side == "SELL" else 0.0
    stamp = turnover * _rate(settings, "stamp_duty_rate") if side == "BUY" else 0.0
    gst_base = brokerage + exchange + ipft
    gst = gst_base * _rate(settings, "gst_rate")
    total = brokerage + exchange + gst + stt + sebi + stamp + ipft + other
    return {
        "brokerage": round(brokerage, 8),
        "exchange_transaction": round(exchange, 8),
        "gst": round(gst, 8),
        "stt": round(stt, 8),
        "sebi": round(sebi, 8),
        "ipft": round(ipft, 8),
        "stamp_duty": round(stamp, 8),
        "other": round(other, 8),
        "total": round(total, 8),
    }


def calculate_margin_requirement(
    legs: list[dict[str, Any]],
    *,
    spot: float | None = None,
    config: dict[str, Any] | None = None,
    provider_margin: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Calculate configured margin and identify unconfigured approximations.

    Long option/equity premium costs are calculated directly. Short options
    and futures require explicit per-leg margin configuration; they are never
    assigned a fabricated broker margin.
    """
    if provider_margin is not None:
        if provider_margin.get("historical"):
            raise ValueError(
                "Current Upstox margin cannot be used as historical backtest margin."
            )
        if "final_margin" not in provider_margin:
            raise ValueError("provider_margin must contain Upstox final_margin.")
        return {
            "required": float(provider_margin.get("required_margin", 0.0) or 0.0),
            "final": float(provider_margin["final_margin"]),
            "components": provider_margin.get("margins") or [],
            "status": "current_provider",
            "source": "upstox_api",
            "historical": False,
            "unconfigured_legs": [],
        }
    settings = config or {}
    total = 0.0
    components: list[dict[str, Any]] = []
    unconfigured: list[str] = []
    for index, leg in enumerate(legs):
        action = str(leg.get("action", "Buy")).upper()
        segment = str(leg.get("segment", "Option")).lower()
        quantity = int(leg.get("qty", 0) or 0)
        price = float(leg.get("entry_market_price", leg.get("entry_premium", 0)) or 0)
        notional = abs(price * quantity)
        if action == "BUY" and segment in {"option", "equity"}:
            required = notional
            source = "premium_notional"
        else:
            per_lot = leg.get("margin_per_lot", settings.get("margin_per_lot"))
            margin_percent = leg.get("margin_percent", settings.get("margin_percent"))
            lots = int(leg.get("lots", 1) or 1)
            if per_lot is not None:
                required = float(per_lot) * lots
                source = "configured_per_lot"
            elif margin_percent is not None:
                base = abs(float(spot or 0) * quantity) if segment == "futures" else notional
                required = base * float(margin_percent) / 100.0
                source = "configured_percent"
            else:
                required = 0.0
                source = "unconfigured"
                unconfigured.append(f"leg[{index}] {segment} {action}")
        if required < 0 or not math.isfinite(required):
            raise ValueError(f"Invalid margin requirement for leg[{index}].")
        total += required
        components.append({
            "leg_index": index,
            "required": round(required, 8),
            "source": source,
        })
    return {
        "required": round(total, 8),
        "components": components,
        "status": "approximate" if unconfigured else "configured",
        "unconfigured_legs": unconfigured,
    }


def performance_metrics(
    profits: list[float],
    equity: list[float],
    initial: float,
    *,
    daily_equity: list[float] | None = None,
    trade_durations_seconds: list[float] | None = None,
) -> dict[str, Any]:
    """Return net trade metrics and mark-to-market drawdown from equity samples."""
    values = [float(value) for value in profits]
    wins = [value for value in values if value > 0]
    losses = [value for value in values if value < 0]
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    returns = []
    return_samples = daily_equity if daily_equity is not None else equity
    for before, after in zip(return_samples, return_samples[1:]):
        if before:
            returns.append((after - before) / before)
    mean_return = sum(returns) / len(returns) if returns else 0.0
    variance = (
        sum((value - mean_return) ** 2 for value in returns) / len(returns)
        if returns else 0.0
    )
    deviation = math.sqrt(variance)
    downside = [min(0.0, value) for value in returns]
    downside_deviation = math.sqrt(
        sum(value * value for value in downside) / len(downside)
    ) if downside else 0.0
    peak = float(initial)
    max_drawdown = 0.0
    for value in equity:
        peak = max(peak, float(value))
        max_drawdown = max(max_drawdown, peak - float(value))
    average_win = sum(wins) / len(wins) if wins else 0.0
    average_loss = abs(sum(losses)) / len(losses) if losses else 0.0
    durations = [float(value) for value in trade_durations_seconds or []]
    return {
        "gross_profit": round(gross_profit, 8),
        "gross_loss": round(gross_loss, 8),
        "profit_factor": round(gross_profit / gross_loss, 8) if gross_loss else (round(gross_profit, 8) if gross_profit else 1.0),
        "expectancy": round(sum(values) / len(values), 8) if values else 0.0,
        "win_rate_pct": round(len(wins) / len(values) * 100.0, 8) if values else 0.0,
        "average_win": round(average_win, 8),
        "average_loss": round(average_loss, 8),
        "risk_reward_ratio": round(average_win / average_loss, 8)
        if average_loss else 0.0,
        "sharpe_ratio": round(mean_return / deviation * math.sqrt(252), 8)
        if deviation else 0.0,
        "sortino_ratio": round(mean_return / downside_deviation * math.sqrt(252), 8)
        if downside_deviation else 0.0,
        "max_drawdown": round(max_drawdown, 8),
        "average_trade_duration_seconds": round(
            sum(durations) / len(durations), 8
        ) if durations else 0.0,
        "trade_duration_count": len(durations),
        "return_frequency": "daily" if daily_equity is not None else "input_interval",
        "drawdown_basis": "mark_to_market_equity",
    }
