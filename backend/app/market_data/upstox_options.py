"""Upstox option-chain access and analytics derived from exchange snapshots."""

from __future__ import annotations

from datetime import date, datetime, timezone
from math import isfinite
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from backend.app.core.config import settings

IST = ZoneInfo("Asia/Kolkata")
UPSTOX_BASE_URL = "https://api.upstox.com/v2"

UNDERLYING_KEYS = {
    "NIFTY": "NSE_INDEX|Nifty 50",
    "NIFTY 50": "NSE_INDEX|Nifty 50",
    "BANKNIFTY": "NSE_INDEX|Nifty Bank",
    "BANK NIFTY": "NSE_INDEX|Nifty Bank",
    "FINNIFTY": "NSE_INDEX|Nifty Fin Service",
    "MIDCPNIFTY": "NSE_INDEX|NIFTY MID SELECT",
    "SENSEX": "BSE_INDEX|SENSEX",
    "BSE SENSEX": "BSE_INDEX|SENSEX",
    "RELIANCE": "NSE_EQ|INE002A01018",
    "TCS": "NSE_EQ|INE467B01029",
    "INFY": "NSE_EQ|INE009A01021",
    "HDFCBANK": "NSE_EQ|INE040A01034",
    "ICICIBANK": "NSE_EQ|INE090A01021",
    "SBIN": "NSE_EQ|INE062A01020",
    "BHARTIARTL": "NSE_EQ|INE397D01024",
    "LT": "NSE_EQ|INE018A01030",
    "AXISBANK": "NSE_EQ|INE238A01034",
    "ITC": "NSE_EQ|INE154A01025",
    "^BSESN": "BSE_INDEX|SENSEX",
}


class UpstoxOptionsError(RuntimeError):
    """Raised when Upstox option data is missing or unusable."""


async def _get(path: str, params: dict[str, str]) -> dict[str, Any]:
    if not settings.UPSTOX_ACCESS_TOKEN:
        raise UpstoxOptionsError(
            "UPSTOX_ACCESS_TOKEN is not configured. Add a valid token to the backend .env file."
        )

    try:
        async with httpx.AsyncClient(
            base_url=UPSTOX_BASE_URL,
            timeout=20.0,
            headers={
                "Authorization": f"Bearer {settings.UPSTOX_ACCESS_TOKEN}",
                "Accept": "application/json",
            },
        ) as client:
            response = await client.get(path, params=params)
    except httpx.HTTPError as exc:
        raise UpstoxOptionsError("Could not connect to the Upstox market-data API.") from exc

    try:
        payload = response.json()
    except ValueError as exc:
        raise UpstoxOptionsError(
            f"Upstox returned a non-JSON response (HTTP {response.status_code})."
        ) from exc

    if response.status_code >= 400 or payload.get("status") != "success":
        detail = payload.get("errors") or payload.get("message") or payload.get("error")
        errors = detail if isinstance(detail, list) else []
        if any(
            isinstance(error, dict) and error.get("errorCode") == "UDAPI100050"
            for error in errors
        ):
            raise UpstoxOptionsError(
                "Upstox rejected the configured access token (UDAPI100050). It may be expired, "
                "revoked, malformed, or a refresh token. Generate a fresh Upstox access token, "
                "replace UPSTOX_ACCESS_TOKEN in the StockLab root .env file, and restart the backend. "
                "Do not share the token."
            )
        raise UpstoxOptionsError(f"Upstox option-data request failed: {detail or response.status_code}")
    return payload.get("data") or {}


async def get_option_contracts(symbol: str) -> list[dict[str, Any]]:
    key = UNDERLYING_KEYS.get(symbol.strip().upper())
    if not key:
        raise UpstoxOptionsError(f"Upstox option-chain data is not configured for {symbol}.")
    data = await _get("/option/contract", {"instrument_key": key})
    contracts = data if isinstance(data, list) else data.get("contracts", [])
    if not isinstance(contracts, list) or not contracts:
        raise UpstoxOptionsError(f"Upstox returned no active option contracts for {symbol}.")
    return [contract for contract in contracts if isinstance(contract, dict)]


async def get_option_expiries(symbol: str) -> list[str]:
    contracts = await get_option_contracts(symbol)
    expiries = sorted({
        str(contract["expiry"])
        for contract in contracts
        if contract.get("expiry")
    })
    if not expiries:
        raise UpstoxOptionsError(f"Upstox returned no active option expiries for {symbol}.")
    return expiries


