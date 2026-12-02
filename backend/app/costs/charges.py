"""Canonical dated charge engine shared by backtest, paper, and broker adapters."""

from __future__ import annotations

import json
import math
from collections.abc import Iterable
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
CHARGE_PROFILE_PATH = (
    Path(__file__).parent.parent
    / "backtest"
    / "charge_profiles"
    / "upstox_2026_11_14.json"
)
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


class ChargeConfigurationError(ValueError):
    """Raised when a dated charge cannot be computed from configured rates."""


@lru_cache(maxsize=1)
def _load_profile() -> dict[str, Any]:
    try:
        profile = json.loads(CHARGE_PROFILE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ChargeConfigurationError(f"Unable to load charge profile: {exc}") from exc
    if profile.get("profile_id") != "upstox_public_schedule":
        raise ChargeConfigurationError("Charge profile has an unexpected profile_id.")
    if not isinstance(profile.get("gst_base_components"), list):
        raise ChargeConfigurationError("Charge profile must list gst_base_components.")
    if not isinstance(profile.get("needs_verification"), bool):
        raise ChargeConfigurationError(
            "Charge profile must explicitly declare needs_verification."
        )
    return profile


def validate_charge_profile(*, strict: bool = True) -> dict[str, Any]:
    """Report source-verification state and optionally refuse unverified rates."""
    profile = _load_profile()
    unverified = profile["needs_verification"]
    if strict and unverified:
        raise ChargeConfigurationError(
            "The charge profile needs owner/compliance verification before use."
        )
    return {
        "status": "UNVERIFIED" if unverified else "VERIFIED",
        "profile_id": profile["profile_id"],
        "source_url": profile["source_url"],
        "copied_date": profile["copied_date"],
        "warnings": (
            ["Charge profile rates and effective dates need owner/compliance verification."]
            if unverified
            else []
        ),
    }


def parse_trade_date(value: date | datetime | str | None) -> date:
    if value is None:
        raise ValueError("A fill timestamp/date is required for dated charges.")
    if isinstance(value, datetime):
        return value.astimezone(IST).date() if value.tzinfo else value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"Invalid fill timestamp/date: {value!r}.") from exc
        return parsed.astimezone(IST).date() if parsed.tzinfo else parsed.date()
    raise ValueError("Fill timestamp/date must be a date, datetime, or ISO string.")


