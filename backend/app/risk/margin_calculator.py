"""Conservative, data-backed margin estimation for single and multi-leg orders."""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any, Literal

from .models import (
    LegMarginDetail,
    MarginEstimate,
    MarginRequirement,
)
from .risk_calculator import RiskCalculator

MARGIN_PARAMETERS_PATH = Path(__file__).parent / "data" / "margin_params.json"


class MarginParameterUnavailable(ValueError):
    """Raised when required, verified margin assumptions are unavailable."""


def load_margin_parameters(
    *,
    underlying: str,
    effective_date: date | str,
    path: Path = MARGIN_PARAMETERS_PATH,
) -> dict[str, Any]:
    """Load verified, date-effective parameters; never treat an unverified record as data."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise MarginParameterUnavailable(f"Unable to load margin parameters from {path}") from exc

    if document.get("needs_verification") is True:
        raise MarginParameterUnavailable("Margin parameter data requires owner verification")
    try:
        as_of = date.fromisoformat(effective_date) if isinstance(effective_date, str) else effective_date
    except ValueError as exc:
        raise MarginParameterUnavailable("effective_date must be an ISO calendar date") from exc
    if not isinstance(as_of, date):
        raise MarginParameterUnavailable("effective_date is required")

    records = document.get("underlyings", {}).get(underlying.upper(), [])
    for record in records:
        if record.get("needs_verification") is True:
            continue
        start = date.fromisoformat(record["effective_from"])
        end = date.fromisoformat(record["effective_to"]) if record.get("effective_to") else None
        if start <= as_of and (end is None or as_of <= end):
            return _validate_parameters(record)
    raise MarginParameterUnavailable(
        f"No verified margin parameters for {underlying} on {as_of.isoformat()}"
    )


def _validate_parameters(parameters: dict[str, Any]) -> dict[str, float]:
    if parameters.get("needs_verification") is True:
        raise MarginParameterUnavailable("Margin parameters require owner verification")
    validated: dict[str, float] = {}
    for key in ("span_pct", "exposure_pct"):
        value = parameters.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise MarginParameterUnavailable(f"Missing numeric margin parameter: {key}")
        if not math.isfinite(value) or value < 0:
            raise MarginParameterUnavailable(f"Invalid margin parameter: {key}")
        validated[key] = float(value)
    if validated["span_pct"] <= 0:
        raise MarginParameterUnavailable("span_pct must be greater than zero")
    return validated


def _leg_values(leg: dict[str, Any], index: int) -> tuple[str, str, float, float, str | None, float | None]:
    side = str(leg.get("side", leg.get("action", "BUY"))).upper()
    if side not in {"BUY", "LONG", "SELL", "SHORT"}:
        raise ValueError(f"Unsupported side on margin leg {index}: {side}")
    instrument_type = str(leg.get("instrument_type", leg.get("segment", "option"))).lower()
    option_type = leg.get("option_type")
    quantity = abs(float(leg.get("quantity", leg.get("qty", 1))))
    price = float(
        leg.get(
            "entry_fill_price",
            leg.get("price", leg.get("entry_price", leg.get("entry_premium", 0))),
        )
    )
    strike_value = leg.get("strike")
    strike = float(strike_value) if strike_value is not None else None
    if instrument_type not in {"option", "equity", "future", "futures"}:
        raise ValueError(f"Unsupported instrument type on margin leg {index}: {instrument_type}")
    if instrument_type == "option" and option_type is None:
        raise ValueError(f"Option margin leg {index} requires option_type")
    if not math.isfinite(quantity) or quantity <= 0:
        raise ValueError(f"Margin leg {index} quantity must be positive and finite")
    if not math.isfinite(price) or price < 0:
        raise ValueError(f"Margin leg {index} price must be non-negative and finite")
    if strike is not None and (not math.isfinite(strike) or strike < 0):
        raise ValueError(f"Margin leg {index} strike must be non-negative and finite")
    return side, instrument_type, quantity, price, str(option_type).upper() if option_type else None, strike


class MarginCalculator:
    """Margin estimator; provider values override but never hide the calculated estimate."""

    @classmethod
    def estimate_margin(
        cls,
        legs: Sequence[dict[str, Any]],
        *,
        underlying: str,
        effective_date: date | str,
        available_capital: float,
        underlying_spot: float,
        margin_parameters: dict[str, Any] | None = None,
        provider_margin: dict[str, Any] | float | None = None,
        allow_premium_only: bool = False,
    ) -> MarginEstimate:
        if not math.isfinite(available_capital) or available_capital < 0:
            raise ValueError("available_capital must be finite and non-negative")
        if not math.isfinite(underlying_spot) or underlying_spot <= 0:
            raise ValueError("underlying_spot must be finite and greater than zero")
        normalized = [_leg_values(leg, index) for index, leg in enumerate(legs)]
        has_short_position = any(
            side in {"SELL", "SHORT"}
            for side, _, _, _, _, _ in normalized
        )
        requires_scenario_parameters = has_short_position or any(
            kind in {"future", "futures"}
            for _, kind, _, _, _, _ in normalized
        )
        parameters: dict[str, float] | None
        if margin_parameters is None and requires_scenario_parameters:
            try:
                parameters = load_margin_parameters(
                    underlying=underlying,
                    effective_date=effective_date,
                )
            except MarginParameterUnavailable:
                if not allow_premium_only:
                    raise
                parameters = None
        elif margin_parameters is not None:
            parameters = _validate_parameters(margin_parameters)
        else:
            parameters = None

        premium_paid = sum(
            price * quantity
            for side, kind, quantity, price, _, _ in normalized
            if side in {"BUY", "LONG"} and kind == "option"
        )
        premium_received = sum(
            price * quantity
            for side, kind, quantity, price, _, _ in normalized
            if side in {"SELL", "SHORT"} and kind == "option"
        )
        cash_component = sum(
            price * quantity
            for side, kind, quantity, price, _, _ in normalized
            if side in {"BUY", "LONG"} and kind == "equity"
        )
        if not legs:
            estimated_required = 0.0
            span_component = exposure_component = 0.0
            basis: Literal["APPROX_SCENARIO", "PROVIDER_CURRENT", "PREMIUM_ONLY"] = (
                "PREMIUM_ONLY" if allow_premium_only and parameters is None else "APPROX_SCENARIO"
            )
            warnings: tuple[str, ...] = ()
        elif parameters is None:
            estimated_required = premium_paid + cash_component
            span_component = exposure_component = 0.0
            basis = "APPROX_SCENARIO" if cash_component > 0 else "PREMIUM_ONLY"
            warnings = (
                ("Unverified derivative margin parameters; estimate includes premium only.",)
                if requires_scenario_parameters
                else ()
            )
        else:
            span_pct = parameters["span_pct"]
            exposure_pct = parameters["exposure_pct"]
            scenario_prices = {
                max(0.0, underlying_spot * (1.0 - span_pct)),
                underlying_spot,
                underlying_spot * (1.0 + span_pct),
            }
            lower_shock = max(0.0, underlying_spot * (1.0 - span_pct))
            upper_shock = underlying_spot * (1.0 + span_pct)
            for leg in legs:
                strike = leg.get("strike")
                if strike is not None:
                    strike_price = float(strike)
                    if lower_shock <= strike_price <= upper_shock:
                        scenario_prices.add(strike_price)
            scenario_losses: list[float] = []
            for terminal_spot in scenario_prices:
                pnl = RiskCalculator.calculate_payoff_at_price(legs, terminal_spot)
                scenario_losses.append(max(0.0, -pnl))
            span_component = max(scenario_losses, default=0.0)
            short_notional = sum(
                underlying_spot * quantity
                for side, kind, quantity, _, _, _ in normalized
                if side in {"SELL", "SHORT"}
                and kind in {"option", "equity", "future", "futures"}
            )
            exposure_component = short_notional * exposure_pct
            after_credit = max(0.0, span_component + exposure_component)
            estimated_required = max(premium_paid + cash_component, after_credit)
            basis = "APPROX_SCENARIO"
            warnings = ("Scenario margin is an estimate, not an exchange or broker requirement.",)

        provider_value: float | None = None
        if provider_margin is not None:
            raw_value = (
                provider_margin.get("final_margin")
                if isinstance(provider_margin, dict)
                else provider_margin
            )
            if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
                raise ValueError("provider_margin must contain a numeric final_margin")
            provider_value = float(raw_value)
            if not math.isfinite(provider_value) or provider_value < 0:
                raise ValueError("provider margin must be finite and non-negative")
            required = provider_value
            basis = "PROVIDER_CURRENT"
        else:
            required = estimated_required

        hedge_benefit = 0.0
        if len(legs) > 1 and parameters is not None:
            standalone_required = 0.0
            for index, leg in enumerate(legs):
                single = cls.estimate_margin(
                    [leg],
                    underlying=underlying,
                    effective_date=effective_date,
                    available_capital=0.0,
                    underlying_spot=underlying_spot,
                    margin_parameters=parameters,
                )
                standalone_required += single.required
            hedge_benefit = max(0.0, standalone_required - estimated_required)

        return MarginEstimate(
            required=round(required, 2),
            span_component=round(span_component, 2),
            exposure_component=round(exposure_component, 2),
            premium_component=round(premium_paid - premium_received, 2),
            hedge_benefit=round(hedge_benefit, 2),
            basis=basis,
            cash_component=round(cash_component, 2),
            warnings=warnings,
            available_capital=round(available_capital, 2),
            is_deployable=(
                required <= available_capital
                and not (basis == "PREMIUM_ONLY" and requires_scenario_parameters)
            ),
            estimated_required=round(estimated_required, 2),
            provider_difference=(
                round(provider_value - estimated_required, 2)
                if provider_value is not None
                else None
            ),
        )

    @classmethod
    def calculate_leg_margin(
        cls,
        *,
        leg_id: str,
        instrument_key: str,
        instrument_type: str,
        side: str,
        quantity: float,
        price: float,
        option_type: str | None = None,
        strike: float | None = None,
        underlying_spot: float | None = None,
        custom_margin_per_lot: float | None = None,
        custom_margin_pct: float | None = None,
        lots: int = 1,
        underlying_symbol: str = "",
    ) -> LegMarginDetail:
        """Compatibility adapter for a single leg; short derivatives need explicit assumptions."""
        normalized_side = side.upper()
        kind = instrument_type.lower()
        qty = abs(float(quantity))
        if not math.isfinite(qty) or qty <= 0 or not math.isfinite(price) or price < 0:
            raise ValueError("quantity must be positive and price must be non-negative")
        notional = (underlying_spot if underlying_spot is not None else price) * qty
        if kind == "option" and normalized_side in {"BUY", "LONG"}:
            required = price * qty
            margin_type = "PREMIUM_PAID"
        elif kind == "equity" and normalized_side in {"BUY", "LONG"}:
            required = price * qty
            margin_type = "EQUITY_CASH"
        else:
            if custom_margin_pct is not None:
                if custom_margin_pct < 0 or not math.isfinite(custom_margin_pct):
                    raise ValueError("custom_margin_pct must be finite and non-negative")
                required = notional * custom_margin_pct / 100.0
                margin_type = "CONFIGURED_PERCENT"
            elif custom_margin_per_lot is not None:
                if custom_margin_per_lot < 0 or not math.isfinite(custom_margin_per_lot):
                    raise ValueError("custom_margin_per_lot must be finite and non-negative")
                required = custom_margin_per_lot * lots
                margin_type = "CONFIGURED_PER_LOT"
            else:
                raise MarginParameterUnavailable(
                    "Single-leg short-derivative margin requires explicit verified parameters"
                )
        return LegMarginDetail(
            leg_id=leg_id,
            instrument_key=instrument_key,
            instrument_type=kind,
            side="BUY" if normalized_side in {"BUY", "LONG"} else "SELL",
            option_type=option_type,
            strike=strike,
            quantity=qty,
            price=price,
            notional=round(notional, 2),
            required_margin=round(required, 2),
            margin_type=margin_type,
            notes=f"Margin parameters supplied for {underlying_symbol or 'instrument'}",
        )

    @classmethod
    def calculate_multi_leg_margin(
        cls,
        legs: Sequence[dict[str, Any]],
        *,
        available_capital: float,
        underlying_spot: float | None = None,
        underlying_symbol: str = "",
        provider_margin: dict[str, Any] | None = None,
        margin_parameters: dict[str, Any] | None = None,
        effective_date: date | str | None = None,
        allow_premium_only: bool = False,
    ) -> MarginRequirement:
        """Legacy result adapter backed by the scenario estimator."""
        if not legs:
            return MarginRequirement(
                total_required_margin=0.0,
                total_premium_paid=0.0,
                total_premium_received=0.0,
                initial_margin=0.0,
                exposure_margin=0.0,
                spread_benefit_discount=0.0,
                available_capital=round(available_capital, 2),
                utilized_margin_pct=0.0,
                is_deployable=available_capital >= 0,
                status="ESTABLISHED",
            )
        if underlying_spot is None:
            raise ValueError("underlying_spot is required for margin estimation")
        if effective_date is None:
            raise ValueError("effective_date is required for margin estimation")
        estimate = cls.estimate_margin(
            legs,
            underlying=underlying_symbol,
            effective_date=effective_date,
            available_capital=available_capital,
            underlying_spot=underlying_spot,
            margin_parameters=margin_parameters,
            provider_margin=provider_margin,
            allow_premium_only=allow_premium_only,
        )
        premium_paid = sum(
            float(leg.get("price", leg.get("entry_price", 0)) or 0)
            * abs(float(leg.get("quantity", leg.get("qty", 1)) or 1))
            for leg in legs
            if str(leg.get("side", leg.get("action", "BUY"))).upper() in {"BUY", "LONG"}
            and str(leg.get("instrument_type", "option")).lower() == "option"
        )
        premium_received = sum(
            float(leg.get("price", leg.get("entry_price", 0)) or 0)
            * abs(float(leg.get("quantity", leg.get("qty", 1)) or 1))
            for leg in legs
            if str(leg.get("side", leg.get("action", "BUY"))).upper() in {"SELL", "SHORT"}
            and str(leg.get("instrument_type", "option")).lower() == "option"
        )
        deployable = estimate.is_deployable
        utilization = (
            estimate.required / available_capital * 100.0 if available_capital > 0 else 0.0
        )
        details = [
            LegMarginDetail(
                leg_id=str(leg.get("leg_id", f"leg_{index}")),
                instrument_key=str(leg.get("instrument_key", leg.get("leg_id", f"leg_{index}"))),
                instrument_type=str(leg.get("instrument_type", "option")).lower(),
                side="BUY" if str(leg.get("side", leg.get("action", "BUY"))).upper() in {"BUY", "LONG"} else "SELL",
                option_type=leg.get("option_type"),
                strike=leg.get("strike"),
                quantity=abs(float(leg.get("quantity", leg.get("qty", 1)) or 1)),
                price=float(leg.get("price", leg.get("entry_fill_price", leg.get("entry_price", 0))) or 0),
                notional=round(underlying_spot * abs(float(leg.get("quantity", leg.get("qty", 1)) or 1)), 2),
                required_margin=0.0,
                margin_type=estimate.basis,
                notes="Basket-level scenario allocation is not available per leg",
            )
            for index, leg in enumerate(legs)
        ]
        return MarginRequirement(
            total_required_margin=estimate.required,
            total_premium_paid=round(premium_paid, 2),
            total_premium_received=round(premium_received, 2),
            initial_margin=round(estimate.span_component, 2),
            exposure_margin=round(estimate.exposure_component, 2),
            spread_benefit_discount=estimate.hedge_benefit,
            available_capital=round(available_capital, 2),
            utilized_margin_pct=round(utilization, 2),
            is_deployable=deployable,
            status="ESTABLISHED" if deployable else "INSUFFICIENT_FUNDS",
            leg_details=details,
            rejection_reason=(
                None
                if deployable
                else f"Required margin {estimate.required:.2f} exceeds available capital {available_capital:.2f}"
            ),
        )