async def get_option_chain_snapshot(
    symbol: str,
    expiry_date: str | None = None,
) -> tuple[list[dict[str, Any]], str]:
    key = UNDERLYING_KEYS.get(symbol.strip().upper())
    if not key:
        raise UpstoxOptionsError(f"Upstox option-chain data is not configured for {symbol}.")
    requested_expiry = expiry_date or "current_week"
    data = await _get(
        "/option/chain",
        {"instrument_key": key, "expiry_date": requested_expiry},
    )
    chain = data if isinstance(data, list) else data.get("option_chain", [])
    if not isinstance(chain, list) or not chain:
        raise UpstoxOptionsError(
            f"Upstox returned no option-chain rows for {symbol} ({requested_expiry})."
        )
    actual_expiry = next(
        (str(row["expiry"]) for row in chain if isinstance(row, dict) and row.get("expiry")),
        requested_expiry,
    )
    return chain, actual_expiry


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if isfinite(result) else None


def _side_values(side: Any) -> dict[str, Any]:
    side = side if isinstance(side, dict) else {}
    market = side.get("market_data") or {}
    greeks = side.get("option_greeks") or {}
    oi = _number(market.get("oi"))
    previous_oi = _number(market.get("prev_oi"))
    change = oi - previous_oi if oi is not None and previous_oi is not None else None
    change_pct = (
        change / previous_oi * 100
        if change is not None and previous_oi not in (None, 0)
        else None
    )
    return {
        "instrument_key": side.get("instrument_key"),
        "ltp": _number(market.get("ltp")),
        "close_price": _number(market.get("close_price")),
        "volume": _number(market.get("volume")) or 0.0,
        "oi": oi or 0.0,
        "previous_oi": previous_oi,
        "oi_change": change,
        "oi_change_pct": change_pct,
        "delta": _number(greeks.get("delta")),
        "gamma": _number(greeks.get("gamma")),
        "theta": _number(greeks.get("theta")),
        "vega": _number(greeks.get("vega")),
        "iv": _number(greeks.get("iv")),
    }