def _select_effective_period(
    periods: list[dict[str, Any]],
    trade_date: date,
) -> tuple[dict[str, Any], bool]:
    if not periods:
        raise ChargeConfigurationError("Charge schedule has no effective periods.")
    parsed = []
    for period in periods:
        try:
            start = date.fromisoformat(period["effective_from"])
            end = (
                date.fromisoformat(period["effective_to"])
                if period.get("effective_to")
                else None
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ChargeConfigurationError("Charge profile has invalid effective dates.") from exc
        parsed.append((start, end, period))
    parsed.sort(key=lambda item: item[0])
    for index, (start, end, _) in enumerate(parsed):
        if end is not None and end < start:
            raise ChargeConfigurationError("Charge schedule effective_to precedes effective_from.")
        if index + 1 < len(parsed):
            next_start = parsed[index + 1][0]
            if end is None or next_start <= end:
                raise ChargeConfigurationError("Charge schedule effective periods overlap.")
    if trade_date < parsed[0][0]:
        return parsed[0][2], True
    for start, end, period in parsed:
        if trade_date >= start and (end is None or trade_date <= end):
            return period, False
    raise ChargeConfigurationError(f"No effective charge rate covers {trade_date.isoformat()}.")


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
    raise ChargeConfigurationError(f"Unsupported fee instrument segment: {segment!r}.")


def published_charge_profile() -> dict[str, Any]:
    profile = _load_profile()
    verification = validate_charge_profile(strict=False)
    return {
        "status": verification["status"].lower(),
        "schema_version": profile["schema_version"],
        "profile_id": profile["profile_id"],
        "profile_name": profile["profile_name"],
        "source_url": profile["source_url"],
        "copied_date": profile["copied_date"],
        "cost_basis": (
            "UNVERIFIED" if profile["needs_verification"] else "UNCONFIGURED"
        ),
        "has_nonzero_rates": True,
        "warnings": verification["warnings"],
    }


def combine_cost_bases(labels: list[str]) -> str:
    if not labels or "UNCONFIGURED" in labels:
        return "UNCONFIGURED"
    if "UNVERIFIED" in labels:
        return "UNVERIFIED"
    if "APPROXIMATED_WITH_CURRENT_RATES" in labels:
        return "APPROXIMATED_WITH_CURRENT_RATES"
    if all(label == "EXACT_DATED_RATES" for label in labels):
        return "EXACT_DATED_RATES"
    return "UNCONFIGURED"


def calculate_published_charges(
    turnover: float,
    *,
    side: str,
    trade_date: date | datetime | str,
    segment: str,
    strategy_type: str,
    exchange: str | None,
    order_count: int = 1,
    include_demat_charge: bool = True,
    is_options_exercise: bool = False,
    allow_unconfigured: bool = False,
    strict_reference_data: bool = False,
) -> dict[str, Any]:
    """Apply the configured dated profile to one fill's actual turnover."""
    profile = _load_profile()
    if strict_reference_data:
        validate_charge_profile(strict=True)
    value = float(turnover)
    if not math.isfinite(value) or value < 0:
        raise ValueError("turnover must be a finite, non-negative amount.")
    side = side.upper()
    if side not in {"BUY", "SELL"}:
        raise ValueError("side must be BUY or SELL.")
    if type(order_count) is not int or order_count < 1:
        raise ValueError("order_count must be a positive integer.")
    fill_date = parse_trade_date(trade_date)
    copied_date = date.fromisoformat(profile["copied_date"])
    approximate = fill_date > copied_date

    try:
        instrument_key = _instrument_charge_key(segment, strategy_type)
    except ChargeConfigurationError as exc:
        return _unconfigured_result(
            profile,
            ["instrument"],
            [str(exc)],
            allow_unconfigured,
        )
    rates = profile.get("instruments", {}).get(instrument_key)
    if rates is None:
        return _unconfigured_result(
            profile,
            ["instrument"],
            [f"No published rates are configured for {instrument_key}."],
            allow_unconfigured,
        )

    normalized_exchange = str(exchange or "").upper()
    transaction_periods = rates.get("transaction_periods", {}).get(normalized_exchange)
    missing: list[str] = []
    if not normalized_exchange:
        missing.append("exchange")
    elif transaction_periods is None:
        missing.append("exchange_transaction")
    if transaction_periods is None:
        transaction_charge = 0.0
        exchange_schedule = "unconfigured"
    else:
        transaction_period, old_transaction_rate = _select_effective_period(
            transaction_periods,
            fill_date,
        )
        approximate = approximate or old_transaction_rate
        transaction_charge = value * float(transaction_period["percent"]) / 100.0
        exchange_schedule = str(transaction_period["effective_from"])

    stt_period, old_stt_rate = _select_effective_period(rates["stt_periods"], fill_date)
    approximate = approximate or old_stt_rate
    brokerage_model = rates["brokerage"]
    fixed_brokerage = float(brokerage_model["fixed_per_order"])
    if "maximum_rate_percent" in brokerage_model:
        maximum_rate = float(brokerage_model["maximum_rate_percent"]) / 100.0
        brokerage = min(fixed_brokerage, value * maximum_rate / order_count) * order_count
    else:
        brokerage = fixed_brokerage * order_count if value > 0 else 0.0
    if is_options_exercise and instrument_key == "equity_options" and side == "SELL":
        stt = value * float(rates["exercised_option_sell_stt_percent"]) / 100.0
    else:
        stt = value * float(stt_period[f"{side.lower()}_percent"]) / 100.0
    stamp_duty = (
        value * float(rates["stamp_duty_buy_percent"]) / 100.0
        if side == "BUY"
        else 0.0
    )
    ipft = value * float(profile["ipft_per_crore"]) / 10_000_000.0
    sebi = value * float(profile["sebi_per_crore"]) / 10_000_000.0
    demat = (
        float(rates.get("demat_sell_per_scrip_day", 0.0))
        if include_demat_charge and instrument_key == "equity_delivery" and side == "SELL"
        else 0.0
    )
    components = {
        "brokerage": brokerage,
        "exchange_transaction": transaction_charge,
        "ipft": ipft,
        "demat": demat,
    }
    try:
        gst_base = sum(components[name] for name in profile["gst_base_components"])
    except (KeyError, TypeError) as exc:
        raise ChargeConfigurationError("Charge profile has an unknown GST-base component.") from exc
    gst = gst_base * float(profile["gst_rate_percent"]) / 100.0
    total = brokerage + transaction_charge + gst + stt + stamp_duty + ipft + sebi + demat

    warnings: list[str] = []
    unverified = profile["needs_verification"]
    if unverified:
        warnings.append(
            "Charge profile rates and effective dates need owner/compliance verification."
        )
    if missing:
        missing_warning = (
            f"Charge profile is incomplete for {instrument_key}/{normalized_exchange}: "
            + ", ".join(missing)
            + "."
        )
        warnings.append(missing_warning)
        if not allow_unconfigured:
            raise ChargeConfigurationError(missing_warning)
    if approximate:
        if fill_date > copied_date:
            warnings.append(
                "The fill date is after the profile copy date; latest known rates were applied as an approximation."
            )
        else:
            warnings.append(
                "The fill date predates the schedule; earliest known rates were applied as an approximation."
            )

    return {
        "brokerage": round(brokerage, 8),
        "exchange_transaction": round(transaction_charge, 8),
        "gst": round(gst, 8),
        "stt": round(stt, 8),
        "stamp_duty": round(stamp_duty, 8),
        "ipft": round(ipft, 8),
        "sebi": round(sebi, 8),
        "demat": round(demat, 8),
        "other": 0.0,
        "total": None if missing else round(total, 2),
        "turnover": round(value, 4),
        "effective_stt_schedule": str(stt_period["effective_from"]),
        "effective_exchange_schedule": exchange_schedule,
        "cost_basis": (
            "UNCONFIGURED"
            if missing
            else (
                "UNVERIFIED"
                if unverified
                else (
                    "APPROXIMATED_WITH_CURRENT_RATES"
                    if approximate
                    else "EXACT_DATED_RATES"
                )
            )
        ),
        "data_verification": "UNVERIFIED" if unverified else "VERIFIED",
        "unconfigured_components": missing,
        "warnings": warnings,
        "profile_id": profile["profile_id"],
        "source_url": profile["source_url"],
        "copied_date": profile["copied_date"],
    }


def _unconfigured_result(
    profile: dict[str, Any],
    missing: list[str],
    warnings: list[str],
    allow_unconfigured: bool,
) -> dict[str, Any]:
    if not allow_unconfigured:
        raise ChargeConfigurationError("; ".join(warnings))
    return {
        "brokerage": 0.0,
        "exchange_transaction": 0.0,
        "gst": 0.0,
        "stt": 0.0,
        "stamp_duty": 0.0,
        "ipft": 0.0,
        "sebi": 0.0,
        "demat": 0.0,
        "other": 0.0,
        "total": None,
        "cost_basis": "UNCONFIGURED",
        "data_verification": (
            "UNVERIFIED" if profile.get("needs_verification") else "VERIFIED"
        ),
        "unconfigured_components": missing,
        "warnings": warnings,
        "profile_id": profile["profile_id"],
        "source_url": profile["source_url"],
        "copied_date": profile["copied_date"],
    }


def _fill_price(fill: Any, label: str) -> float:
    if isinstance(fill, dict):
        fill = fill.get("fill_price", fill.get("price"))
    if fill is None:
        raise ValueError(f"{label} fill price is required.")
    value = float(fill)
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{label} fill price must be finite and non-negative.")
    return value


def calculate_round_trip(
    legs: Iterable[dict[str, Any]],
    *,
    allow_unconfigured: bool = False,
) -> dict[str, Any]:
    """Calculate charges on each leg's entry and exit fill using its own dates."""
    outputs = []
    totals: dict[str, Any] = {
        "brokerage": 0.0,
        "exchange_transaction": 0.0,
        "gst": 0.0,
        "stt": 0.0,
        "stamp_duty": 0.0,
        "ipft": 0.0,
        "sebi": 0.0,
        "demat": 0.0,
        "other": 0.0,
        "total": 0.0,
    }
    cost_bases: list[str] = []
    warnings: list[str] = []
    complete_total = True
    for index, leg in enumerate(legs):
        try:
            entry_date = parse_trade_date(leg["entry_date"])
            exit_date = parse_trade_date(leg["exit_date"])
            quantity_value = leg.get("quantity", leg.get("qty"))
            if quantity_value is None:
                raise ValueError("quantity is required.")
            quantity = float(quantity_value)
            if not math.isfinite(quantity) or quantity < 0:
                raise ValueError("quantity must be finite and non-negative.")
            entry_price = _fill_price(leg.get("entry_fill"), "entry")
            exit_price = _fill_price(leg.get("exit_fill"), "exit")
            entry_side = str(leg["action"]).upper()
            if entry_side not in {"BUY", "SELL"}:
                raise ValueError("action must be BUY or SELL.")
            exit_side = "SELL" if entry_side == "BUY" else "BUY"
            segment = str(leg["segment"])
            strategy_type = str(leg["strategy_type"])
            exchange = leg.get("exchange")
            include_demat_charge = bool(leg.get("include_demat_charge", False))
        except (KeyError, TypeError) as exc:
            raise ValueError(f"Round-trip leg {index} is missing required fill metadata.") from exc
        entry = calculate_published_charges(
            quantity * entry_price,
            side=entry_side,
            trade_date=entry_date,
            segment=segment,
            strategy_type=strategy_type,
            exchange=exchange,
            allow_unconfigured=allow_unconfigured,
            include_demat_charge=include_demat_charge,
        )
        exit_ = calculate_published_charges(
            quantity * exit_price,
            side=exit_side,
            trade_date=exit_date,
            segment=segment,
            strategy_type=strategy_type,
            exchange=exchange,
            allow_unconfigured=allow_unconfigured,
            include_demat_charge=include_demat_charge,
        )
        for component in totals:
            if component == "total" and (
                entry.get("total") is None or exit_.get("total") is None
            ):
                complete_total = False
                continue
            totals[component] += float(entry.get(component, 0.0)) + float(
                exit_.get(component, 0.0)
            )
        cost_bases.extend([entry["cost_basis"], exit_["cost_basis"]])
        warnings.extend(entry["warnings"] + exit_["warnings"])
        outputs.append({"entry": entry, "exit": exit_})
    result = {
        component: round(value, 2 if component == "total" else 8)
        for component, value in totals.items()
        if not (component == "total" and not complete_total)
    }
    if not complete_total:
        result["total"] = None
    result.update({
        "legs": outputs,
        "cost_basis": combine_cost_bases(cost_bases),
        "warnings": warnings,
    })
    return result


def transaction_cost_profile(
    config: dict[str, Any] | None = None,
    *,
    as_of: date | None = None,
) -> dict[str, Any]:
    """Describe the completeness of a caller-supplied rate profile."""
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
    warnings = [
        "No effective-dated per-instrument, exchange, and side fee schedule is loaded; cost basis is UNCONFIGURED."
    ]
    status = "configured"
    if not any(value > 0 for value in rates.values()):
        status = "zero_cost"
        warnings.append("All transaction charge rates are zero; net P&L excludes transaction charges.")
    elif missing_rates:
        status = "incomplete"
        warnings.append("Transaction charge profile is incomplete; unspecified rate fields are treated as zero.")
    elif not profile_name or not source or not effective_from_text or not effective_to_text:
        status = "unverified"
        warnings.append("Transaction charge rates lack a profile name, source, or effective-date range.")
    elif as_of is None:
        status = "date_unchecked"
        warnings.append("No as_of date was supplied; profile freshness was not assessed.")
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
                warnings.append("Transaction charge profile effective_from is after effective_to.")
            elif as_of < effective_from:
                status = "not_yet_effective"
                warnings.append("Transaction charge profile is not yet effective; review before use.")
            elif as_of > effective_to:
                status = "stale"
                warnings.append("Transaction charge profile is past its effective_to date and may be stale.")
            elif zero_rates:
                status = "configured_with_zero_rates"
                warnings.append("Some transaction charge rates are explicitly zero: " + ", ".join(zero_rates) + ".")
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
    """Calculate caller-configured percentage charges or a current provider quote."""
    if provider_charges is not None:
        if provider_charges.get("historical"):
            raise ValueError("Current Upstox charges cannot be used as historical backtest rates.")
        charges = provider_charges.get("charges", provider_charges)
        if not isinstance(charges, dict) or "total" not in charges:
            raise ValueError("provider_charges must contain Upstox charges.total.")
        taxes = charges.get("taxes") or {}
        other = charges.get("other_charges") or charges.get("otherTaxes") or {}
        return {
            "brokerage": _provider_value(charges.get("brokerage"), "brokerage"),
            "exchange_transaction": _provider_value(other.get("transaction"), "transaction"),
            "gst": _provider_value(taxes.get("gst"), "gst"),
            "stt": _provider_value(taxes.get("stt"), "stt"),
            "sebi": _provider_value(other.get("sebi_turnover"), "sebi_turnover"),
            "ipft": _provider_value(other.get("ipft"), "ipft"),
            "stamp_duty": _provider_value(taxes.get("stamp_duty"), "stamp_duty"),
            "other": _provider_value(other.get("clearing"), "clearing"),
            "total": _provider_value(charges["total"], "total"),
        }
    settings = config or {}
    amount = float(turnover)
    if not math.isfinite(amount) or amount < 0:
        raise ValueError("turnover must be a finite, non-negative amount.")
    side = side.upper()
    if side not in {"BUY", "SELL"}:
        raise ValueError("side must be BUY or SELL.")
    brokerage = amount * _rate(settings, "brokerage_rate")
    exchange = amount * _rate(settings, "exchange_transaction_rate")
    sebi = amount * _rate(settings, "sebi_rate")
    ipft = amount * _rate(settings, "ipft_rate")
    other = amount * _rate(settings, "other_rate")
    stt = amount * _rate(settings, "stt_rate") if side == "SELL" else 0.0
    stamp = amount * _rate(settings, "stamp_duty_rate") if side == "BUY" else 0.0
    gst_components = settings.get(
        "gst_base_components",
        ["brokerage", "exchange_transaction", "ipft"],
    )
    component_values = {
        "brokerage": brokerage,
        "exchange_transaction": exchange,
        "ipft": ipft,
        "demat": float(settings.get("demat_charge", 0.0) or 0.0),
    }
    try:
        gst_base = sum(component_values[name] for name in gst_components)
    except (KeyError, TypeError) as exc:
        raise ValueError("gst_base_components contains an unknown charge component.") from exc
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