def build_option_chain_response(
    symbol: str,
    chain: list[dict[str, Any]],
    expiry_date: str,
    previous_spot_close: float | None = None,
    retrieved_at: datetime | None = None,
) -> dict[str, Any]:
    """Normalize Upstox rows and derive deterministic chain-level analytics."""
    rows = []
    for item in chain:
        strike = _number(item.get("strike_price"))
        if strike is None:
            continue
        call = _side_values(item.get("call_options"))
        put = _side_values(item.get("put_options"))
        rows.append({
            "strike": strike,
            "call": call,
            "put": put,
            "spot": _number(item.get("underlying_spot_price")),
        })
    rows.sort(key=lambda row: row["strike"])
    if not rows:
        raise UpstoxOptionsError("Upstox option-chain response contained no valid strike prices.")

    spot = next((row["spot"] for row in rows if row["spot"] is not None), None)
    if spot is None or spot <= 0:
        raise UpstoxOptionsError("Upstox option-chain response did not contain a valid underlying spot.")
    atm_row = min(rows, key=lambda row: abs(row["strike"] - spot))

    call_oi = sum(row["call"]["oi"] for row in rows)
    put_oi = sum(row["put"]["oi"] for row in rows)
    call_volume = sum(row["call"]["volume"] for row in rows)
    put_volume = sum(row["put"]["volume"] for row in rows)
    call_oi_change = (
        sum(row["call"]["oi_change"] for row in rows)
        if all(row["call"]["oi_change"] is not None for row in rows)
        else None
    )
    put_oi_change = (
        sum(row["put"]["oi_change"] for row in rows)
        if all(row["put"]["oi_change"] is not None for row in rows)
        else None
    )
    previous_call_oi = sum(row["call"]["previous_oi"] or 0 for row in rows)
    previous_put_oi = sum(row["put"]["previous_oi"] or 0 for row in rows)
    pcr = put_oi / call_oi if call_oi else None
    volume_pcr = put_volume / call_volume if call_volume else None

    pain_costs = {}
    for settlement in (row["strike"] for row in rows):
        pain_costs[settlement] = sum(
            max(settlement - row["strike"], 0) * row["call"]["oi"]
            + max(row["strike"] - settlement, 0) * row["put"]["oi"]
            for row in rows
        )
    max_pain = min(pain_costs, key=pain_costs.get) if pain_costs else None

    for row in rows:
        call, put = row["call"], row["put"]
        row["strike_pcr"] = put["oi"] / call["oi"] if call["oi"] else None
        row["is_atm"] = row is atm_row
        price_direction = (
            "up" if previous_spot_close is not None and spot > previous_spot_close
            else "down" if previous_spot_close is not None and spot < previous_spot_close
            else None
        )
        row["call_oi_interpretation"] = _oi_interpretation(price_direction, call["oi_change"])
        row["put_oi_interpretation"] = _oi_interpretation(price_direction, put["oi_change"])

    atm_call, atm_put = atm_row["call"], atm_row["put"]
    straddle_premium = (
        atm_call["ltp"] + atm_put["ltp"]
        if atm_call["ltp"] is not None and atm_put["ltp"] is not None
        else None
    )
    previous_straddle = (
        atm_call["close_price"] + atm_put["close_price"]
        if atm_call["close_price"] is not None and atm_put["close_price"] is not None
        else None
    )
    atm_iv_values = [value for value in (atm_call["iv"], atm_put["iv"]) if value is not None]
    atm_iv = sum(atm_iv_values) / len(atm_iv_values) if atm_iv_values else None
    atm_iv_skew = (
        atm_put["iv"] - atm_call["iv"]
        if atm_put["iv"] is not None and atm_call["iv"] is not None
        else None
    )
    call_25d = min(
        (row for row in rows if row["call"]["delta"] is not None),
        key=lambda row: abs(row["call"]["delta"] - 0.25),
        default=None,
    )
    put_25d = min(
        (row for row in rows if row["put"]["delta"] is not None),
        key=lambda row: abs(row["put"]["delta"] + 0.25),
        default=None,
    )
    risk_reversal_25d = (
        put_25d["put"]["iv"] - call_25d["call"]["iv"]
        if call_25d and put_25d
        and call_25d["call"]["iv"] is not None
        and put_25d["put"]["iv"] is not None
        else None
    )

    try:
        expiry_day = date.fromisoformat(expiry_date)
    except ValueError:
        expiry_day = None
    today = (retrieved_at or datetime.now(IST)).astimezone(IST).date()
    dte = max(0, (expiry_day - today).days) if expiry_day else None
    time_to_expiry_years = None
    if expiry_day:
        expiry_close = datetime.combine(expiry_day, datetime.min.time(), IST).replace(
            hour=15, minute=30
        )
        time_to_expiry_years = max(
            (expiry_close - (retrieved_at or datetime.now(IST)).astimezone(IST)).total_seconds(),
            0,
        ) / (365 * 24 * 60 * 60)
    expected_move = (
        spot * (atm_iv / 100) * time_to_expiry_years ** 0.5
        if atm_iv is not None and time_to_expiry_years is not None
        else None
    )

    call_oi_ranked = sorted(rows, key=lambda row: row["call"]["oi"], reverse=True)
    put_oi_ranked = sorted(rows, key=lambda row: row["put"]["oi"], reverse=True)
    top_call_share = (
        sum(row["call"]["oi"] for row in call_oi_ranked[:3]) / call_oi
        if call_oi else None
    )
    top_put_share = (
        sum(row["put"]["oi"] for row in put_oi_ranked[:3]) / put_oi
        if put_oi else None
    )

    normalized_strikes = []
    for row in rows:
        call, put = row["call"], row["put"]
        normalized_strikes.append({
            "strike": row["strike"],
            "is_atm": row["is_atm"],
            "strike_pcr": _rounded(row["strike_pcr"], 4),
            "call_instrument_key": call["instrument_key"],
            "call_ltp": _rounded(call["ltp"]),
            "call_close_price": _rounded(call["close_price"]),
            "call_delta": _rounded(call["delta"], 4),
            "call_gamma": _rounded(call["gamma"], 6),
            "call_theta": _rounded(call["theta"]),
            "call_vega": _rounded(call["vega"]),
            "call_iv": _rounded(call["iv"]),
            "call_oi": call["oi"],
            "call_oi_change": call["oi_change"],
            "call_oi_change_pct": _rounded(call["oi_change_pct"]),
            "call_volume": call["volume"],
            "call_oi_interpretation": row["call_oi_interpretation"],
            "put_instrument_key": put["instrument_key"],
            "put_ltp": _rounded(put["ltp"]),
            "put_close_price": _rounded(put["close_price"]),
            "put_delta": _rounded(put["delta"], 4),
            "put_gamma": _rounded(put["gamma"], 6),
            "put_theta": _rounded(put["theta"]),
            "put_vega": _rounded(put["vega"]),
            "put_iv": _rounded(put["iv"]),
            "put_oi": put["oi"],
            "put_oi_change": put["oi_change"],
            "put_oi_change_pct": _rounded(put["oi_change_pct"]),
            "put_volume": put["volume"],
            "put_oi_interpretation": row["put_oi_interpretation"],
        })

    timestamp = retrieved_at or datetime.now(timezone.utc)
    return {
        "symbol": symbol.strip().upper(),
        "spot_price": _rounded(spot),
        "previous_spot_close": _rounded(previous_spot_close),
        "atm_strike": atm_row["strike"],
        "expiry_date": expiry_day.isoformat() if expiry_day else expiry_date,
        "dte": dte,
        "pcr": _rounded(pcr, 4),
        "volume_pcr": _rounded(volume_pcr, 4),
        "atm_pcr": _rounded(atm_row["strike_pcr"], 4),
        "max_pain": max_pain,
        "total_call_oi_change": call_oi_change,
        "total_put_oi_change": put_oi_change,
        "total_call_oi_change_pct": _rounded(
            call_oi_change / previous_call_oi * 100
            if call_oi_change is not None and previous_call_oi
            else None
        ),
        "total_put_oi_change_pct": _rounded(
            put_oi_change / previous_put_oi * 100
            if put_oi_change is not None and previous_put_oi
            else None
        ),
        "oi_interpretation_status": (
            "available" if previous_spot_close is not None else "unavailable_previous_underlying_close"
        ),
        "highest_call_oi": call_oi_ranked[0]["strike"] if call_oi_ranked else None,
        "highest_put_oi": put_oi_ranked[0]["strike"] if put_oi_ranked else None,
        "top_three_call_oi_share_pct": _rounded(top_call_share * 100 if top_call_share is not None else None),
        "top_three_put_oi_share_pct": _rounded(top_put_share * 100 if top_put_share is not None else None),
        "total_call_oi": call_oi,
        "total_put_oi": put_oi,
        "total_call_vol": call_volume,
        "total_put_vol": put_volume,
        "atm_straddle_premium": _rounded(straddle_premium),
        "atm_straddle_change": _rounded(
            straddle_premium - previous_straddle
            if straddle_premium is not None and previous_straddle is not None
            else None
        ),
        "atm_iv": _rounded(atm_iv),
        "atm_iv_skew_put_minus_call": _rounded(atm_iv_skew),
        "risk_reversal_25d_put_minus_call": _rounded(risk_reversal_25d),
        "iv_smile": [
            {
                "strike": row["strike"],
                "call_iv": _rounded(row["call"]["iv"]),
                "put_iv": _rounded(row["put"]["iv"]),
            }
            for row in rows
        ],
        "iv_change": {"value": None, "status": "unsupported", "reason": "No stored prior IV snapshot is available."},
        "volatility_crush": {"status": "unsupported", "reason": "A prior IV observation is required."},
        "iv_expansion": {"status": "unsupported", "reason": "A prior IV observation is required."},
        "expected_move_1sigma": _rounded(expected_move),
        "iv_rank": {"value": None, "status": "unsupported", "reason": "Upstox supplies snapshot IV, not historical IV time series."},
        "iv_percentile": {"value": None, "status": "unsupported", "reason": "Historical IV observations are not stored yet."},
        "historical_volatility": {"value": None, "status": "unsupported", "reason": "Underlying historical return series is not included in this option-chain snapshot."},
        "iv_term_structure": {"status": "not_loaded", "reason": "Only the selected expiry was requested."},
        "portfolio_greeks": {"status": "not_configured", "reason": "No option positions were supplied for aggregation."},
        "strikes": normalized_strikes,
        "data_provenance": {
            "provider": "Upstox",
            "source_type": "live_option_chain_snapshot",
            "retrieved_at": timestamp.isoformat(),
            "is_approximation": False,
            "oi_change_convention": "current OI minus Upstox previous OI",
            "straddle_change_convention": "current ATM call+put LTP minus reported close_price sum",
            "expected_move_convention": "spot × ATM IV × sqrt(calendar DTE / 365), one standard deviation",
            "oi_interpretation_convention": "conventional labels using underlying versus prior close and each option's OI change; not participant identity",
        },
    }


def _rounded(value: float | None, digits: int = 2) -> float | None:
    return round(value, digits) if value is not None and isfinite(value) else None


def _oi_interpretation(price_direction: str | None, oi_change: float | None) -> str | None:
    if price_direction is None or oi_change is None or oi_change == 0:
        return None
    if price_direction == "up":
        return "long_buildup" if oi_change > 0 else "short_covering"
    return "short_buildup" if oi_change > 0 else "long_unwinding"


async def get_underlying_previous_close(symbol: str) -> float | None:
    key = UNDERLYING_KEYS.get(symbol.strip().upper())
    if not key:
        return None
    try:
        data = await _get("/market-quote/quotes", {"instrument_key": key})
    except UpstoxOptionsError:
        return None
    quote_data = data if isinstance(data, dict) else {}
    entry = next((item for item in quote_data.values() if isinstance(item, dict)), {})
    ohlc = entry.get("ohlc") or {}
    return _number(ohlc.get("close"))
