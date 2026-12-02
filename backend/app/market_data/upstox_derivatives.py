"""Historical derivative contracts and candles from the Upstox API."""

from __future__ import annotations

import asyncio
import email.utils
import gzip
import hashlib
import json
import math
import re
import sys
from collections import OrderedDict
from copy import deepcopy
from datetime import date, datetime, timedelta
from typing import Any, Awaitable, Callable
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
import numpy as np
import pandas as pd

from backend.app.core.config import settings
from backend.app.market_data.candle_archives import (
    CandleArchiveError,
    CandleArchiveFrameCache,
    load_candle_archive,
)
from backend.app.market_data.upstox_history import CandleFrameCache

IST = ZoneInfo("Asia/Kolkata")
UPSTOX_BASE_URL = "https://api.upstox.com/v2"

UNDERLYING_KEYS = {
    "NIFTY 50": "NSE_INDEX|Nifty 50",
    "NIFTY": "NSE_INDEX|Nifty 50",
    "^NSEI": "NSE_INDEX|Nifty 50",
    "BANKNIFTY": "NSE_INDEX|Nifty Bank",
    "BANK NIFTY": "NSE_INDEX|Nifty Bank",
    "^NSEBANK": "NSE_INDEX|Nifty Bank",
    "FINNIFTY": "NSE_INDEX|Nifty Fin Service",
    "FIN NIFTY": "NSE_INDEX|Nifty Fin Service",
    "MIDCPNIFTY": "NSE_INDEX|NIFTY MID SELECT",
    "SENSEX": "BSE_INDEX|SENSEX",
    "BSE SENSEX": "BSE_INDEX|SENSEX",
    "^BSESN": "BSE_INDEX|SENSEX",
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
}
INDEX_SYMBOLS = {
    symbol for symbol, instrument_key in UNDERLYING_KEYS.items()
    if instrument_key.startswith(("NSE_INDEX|", "BSE_INDEX|"))
}


def sessions_without_positive_volume(frame: pd.DataFrame) -> list[date]:
    if not isinstance(frame.index, pd.DatetimeIndex):
        return []
    volume = pd.to_numeric(
        frame.get("volume", pd.Series(np.nan, index=frame.index)),
        errors="coerce",
    )
    missing_sessions = []
    for session_date in sorted(set(frame.index.date)):
        session_volume = volume.loc[frame.index.date == session_date]
        if not session_volume.gt(0).any():
            missing_sessions.append(session_date)
    return missing_sessions


TIMEFRAME_RULES = {
    "1m": "1min",
    "3m": "3min",
    "5m": "5min",
    "10m": "10min",
    "15m": "15min",
    "30m": "30min",
    "1h": "60min",
    "1d": "1D",
}
UPSTOX_CANDLE_INTERVALS = {
    "1m": "1minute",
    "3m": "1minute",
    "5m": "1minute",
    "10m": "1minute",
    "15m": "1minute",
    "30m": "30minute",
    "1h": "30minute",
    "1d": "day",
}
_LIVE_FUTURES_CANDLE_CACHE = CandleFrameCache()


def attach_index_futures_candles(
    index_frame: pd.DataFrame,
    futures_frame: pd.DataFrame | None,
) -> pd.DataFrame:
    """Keep spot bars intact while exposing futures OHLCV for volume indicators."""
    result = index_frame.copy(deep=True)
    result.attrs = index_frame.attrs.copy()
    result.attrs["vwap_requires_futures"] = True
    result["indicator_volume"] = np.nan
    result["indicator_volume_available"] = False
    result.attrs["indicator_volume_source"] = "Index futures OHLCV unavailable"
    result.attrs["vwap_source"] = "unavailable"
    result.attrs["indicator_volume_missing_bars"] = len(result)
    if futures_frame is None:
        return result

    required = {"open", "high", "low", "close", "volume"}
    if not required.issubset(futures_frame.columns):
        raise HistoricalMarketDataError(
            "Aligned Upstox futures candles are missing OHLCV fields."
        )
    aligned = futures_frame.reindex(result.index)
    for column in required:
        result[f"futures_{column}"] = pd.to_numeric(
            aligned[column], errors="coerce"
        )
    result["indicator_volume"] = result["futures_volume"]
    volume_available = result["futures_volume"].gt(0) & result[
        ["futures_open", "futures_high", "futures_low", "futures_close"]
    ].notna().all(axis=1)
    session_keys = pd.Series(result.index.date, index=result.index)
    session_available = volume_available.groupby(session_keys).transform("all")
    result["indicator_volume_available"] = session_available.astype(bool)
    result.attrs["indicator_volume_missing_bars"] = int(
        (~result["indicator_volume_available"]).sum()
    )
    source = "Upstox nearest monthly index futures OHLCV"
    if not result["indicator_volume_available"].any():
        source = "Index futures OHLCV unavailable"
    elif result.attrs["indicator_volume_missing_bars"]:
        source = f"{source} (partial)"
    result.attrs["indicator_volume_source"] = source
    result.attrs["vwap_source"] = source
    return result


class HistoricalMarketDataError(RuntimeError):
    """Raised when actual Upstox derivative prices cannot be used."""


class UpstoxDerivativesData:
    resolver_version = "3"
    snapshot_schema_version = 1
    MAX_EXPIRY_DAYS = {
        "current week": 14,
        "next week": 21,
        "monthly": 45,
        "next month": 90,
    }
    _shared_expiry_cache: dict[tuple[str, date, date], list[date]] = {}
    _shared_contract_cache: dict[tuple[str, str, date], list[dict[str, Any]]] = {}
    _shared_contract_source_cache: dict[tuple[str, str, date], str] = {}
    _shared_price_cache: dict[
        tuple[str, str, date, date, date], pd.Series
    ] = {}
    _shared_raw_candle_cache: dict[
        tuple[str, str, date, date, bool], pd.DataFrame
    ] = {}

    def __init__(
        self,
        access_token: str,
        symbol: str,
        from_date: str,
        to_date: str,
        timeframe: str,
        client: httpx.AsyncClient | None = None,
        metadata_snapshot: dict[str, Any] | None = None,
        strategy_schema_version: int = 1,
        candle_archives: list[dict[str, Any]] | None = None,
        archive_cache: CandleArchiveFrameCache | None = None,
        underlying_candles: pd.DataFrame | None = None,
        allow_synthetic_option_pricing: bool = False,
    ):
        if not access_token and (
            metadata_snapshot is None or candle_archives is None
        ):
            raise HistoricalMarketDataError(
                "UPSTOX_ACCESS_TOKEN is not configured. Set it in StockLab's backend .env file."
            )
        if candle_archives is not None and (
            not isinstance(candle_archives, list)
            or not all(isinstance(item, dict) for item in candle_archives)
        ):
            raise HistoricalMarketDataError("Stored candle archive references are malformed.")
        self.symbol = symbol.strip().upper()
        self.access_token = access_token
        self.underlying_key = UNDERLYING_KEYS.get(self.symbol)
        if not self.underlying_key:
            raise HistoricalMarketDataError(
                f"Upstox historical derivative replay is not configured for {symbol}."
            )
        if timeframe not in TIMEFRAME_RULES:
            raise HistoricalMarketDataError(
                f"Unsupported backtest timeframe for historical contracts: {timeframe}."
            )

        self.from_date = date.fromisoformat(from_date)
        self.to_date = date.fromisoformat(to_date)
        self.timeframe = timeframe
        self.rule = TIMEFRAME_RULES[timeframe]
        self.strategy_schema_version = int(strategy_schema_version)
        self._client = client or httpx.AsyncClient(
            base_url=UPSTOX_BASE_URL,
            timeout=30.0,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        )
        self._owns_client = client is None
        self._expiry_dates: list[date] | None = None
        self._contracts: dict[tuple[str, date], list[dict[str, Any]]] = {}
        self._contract_sources: dict[tuple[str, date], str] = {}
        self._active_future_contracts: list[dict[str, Any]] | None = None
        self._prices: dict[str, pd.Series] = {}
        self._price_at_cache: OrderedDict[
            tuple[str, pd.Timestamp], tuple[float, int]
        ] = OrderedDict()
        self._price_at_cache_max_bytes = (
            settings.OPTIMIZATION_PRICE_LOOKUP_CACHE_MB * 1024 * 1024
            if candle_archives is not None
            else 0
        )
        self._price_at_cache_bytes = 0
        self._price_at_cache_hits = 0
        self._price_at_cache_misses = 0
        self._ohlc_prices: dict[str, pd.DataFrame] = {}
        self._first_needed_dates: dict[str, date] = {}
        self._raw_candle_frames: dict[
            tuple[str, date, date, bool], pd.DataFrame
        ] = {}
        self._contract_expiries: dict[str, date] = {}
        self._contract_specs: dict[str, dict[str, Any]] = {}
        self.allow_synthetic_option_pricing = allow_synthetic_option_pricing
        self._underlying_candles = None
        if underlying_candles is not None:
            underlying_frame = underlying_candles.copy(deep=True)
            underlying_frame.index = pd.to_datetime(
                underlying_frame.index, errors="coerce"
            )
            underlying_frame = underlying_frame.loc[~underlying_frame.index.isna()]
            if underlying_frame.index.tz is None:
                underlying_frame.index = underlying_frame.index.tz_localize(IST)
            else:
                underlying_frame.index = underlying_frame.index.tz_convert(IST)
            self._underlying_candles = underlying_frame.sort_index()
        if self.allow_synthetic_option_pricing and (
            self._underlying_candles is None
            or not {"open", "high", "low", "close"}.issubset(
                self._underlying_candles.columns
            )
        ):
            raise HistoricalMarketDataError(
                "Synthetic option pricing requires underlying OHLC candles."
            )
        self._synthetic_price_lookups: set[tuple[str, pd.Timestamp]] = set()
        self._no_option_candle_history: set[str] = set()
        self._candle_archives = deepcopy(candle_archives)
        self._archive_cache = archive_cache or (
            CandleArchiveFrameCache(
                max_memory_bytes=(
                    settings.OPTIMIZATION_MEMORY_CAP_MB
                    * 1024
                    * 1024
                    // 4
                )
            )
            if candle_archives is not None
            else None
        )
        self._metadata_snapshot = deepcopy(metadata_snapshot)
        self._snapshot_contracts: dict[str, list[dict[str, Any]]] = {}
        self._snapshot_instrument_master: list[dict[str, Any]] = []
        self._snapshot_expiries: list[date] = []
        self._instrument_master_snapshot: list[dict[str, Any]] = []
        self._snapshot_sources: dict[str, str] = {}
        self._expiry_source = "Upstox /expired-instruments/expiries and /option/contract"
        self.enable_current_margin_quote = True
        self._request_retry_attempts = 0
        self._request_retry_backoff_seconds = 1.0
        self._request_retry_max_seconds = 30.0
        self._candle_chunk_loader: (
            Callable[[str, str, date, date], Awaitable[list[list[Any]] | None]] | None
        ) = None
        self._candle_chunk_saver: (
            Callable[
                [str, str, date, date, list[list[Any]], str | None],
                Awaitable[None],
            ]
            | None
        ) = None
        if self._metadata_snapshot is not None:
            if self._metadata_snapshot.get("snapshot_schema_version") != self.snapshot_schema_version:
                raise HistoricalMarketDataError(
                    "The stored market-metadata snapshot schema is not supported."
                )
            if self._metadata_snapshot.get("resolver_version") != self.resolver_version:
                raise HistoricalMarketDataError(
                    "The stored market-metadata snapshot uses a different resolver version; "
                    "no current metadata was substituted."
                )
            if (
                self._metadata_snapshot.get("symbol") != self.symbol
                or self._metadata_snapshot.get("underlying_key") != self.underlying_key
            ):
                raise HistoricalMarketDataError(
                    "The stored market-metadata snapshot belongs to a different instrument."
                )
            expiry_values = self._metadata_snapshot.get("expiries")
            contracts = self._metadata_snapshot.get("contracts")
            instrument_master = self._metadata_snapshot.get("instrument_master")
            if not isinstance(expiry_values, list) or not isinstance(contracts, dict):
                raise HistoricalMarketDataError(
                    "The stored market-metadata snapshot is incomplete."
                )
            try:
                self._snapshot_expiries = sorted({
                    date.fromisoformat(str(value)) for value in expiry_values
                })
            except ValueError as exc:
                raise HistoricalMarketDataError(
                    "The stored market-metadata snapshot contains an invalid expiry."
                ) from exc
            for key, rows in contracts.items():
                if not isinstance(key, str) or not isinstance(rows, list) or not all(
                    isinstance(row, dict) for row in rows
                ):
                    raise HistoricalMarketDataError(
                        "The stored market-metadata snapshot contains malformed contracts."
                    )
                self._snapshot_contracts[key] = [deepcopy(row) for row in rows]
            if instrument_master is not None:
                if not isinstance(instrument_master, list) or not all(
                    isinstance(row, dict) for row in instrument_master
                ):
                    raise HistoricalMarketDataError(
                        "The stored market-metadata snapshot contains malformed instrument-master data."
                    )
                self._snapshot_instrument_master = [
                    deepcopy(row) for row in instrument_master
                ]
            sources = self._metadata_snapshot.get("contract_sources", {})
            if isinstance(sources, dict):
                self._snapshot_sources = {
                    str(key): str(value) for key, value in sources.items()
                }
            self._expiry_source = str(
                self._metadata_snapshot.get("expiry_source", "stored market-metadata snapshot")
            )

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def quote_current_basket_margin(
        self,
        legs: list[dict[str, Any]],
        *,
        product: str = "I",
    ) -> dict[str, Any]:
        """Quote current Upstox basket margin; this is not historical margin."""
        from backend.app.market_data.upstox_charges import (
            UpstoxChargesClient,
            UpstoxChargesError,
        )

        instruments = []
        for index, leg in enumerate(legs):
            instrument_key = str(leg.get("instrument_key") or "")
            lot_size = int(leg.get("lot_size") or 0)
            quantity = int(leg.get("qty") or 0)
            if len(instrument_key.split("|")) >= 3:
                return {
                    "status": "unavailable",
                    "source": "upstox_api",
                    "historical": False,
                    "reason": (
                        "Upstox's current margin endpoint does not accept the "
                        "expiry-qualified key for this historical contract and does "
                        "not provide historical margin. The trade's historical margin "
                        "is unavailable."
                    ),
                }
            if not instrument_key or quantity <= 0 or lot_size <= 0:
                return {
                    "status": "unavailable",
                    "source": "upstox_api",
                    "historical": False,
                    "reason": f"Leg {index + 1} is missing contract, quantity, or lot-size data.",
                }
            instruments.append({
                "instrument_key": instrument_key,
                "quantity": quantity,
                "lot_size": lot_size,
                "product": product,
                "transaction_type": str(leg.get("action") or "").upper(),
                "price": float(leg.get("entry_market_price") or leg.get("entry_premium") or 0),
            })

        if not instruments:
            return {
                "status": "unavailable",
                "source": "upstox_api",
                "historical": False,
                "reason": "The strategy position has no resolved contracts.",
            }

        client = None
        try:
            client = UpstoxChargesClient(self.access_token)
            quote = await client.calculate_margin(instruments)
            return {
                **quote,
                "status": "current_provider_quote",
                "historical": False,
                "note": (
                    "Upstox returned a current margin quote for this basket. "
                    "It is not the margin requirement as of the historical trade date."
                ),
            }
        except UpstoxChargesError as exc:
            message = str(exc)
            if "UDAPI1098" in message or "instrument_token has an invalid format" in message:
                message = (
                    "Upstox rejected the contract key format (UDAPI1098). Its current "
                    "margin endpoint does not provide historical margin for expired "
                    "contracts."
                )
            return {
                "status": "unavailable",
                "source": "upstox_api",
                "historical": False,
                "reason": message,
            }
        finally:
            if client is not None:
                await client.close()

    async def _get(self, path: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        response = None
        for attempt in range(self._request_retry_attempts + 1):
            try:
                response = await self._client.get(path, params=params)
            except httpx.HTTPError as exc:
                if attempt >= self._request_retry_attempts:
                    raise HistoricalMarketDataError(
                        f"Could not connect to Upstox historical derivatives API: {exc}."
                    ) from exc
                await asyncio.sleep(self._retry_delay(None, attempt))
                continue
            if (
                response.status_code == 429
                or 500 <= response.status_code < 600
            ) and attempt < self._request_retry_attempts:
                await asyncio.sleep(self._retry_delay(response, attempt))
                continue
            break
        if response is None:
            raise HistoricalMarketDataError(
                "Upstox historical derivatives API returned no response."
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise HistoricalMarketDataError(
                f"Upstox returned a non-JSON response (HTTP {response.status_code})."
            ) from exc

        if response.status_code >= 400 or payload.get("status") != "success":
            error = payload.get("errors") or payload.get("message") or payload.get("error")
            error_text = str(error or f"HTTP {response.status_code}")
            if "UDAPI1149" in error_text or "Plus plan" in error_text:
                error_text = (
                    "Upstox requires an Upstox Plus subscription for expired contract/candle "
                    "history (UDAPI1149). No simulated prices were substituted."
                )
            raise HistoricalMarketDataError(f"Upstox historical data request failed: {error_text}")
        return payload.get("data") or {}

    def _retry_delay(
        self,
        response: httpx.Response | None,
        attempt: int,
    ) -> float:
        retry_after = response.headers.get("Retry-After") if response is not None else None
        if retry_after:
            try:
                return min(
                    self._request_retry_max_seconds,
                    max(0.0, float(retry_after)),
                )
            except ValueError:
                try:
                    retry_at = email.utils.parsedate_to_datetime(retry_after)
                    seconds = (
                        retry_at - datetime.now(retry_at.tzinfo)
                    ).total_seconds()
                    return min(self._request_retry_max_seconds, max(0.0, seconds))
                except (TypeError, ValueError, OverflowError):
                    pass
        return min(
            self._request_retry_max_seconds,
            self._request_retry_backoff_seconds * (2 ** attempt),
        )

    async def _expiries(self) -> list[date]:
        if self._metadata_snapshot is not None:
            if not self._snapshot_expiries:
                raise HistoricalMarketDataError(
                    "The stored market-metadata snapshot has no listed expiries."
                )
            return list(self._snapshot_expiries)
        if self._expiry_dates is None:
            shared_key = (self.symbol, self.from_date, self.to_date)
            cached = self._shared_expiry_cache.get(shared_key)
            if cached is not None:
                self._expiry_dates = list(cached)
                return self._expiry_dates
            expired_data = await self._get(
                "/expired-instruments/expiries",
                params={"instrument_key": self.underlying_key},
            )
            expired_values = (
                expired_data
                if isinstance(expired_data, list)
                else expired_data.get("expiries", [])
            )
            active_data = await self._get(
                "/option/contract",
                params={"instrument_key": self.underlying_key},
            )
            active_contracts = (
                active_data
                if isinstance(active_data, list)
                else active_data.get("contracts", [])
            )
            values = list(expired_values) + [
                contract["expiry"]
                for contract in active_contracts
                if contract.get("expiry")
            ]
            try:
                self._expiry_dates = sorted({
                    date.fromisoformat(str(value))
                    for value in values
                })
            except ValueError as exc:
                raise HistoricalMarketDataError("Upstox returned an invalid expiry date.") from exc
            self._shared_expiry_cache[shared_key] = list(self._expiry_dates)
        return self._expiry_dates

    @staticmethod
    def _select_expiry(expiries: list[date], trade_date: date, selection: str) -> date:
        if not expiries:
            raise HistoricalMarketDataError("Upstox returned no expiry dates for this instrument.")
        if trade_date > expiries[-1]:
            raise HistoricalMarketDataError(
                f"Upstox returned expiries only through {expiries[-1]}; "
                f"the requested trade date {trade_date} is later than the available API data. "
                "No expiry was inferred or estimated."
            )

        available = [expiry for expiry in expiries if expiry >= trade_date]
        if not available:
            raise HistoricalMarketDataError(
                f"Upstox returned no expiry on or after backtest date {trade_date}. "
                "No expiry was inferred or estimated."
            )

        selection = str(selection or "Current Week").strip().lower()
        if selection == "current month":
            selection = "monthly"
        elif selection == "next monthly":
            selection = "next month"
        if selection == "next week":
            if len(available) < 2:
                raise HistoricalMarketDataError(
                    f"No next-week contract is available for {trade_date}."
                )
            expiry = available[1]
        else:
            expiry = available[0]
        max_days = UpstoxDerivativesData.MAX_EXPIRY_DAYS.get(selection, 14)
        if (expiry - trade_date).days > max_days:
            raise HistoricalMarketDataError(
                f"Upstox has no eligible {selection} expiry for {trade_date}; its nearest "
                f"listed expiry is {expiry}, "
                f"{(expiry - trade_date).days} days away. The API did not return an "
                "eligible contract near the requested trade date. Select Current Month "
                "when this symbol has no weekly expiry; StockLab will not substitute a "
                "different contract or estimate an expiry."
            )
        return expiry

    @staticmethod
    def _parse_expiry_selection(selection: Any) -> tuple[str, date | None]:
        value = str(selection or "Current Week").strip()
        if value.upper() == "EXACT_EXPIRY":
            raise HistoricalMarketDataError(
                "EXACT_EXPIRY requires a date in YYYY-MM-DD format."
            )
        if value.upper().startswith("EXACT_EXPIRY:"):
            date_text = value.split(":", 1)[1]
            try:
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_text):
                    raise ValueError("date must use YYYY-MM-DD format")
                return "exact_expiry", date.fromisoformat(date_text)
            except ValueError as exc:
                raise HistoricalMarketDataError(
                    "EXACT_EXPIRY must include a valid YYYY-MM-DD date."
                ) from exc

        normalized = value.replace("_", " ").strip().lower()
        aliases = {
            "nearest expiry": "nearest_expiry",
            "nearest": "nearest_expiry",
            "current week": "current_week",
            "next week": "next_week",
            "monthly": "monthly",
            "current month": "monthly",
            "next month": "next_month",
            "next monthly": "next_month",
        }
        selection_key = aliases.get(normalized)
        if selection_key is None:
            raise HistoricalMarketDataError(
                f"Unsupported expiry selection '{value}'. Choose Nearest Expiry, "
                "Current Week, Next Week, Monthly, Next Month, or EXACT_EXPIRY:YYYY-MM-DD."
            )
        return selection_key, None

    @staticmethod
    def _metadata_expiry(value: Any) -> date:
        if isinstance(value, date) and not isinstance(value, datetime):
            return value
        if isinstance(value, (int, float)):
            try:
                return datetime.fromtimestamp(float(value) / 1000, tz=IST).date()
            except (OverflowError, OSError, TypeError, ValueError) as exc:
                raise HistoricalMarketDataError(
                    "Upstox returned an invalid option-contract expiry timestamp."
                ) from exc
        try:
            return date.fromisoformat(str(value))
        except (TypeError, ValueError) as exc:
            raise HistoricalMarketDataError(
                "Upstox returned a missing or invalid option-contract expiry."
            ) from exc

    def _validated_option_contracts(
        self,
        expiry: date,
        contracts: Any,
        *,
        require_weekly_flag: bool,
    ) -> list[dict[str, Any]]:
        if not isinstance(contracts, list) or not contracts:
            raise HistoricalMarketDataError(
                f"Upstox has no option-contract metadata for listed expiry {expiry}."
            )

        validated: list[dict[str, Any]] = []
        seen_keys: dict[str, tuple[Any, ...]] = {}
        seen_strikes: dict[tuple[str, float], str] = {}
        for index, contract in enumerate(contracts):
            if not isinstance(contract, dict):
                raise HistoricalMarketDataError(
                    f"Upstox returned malformed contract metadata at expiry {expiry} "
                    f"(row {index + 1})."
                )
            if not contract.get("expiry"):
                raise HistoricalMarketDataError(
                    f"Upstox omitted expiry metadata for a contract at {expiry}."
                )
            if self._metadata_expiry(contract["expiry"]) != expiry:
                raise HistoricalMarketDataError(
                    f"Upstox returned a contract whose expiry conflicts with requested "
                    f"expiry {expiry}."
                )
            underlying_key = str(contract.get("underlying_key") or "")
            if underlying_key != self.underlying_key:
                raise HistoricalMarketDataError(
                    f"Upstox returned a contract with missing or conflicting underlying "
                    f"metadata for expiry {expiry}."
                )
            instrument_key = str(contract.get("instrument_key") or "")
            option_type = str(contract.get("instrument_type") or "").upper()
            try:
                strike = float(contract["strike_price"])
                lot_size = int(contract["lot_size"])
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                raise HistoricalMarketDataError(
                    f"Upstox returned incomplete strike or lot-size metadata for expiry {expiry}."
                ) from exc
            if (
                not instrument_key
                or option_type not in {"CE", "PE"}
                or not math.isfinite(strike)
                or lot_size <= 0
            ):
                raise HistoricalMarketDataError(
                    f"Upstox returned invalid option-contract metadata for expiry {expiry}."
                )
            weekly = contract.get("weekly")
            if require_weekly_flag and type(weekly) is not bool:
                raise HistoricalMarketDataError(
                    f"Upstox returned missing or invalid weekly metadata for expiry {expiry}."
                )
            if weekly is not None and type(weekly) is not bool:
                raise HistoricalMarketDataError(
                    f"Upstox returned invalid weekly metadata for expiry {expiry}."
                )

            signature = (
                expiry.isoformat(),
                underlying_key,
                option_type,
                strike,
                lot_size,
                weekly,
            )
            prior_signature = seen_keys.get(instrument_key)
            if prior_signature is not None:
                if prior_signature != signature:
                    raise HistoricalMarketDataError(
                        f"Upstox returned conflicting duplicate contract metadata for "
                        f"{instrument_key}."
                    )
                continue
            identity = (option_type, strike)
            prior_key = seen_strikes.get(identity)
            if prior_key is not None and prior_key != instrument_key:
                raise HistoricalMarketDataError(
                    f"Upstox returned ambiguous duplicate {option_type} contracts at "
                    f"strike {strike:g} for expiry {expiry}."
                )
            seen_keys[instrument_key] = signature
            seen_strikes[identity] = instrument_key
            validated.append(contract)
        return validated

    @staticmethod
    def _contract_snapshot_hash(contracts: list[dict[str, Any]]) -> str:
        snapshot = sorted(
            (dict(contract) for contract in contracts),
            key=lambda item: (
                str(item.get("instrument_key") or ""),
                str(item.get("instrument_type") or ""),
                str(item.get("strike_price") or ""),
            ),
        )
        encoded = json.dumps(
            snapshot,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    async def _select_option_expiry(
        self,
        selection: Any,
        trade_date: date,
        expiries: list[date] | None = None,
    ) -> tuple[date, list[dict[str, Any]], str]:
        selection_key, exact_expiry = self._parse_expiry_selection(selection)
        source_expiries = expiries if expiries is not None else await self._expiries()
        listed_expiries = sorted(set(source_expiries))
        available = [expiry for expiry in listed_expiries if expiry >= trade_date]
        if not available:
            raise HistoricalMarketDataError(
                f"Upstox returned no listed option expiry on or after historical "
                f"entry date {trade_date}."
            )

        if selection_key == "exact_expiry":
            if exact_expiry is None or exact_expiry < trade_date:
                raise HistoricalMarketDataError(
                    f"Exact expiry {exact_expiry} is before historical entry date {trade_date}."
                )
            if exact_expiry not in listed_expiries:
                raise HistoricalMarketDataError(
                    f"Exact expiry {exact_expiry} is not listed in Upstox contract metadata."
                )
            selected = exact_expiry
            contracts = self._validated_option_contracts(
                selected,
                await self._contract_list("option", selected),
                require_weekly_flag=False,
            )
            return selected, contracts, f"exact provider-listed expiry {selected}"

        if selection_key == "nearest_expiry":
            selected = available[0]
            contracts = self._validated_option_contracts(
                selected,
                await self._contract_list("option", selected),
                require_weekly_flag=False,
            )
            return (
                selected,
                contracts,
                f"nearest provider-listed expiry on or after historical entry date {trade_date}",
            )

        requested_weekly = selection_key in {"current_week", "next_week"}
        max_days = self.MAX_EXPIRY_DAYS[
            "current week" if selection_key == "current_week"
            else "next week" if selection_key == "next_week"
            else "monthly" if selection_key == "monthly"
            else "next month"
        ]
        required_index = 1 if selection_key in {"next_week", "next_month"} else 0
        matching: list[tuple[date, list[dict[str, Any]]]] = []
        for expiry in available:
            if (expiry - trade_date).days > max_days:
                break
            contracts = self._validated_option_contracts(
                expiry,
                await self._contract_list("option", expiry),
                require_weekly_flag=True,
            )
            weekly_flags = {contract["weekly"] for contract in contracts}
            if len(weekly_flags) != 1:
                raise HistoricalMarketDataError(
                    f"Upstox returned conflicting weekly/monthly classifications for "
                    f"expiry {expiry}."
                )
            is_weekly = next(iter(weekly_flags))
            if is_weekly == requested_weekly:
                matching.append((expiry, contracts))
                if len(matching) > required_index:
                    selected, selected_contracts = matching[required_index]
                    return (
                        selected,
                        selected_contracts,
                        f"{'weekly' if requested_weekly else 'monthly'} provider classification; "
                        f"selection {selection_key}",
                    )
        raise HistoricalMarketDataError(
            f"Upstox returned no eligible {selection_key.replace('_', ' ')} option expiry "
            f"on or after {trade_date} within {max_days} days."
        )

    async def _select_monthly_expiry(
        self,
        expiries: list[date],
        trade_date: date,
        *,
        next_month: bool = False,
    ) -> tuple[date, list[dict[str, Any]]]:
        available = [expiry for expiry in expiries if expiry >= trade_date]
        if not available:
            self._select_expiry(expiries, trade_date, "Current Week")
        monthly_options: list[tuple[date, list[dict[str, Any]]]] = []
        max_days = (
            self.MAX_EXPIRY_DAYS["next month"]
            if next_month
            else self.MAX_EXPIRY_DAYS["monthly"]
        )
        for expiry in available:
            if (expiry - trade_date).days > max_days:
                break
            contracts = await self._contract_list("option", expiry)
            monthly_contracts = [
                contract
                for contract in contracts
                if contract.get("weekly") is False
            ]
            if monthly_contracts:
                monthly_options.append((expiry, contracts))
                if len(monthly_options) == (2 if next_month else 1):
                    return monthly_options[-1]
        raise HistoricalMarketDataError(
            f"Upstox returned fewer than {2 if next_month else 1} eligible "
            f"{'monthly' if not next_month else 'next-month'} option contract(s) within "
            f"{max_days} days of {trade_date}. "
            "Monthly expiry was not inferred from weekdays or calendar dates."
        )

    async def _select_weekly_expiry(
        self,
        expiries: list[date],
        trade_date: date,
        *,
        next_week: bool = False,
    ) -> tuple[date, list[dict[str, Any]]]:
        needed = 2 if next_week else 1
        weekly_options: list[tuple[date, list[dict[str, Any]]]] = []
        for expiry in (item for item in expiries if item >= trade_date):
            if (expiry - trade_date).days > self.MAX_EXPIRY_DAYS["next week"]:
                break
            contracts = await self._contract_list("option", expiry)
            if any(contract.get("weekly") is True for contract in contracts):
                weekly_options.append((expiry, contracts))
                if len(weekly_options) == needed:
                    return weekly_options[-1]
        requested = "next weekly" if next_week else "current weekly"
        raise HistoricalMarketDataError(
            f"Upstox returned no eligible {requested} option expiry for {trade_date}. "
            "Choose Monthly if this underlying has monthly contracts instead."
        )

    async def available_expiry_choices(
        self,
        trade_date: date,
        segment: str = "Option",
    ) -> list[str]:
        """Return expiry selections supported by provider-listed contracts."""
        expiries = sorted(item for item in await self._expiries() if item >= trade_date)
        is_option = str(segment).lower() == "option"
        kind = "option" if is_option else "future"
        found_weekly: list[date] = []
        found_monthly: list[date] = []
        for expiry in expiries:
            if (expiry - trade_date).days > self.MAX_EXPIRY_DAYS["next month"]:
                break
            raw_contracts = await self._contract_list(kind, expiry)
            if is_option:
                contracts = self._validated_option_contracts(
                    expiry,
                    raw_contracts,
                    require_weekly_flag=True,
                )
                weekly_flags = {contract["weekly"] for contract in contracts}
                if len(weekly_flags) != 1:
                    raise HistoricalMarketDataError(
                        f"Upstox returned conflicting weekly/monthly classifications "
                        f"for expiry {expiry}."
                    )
                if True in weekly_flags:
                    found_weekly.append(expiry)
                if False in weekly_flags:
                    found_monthly.append(expiry)
            elif any(
                str(contract.get("instrument_type", "")).upper() == "FUT"
                for contract in raw_contracts
            ):
                found_monthly.append(expiry)

        choices = ["NEAREST_EXPIRY", "EXACT_EXPIRY"] if expiries else []
        if found_weekly:
            choices.append("Current Week")
        if len(found_weekly) > 1:
            choices.append("Next Week")
        if found_monthly:
            choices.append("Monthly")
        if len(found_monthly) > 1:
            choices.append("Next Month")
        return choices

    async def _contract_list(self, kind: str, expiry: date) -> list[dict[str, Any]]:
        cache_key = (kind, expiry)
        if cache_key not in self._contracts:
            snapshot_key = f"{kind}|{expiry.isoformat()}"
            if self._metadata_snapshot is not None:
                contracts = self._snapshot_contracts.get(snapshot_key)
                if contracts is None:
                    raise HistoricalMarketDataError(
                        f"The stored market-metadata snapshot has no {kind} contracts "
                        f"for expiry {expiry}; no live metadata was substituted."
                    )
                self._contracts[cache_key] = [deepcopy(item) for item in contracts]
                self._contract_sources[cache_key] = self._snapshot_sources.get(
                    snapshot_key,
                    "stored Upstox metadata snapshot",
                )
                return self._contracts[cache_key]
            shared_key = (self.symbol, kind, expiry)
            shared = self._shared_contract_cache.get(shared_key)
            if shared is not None:
                self._contracts[cache_key] = [dict(item) for item in shared]
                self._contract_sources[cache_key] = self._shared_contract_source_cache.get(
                    shared_key,
                    "Upstox shared in-process contract cache",
                )
                return self._contracts[cache_key]
            expired = expiry < datetime.now(IST).date()
            if kind == "future" and not expired:
                contracts = [
                    contract
                    for contract in await self._get_active_future_contracts()
                    if date.fromisoformat(str(contract["expiry"])) == expiry
                ]
                source = "Upstox exchange instrument master"
            else:
                endpoint = (
                    f"/expired-instruments/{kind}/contract"
                    if expired
                    else f"/{kind}/contract"
                )
                data = await self._get(
                    endpoint,
                    params={
                        "instrument_key": self.underlying_key,
                        "expiry_date": expiry.isoformat(),
                    },
                )
                contracts = data if isinstance(data, list) else data.get("contracts")
                if not isinstance(contracts, list):
                    raise HistoricalMarketDataError(
                        f"Upstox returned malformed {kind} contract metadata for expiry {expiry}."
                    )
                source = f"Upstox {endpoint}"
            self._contracts[cache_key] = contracts
            self._contract_sources[cache_key] = source
            self._shared_contract_cache[shared_key] = [
                dict(item) for item in contracts
            ]
            self._shared_contract_source_cache[shared_key] = source
        return self._contracts[cache_key]

    async def _get_active_future_contracts(self) -> list[dict[str, Any]]:
        if self._active_future_contracts is None:
            if self._metadata_snapshot is not None:
                if not self._snapshot_instrument_master:
                    raise HistoricalMarketDataError(
                        "The stored market-metadata snapshot has no active futures instrument-master "
                        "records; no live metadata was substituted."
                    )
                self._active_future_contracts = [
                    deepcopy(item) for item in self._snapshot_instrument_master
                ]
                return self._active_future_contracts
            exchange = "BSE" if self.underlying_key.startswith("BSE_INDEX|") else "NSE"
            url = (
                "https://assets.upstox.com/market-quote/instruments/exchange/"
                f"{exchange}.json.gz"
            )
            try:
                async with httpx.AsyncClient(timeout=30.0) as client:
                    response = await client.get(url)
                response.raise_for_status()
                instruments = json.loads(gzip.decompress(response.content))
            except (httpx.HTTPError, OSError, EOFError, UnicodeDecodeError, ValueError) as exc:
                raise HistoricalMarketDataError(
                    f"Could not load Upstox's active {exchange} instrument catalog for futures."
                ) from exc
            if not isinstance(instruments, list):
                raise HistoricalMarketDataError(
                    "Upstox's active NSE instrument catalog has an invalid format."
                )

            active_contracts = []
            for instrument in instruments:
                if (
                    not isinstance(instrument, dict)
                    or instrument.get("underlying_key") != self.underlying_key
                    or str(instrument.get("instrument_type", "")).upper() != "FUT"
                    or not instrument.get("instrument_key")
                    or not instrument.get("expiry")
                ):
                    continue
                try:
                    expiry_value = instrument["expiry"]
                    if isinstance(expiry_value, (int, float)):
                        expiry = datetime.fromtimestamp(
                            float(expiry_value) / 1000,
                            tz=IST,
                        ).date()
                    else:
                        expiry = date.fromisoformat(str(expiry_value))
                except (OverflowError, OSError, TypeError, ValueError):
                    continue
                active_contracts.append({
                    **instrument,
                    "expiry": expiry.isoformat(),
                })
            self._active_future_contracts = active_contracts
            self._instrument_master_snapshot = [
                deepcopy(contract) for contract in active_contracts
            ]
        return self._active_future_contracts

    def metadata_snapshot_payload(self) -> dict[str, Any]:
        """Return the exact resolver metadata used by this provider instance."""
        if self._metadata_snapshot is not None:
            return deepcopy(self._metadata_snapshot)
        contract_rows = {
            f"{kind}|{expiry.isoformat()}": sorted(
                (deepcopy(row) for row in rows),
                key=lambda row: (
                    str(row.get("instrument_key") or ""),
                    str(row.get("instrument_type") or ""),
                    str(row.get("strike_price") or ""),
                ),
            )
            for (kind, expiry), rows in self._contracts.items()
        }
        sources = {
            f"{kind}|{expiry.isoformat()}": source
            for (kind, expiry), source in self._contract_sources.items()
        }
        expiries = self._expiry_dates or self._snapshot_expiries
        instrument_master = (
            self._instrument_master_snapshot
            or self._snapshot_instrument_master
        )
        return {
            "snapshot_schema_version": self.snapshot_schema_version,
            "resolver_version": self.resolver_version,
            "strategy_schema_version": self.strategy_schema_version,
            "provider": "upstox",
            "symbol": self.symbol,
            "underlying_key": self.underlying_key,
            "expiry_source": self._expiry_source,
            "exchange_calendar_verification": "provider_listed_expiry_only",
            "expiries": sorted(item.isoformat() for item in expiries),
            "contracts": contract_rows,
            "contract_sources": sources,
            "instrument_master": sorted(
                (deepcopy(row) for row in instrument_master),
                key=lambda row: str(row.get("instrument_key") or ""),
            ),
        }

    def price_data_fingerprints(self) -> dict[str, str]:
        fingerprints: dict[str, str] = {}
        for instrument_key, series in sorted(self._prices.items()):
            fingerprint = hashlib.sha256()
            fingerprint.update(
                pd.util.hash_pandas_object(series, index=True).to_numpy().tobytes()
            )
            fingerprints[instrument_key] = fingerprint.hexdigest()
        return fingerprints

    @property
    def price_lookup_cache_stats(self) -> dict[str, int]:
        return {
            "hits": self._price_at_cache_hits,
            "misses": self._price_at_cache_misses,
            "memory_bytes": self._price_at_cache_bytes,
            "max_memory_bytes": self._price_at_cache_max_bytes,
        }

    @property
    def archive_cache_stats(self) -> dict[str, int]:
        if self._archive_cache is None:
            return {
                "loads": 0,
                "verifications": 0,
                "hits": 0,
                "evictions": 0,
                "memory_bytes": 0,
                "max_memory_bytes": 0,
            }
        return self._archive_cache.stats

    @property
    def archive_frame_cache(self) -> CandleArchiveFrameCache | None:
        return self._archive_cache

    def candle_archive_records(self) -> list[dict[str, Any]]:
        return [
            {
                "instrument_key": instrument_key,
                "frame": frame.copy(),
                "from_date": from_date,
                "to_date": to_date,
                "includes_open_interest": includes_open_interest,
            }
            for (
                instrument_key,
                from_date,
                to_date,
                includes_open_interest,
            ), frame in self._raw_candle_frames.items()
        ]

    async def resolve_option_contracts(
        self,
        legs: list[dict[str, Any]],
        trade_time: pd.Timestamp,
        spot: float,
    ) -> list[dict[str, Any]]:
        timestamp = self._to_ist_timestamp(pd.Timestamp(trade_time))
        trade_date = timestamp.date()
        resolved_by_selection: dict[
            tuple[str, date | None],
            tuple[date, list[dict[str, Any]], str],
        ] = {}
        resolved: list[dict[str, Any]] = []
        for leg in legs:
            if str(leg.get("segment", "Option")).lower() != "option":
                raise HistoricalMarketDataError(
                    "resolve_option_contracts accepts option legs only."
                )
            selection_key, exact_expiry = self._parse_expiry_selection(
                leg.get("expiry", "Current Week")
            )
            lookup_key = (selection_key, exact_expiry)
            if lookup_key not in resolved_by_selection:
                resolved_by_selection[lookup_key] = await self._select_option_expiry(
                    leg.get("expiry", "Current Week"),
                    trade_date,
                )
            expiry, contracts, selection_reason = resolved_by_selection[lookup_key]
            option_type = str(leg.get("option_type") or "").upper()
            if option_type not in {"CE", "PE"}:
                raise HistoricalMarketDataError(
                    f"Invalid option type for leg {leg.get('leg_id', '?')}; expected CE or PE."
                )
            option_contracts = [
                contract
                for contract in contracts
                if str(contract.get("instrument_type") or "").upper() == option_type
            ]
            strikes = sorted({float(contract["strike_price"]) for contract in option_contracts})
            if not strikes:
                raise HistoricalMarketDataError(
                    f"Upstox returned no {option_type} contracts for leg "
                    f"{leg.get('leg_id', '?')} at expiry {expiry}."
                )

            try:
                spot_price = float(spot)
            except (TypeError, ValueError) as exc:
                raise HistoricalMarketDataError(
                    "A valid historical underlying spot is required for option strike selection."
                ) from exc
            if not math.isfinite(spot_price) or spot_price <= 0:
                raise HistoricalMarketDataError(
                    "A valid historical underlying spot is required for option strike selection."
                )
            atm_index = min(
                range(len(strikes)),
                key=lambda index: abs(strikes[index] - spot_price),
            )
            strike_selection = str(leg.get("strike_selection") or "ATM").upper().strip()
            selector = leg.get("strike_selector")
            selected_price: float | None = None
            if isinstance(selector, dict):
                selector_kind = str(selector.get("kind") or "").upper()
                if selector_kind == "DELTA_TARGET":
                    raise HistoricalMarketDataError(
                        "Delta-target selection requires real historical option Greeks; "
                        "those data are unavailable for this backtest."
                    )
                if selector_kind in {"DISTANCE_POINTS", "PERCENT_UNDERLYING"}:
                    moneyness = str(selector.get("moneyness") or "").upper()
                    if moneyness not in {"OTM", "ITM"}:
                        raise HistoricalMarketDataError(
                            f"{selector_kind} requires moneyness OTM or ITM."
                        )
                    if selector_kind == "DISTANCE_POINTS":
                        distance = float(selector.get("distance_points") or 0)
                    else:
                        distance = (
                            spot_price * float(selector.get("percent") or 0) / 100
                        )
                    direction = (
                        1
                        if (option_type == "CE") == (moneyness == "OTM")
                        else -1
                    )
                    target_strike = spot_price + direction * distance
                    strike = min(strikes, key=lambda value: abs(value - target_strike))
                    strike_selection = (
                        f"{selector_kind}:{moneyness}:{distance:g}"
                    )
                elif selector_kind in {"PREMIUM_NEAREST", "PREMIUM_RANGE"}:
                    premiums: list[tuple[float, dict[str, Any]]] = []
                    for contract in option_contracts:
                        contract_key = str(contract["instrument_key"])
                        self._contract_expiries[contract_key] = expiry
                        self._contract_specs[contract_key] = {
                            "option_type": option_type,
                            "strike": float(contract["strike_price"]),
                        }
                        try:
                            premium = await self.price_at(contract_key, timestamp)
                        except HistoricalMarketDataError as exc:
                            raise HistoricalMarketDataError(
                                "Premium-based strike selection requires actual historical "
                                "premiums for every candidate contract in the selected expiry; "
                                f"{contract_key} is unavailable: {exc}"
                            ) from exc
                        premiums.append((premium, contract))
                    if selector_kind == "PREMIUM_NEAREST":
                        target = float(selector.get("target_premium") or 0)
                        eligible = premiums
                        strike_selection = f"PREMIUM_NEAREST:{target:g}"
                        premium_key = lambda item: (
                            abs(item[0] - target),
                            float(item[1]["strike_price"]),
                            str(item[1]["instrument_key"]),
                        )
                    else:
                        minimum = float(selector.get("minimum_premium") or 0)
                        maximum = float(selector.get("maximum_premium") or 0)
                        eligible = [
                            item for item in premiums if minimum <= item[0] <= maximum
                        ]
                        if not eligible:
                            raise HistoricalMarketDataError(
                                f"No actual historical {option_type} premium at expiry "
                                f"{expiry} falls within {minimum:g} to {maximum:g}."
                            )
                        midpoint = (minimum + maximum) / 2
                        strike_selection = (
                            f"PREMIUM_RANGE:{minimum:g}:{maximum:g}"
                        )
                        premium_key = lambda item: (
                            abs(item[0] - midpoint),
                            float(item[1]["strike_price"]),
                            str(item[1]["instrument_key"]),
                        )
                    selected_price, match = min(eligible, key=premium_key)
                    strike = float(match["strike_price"])
                    matches = [match]
                else:
                    raise HistoricalMarketDataError(
                        f"Unsupported structured strike selector '{selector_kind}'."
                    )
                if selector_kind in {"DISTANCE_POINTS", "PERCENT_UNDERLYING"}:
                    matches = [
                        contract
                        for contract in option_contracts
                        if math.isclose(
                            float(contract["strike_price"]),
                            strike,
                            abs_tol=0.01,
                        )
                    ]
            else:
                offset = 0
                if strike_selection != "ATM":
                    parts = strike_selection.split()
                    if (
                        len(parts) != 2
                        or parts[0] not in {"OTM", "ITM"}
                        or not parts[1].isdigit()
                        or not 1 <= int(parts[1]) <= 5
                    ):
                        raise HistoricalMarketDataError(
                            f"Unsupported strike selection '{strike_selection}' for leg "
                            f"{leg.get('leg_id', '?')}."
                        )
                    offset = int(parts[1])
                strike_index = atm_index
                if "OTM" in strike_selection:
                    strike_index += offset if option_type == "CE" else -offset
                elif "ITM" in strike_selection:
                    strike_index += -offset if option_type == "CE" else offset
                if strike_index < 0 or strike_index >= len(strikes):
                    raise HistoricalMarketDataError(
                        f"Upstox does not have enough strikes for {strike_selection} "
                        f"{option_type} on {expiry}."
                    )
                strike = strikes[strike_index]
                matches = [
                    contract
                    for contract in option_contracts
                    if math.isclose(
                        float(contract["strike_price"]),
                        strike,
                        abs_tol=0.01,
                    )
                ]
            if not matches:
                raise HistoricalMarketDataError(
                    f"Upstox has no {option_type} contract at strike {strike:g} for expiry {expiry}."
                )
            if len(matches) != 1:
                raise HistoricalMarketDataError(
                    f"Upstox returned ambiguous {option_type} contracts at strike "
                    f"{strike:g} for expiry {expiry}."
                )

            match = matches[0]
            instrument_key = str(match["instrument_key"])
            self._contract_expiries[instrument_key] = expiry
            self._contract_specs[instrument_key] = {
                "option_type": option_type,
                "strike": float(match["strike_price"]),
            }
            price = (
                selected_price
                if selected_price is not None
                else await self.price_at(instrument_key, timestamp)
            )
            cache_key = ("option", expiry)
            resolved.append({
                "instrument_key": instrument_key,
                "expiry": expiry.isoformat(),
                "strike": float(match["strike_price"]),
                "strike_selection": strike_selection,
                "strike_selector": selector,
                "lot_size": int(match["lot_size"]),
                "entry_price": price,
                "trading_symbol": str(match.get("trading_symbol") or ""),
                "expiry_selection": (
                    f"EXACT_EXPIRY:{expiry.isoformat()}"
                    if selection_key == "exact_expiry"
                    else selection_key.upper()
                ),
                "expiry_selection_reason": selection_reason,
                "metadata_source": self._contract_sources.get(
                    cache_key,
                    "Upstox option-contract metadata",
                ),
                "metadata_snapshot_hash": self._contract_snapshot_hash(contracts),
                "resolver_version": self.resolver_version,
            })
        return resolved

    async def option_contracts_in_strike_window(
        self,
        trade_time: pd.Timestamp,
        spot: float,
        expiry_selection: Any,
        strike_count: int,
    ) -> list[dict[str, Any]]:
        """Return both option types for the nearest listed strike levels."""
        if type(strike_count) is not int or not 1 <= strike_count <= 20:
            raise HistoricalMarketDataError(
                "Archive strike window must be between 1 and 20 strike levels."
            )
        try:
            spot_price = float(spot)
        except (TypeError, ValueError) as exc:
            raise HistoricalMarketDataError(
                "A valid historical underlying spot is required for an option strike window."
            ) from exc
        if not math.isfinite(spot_price) or spot_price <= 0:
            raise HistoricalMarketDataError(
                "A valid historical underlying spot is required for an option strike window."
            )

        timestamp = self._to_ist_timestamp(pd.Timestamp(trade_time))
        expiry, contracts, _ = await self._select_option_expiry(
            expiry_selection,
            timestamp.date(),
        )
        strikes = sorted({
            float(contract["strike_price"])
            for contract in contracts
            if str(contract.get("instrument_type") or "").upper() in {"CE", "PE"}
        })
        if not strikes:
            raise HistoricalMarketDataError(
                f"Upstox returned no option strikes for expiry {expiry}."
            )
        selected_strikes = set(
            sorted(strikes, key=lambda value: (abs(value - spot_price), value))[
                :strike_count
            ]
        )
        selected = [
            {
                **contract,
                "expiry": expiry.isoformat(),
                "strike": float(contract["strike_price"]),
            }
            for contract in contracts
            if (
                str(contract.get("instrument_type") or "").upper() in {"CE", "PE"}
                and float(contract["strike_price"]) in selected_strikes
            )
        ]
        return sorted(
            selected,
            key=lambda contract: (
                float(contract["strike"]),
                str(contract["instrument_type"]).upper(),
                str(contract["instrument_key"]),
            ),
        )

    async def resolve_contract(
        self,
        leg: dict[str, Any],
        trade_time: pd.Timestamp,
        spot: float,
    ) -> dict[str, Any]:
        kind = "option" if leg.get("segment", "Option") == "Option" else "future"
        timestamp = self._to_ist_timestamp(pd.Timestamp(trade_time))
        trade_date = timestamp.date()
        expiries = await self._expiries()
        if kind == "option":
            return (await self.resolve_option_contracts([leg], timestamp, spot))[0]

        selection_key, exact_expiry = self._parse_expiry_selection(
            leg.get("expiry", "Current Week")
        )
        if exact_expiry is not None:
            if exact_expiry < trade_date or exact_expiry not in expiries:
                raise HistoricalMarketDataError(
                    f"Exact futures expiry {exact_expiry} is unavailable on historical "
                    f"entry date {trade_date}."
                )
            candidate_expiries = [exact_expiry]
        else:
            candidate_expiries = [item for item in expiries if item >= trade_date]
        wanted_index = 1 if selection_key in {"next_week", "next_month"} else 0
        matching = []
        for candidate_expiry in candidate_expiries:
            contracts = await self._contract_list("future", candidate_expiry)
            futures = [
                contract for contract in contracts
                if str(contract.get("instrument_type", "")).upper() == "FUT"
            ]
            if futures:
                matching.append((candidate_expiry, futures))
                if len(matching) > wanted_index:
                    break
        if len(matching) <= wanted_index:
            raise HistoricalMarketDataError(
                f"Upstox has no matching futures expiry for {trade_date} "
                f"({selection_key})."
            )
        expiry, futures = matching[wanted_index]
        if len(futures) != 1:
            raise HistoricalMarketDataError(
                f"Upstox returned ambiguous futures contracts for expiry {expiry}."
            )
        match = futures[0]
        instrument_key = str(match.get("instrument_key") or "")
        if not instrument_key:
            raise HistoricalMarketDataError("Upstox futures metadata has no instrument key.")
        self._contract_expiries[instrument_key] = expiry
        price = await self._price_at(instrument_key, timestamp)
        return {
            "instrument_key": instrument_key,
            "expiry": expiry.isoformat(),
            "strike": float(match.get("strike_price") or 0.0),
            "lot_size": int(match.get("lot_size") or 0),
            "entry_price": price,
            "trading_symbol": str(match.get("trading_symbol") or ""),
            "expiry_selection": (
                f"EXACT_EXPIRY:{expiry.isoformat()}"
                if selection_key == "exact_expiry"
                else selection_key.upper()
            ),
            "expiry_selection_reason": f"provider-listed futures expiry {expiry}",
            "metadata_source": self._contract_sources.get(
                ("future", expiry),
                "Upstox futures-contract metadata",
            ),
            "metadata_snapshot_hash": self._contract_snapshot_hash(futures),
            "resolver_version": self.resolver_version,
        }

    def _may_synthesize_missing_option_price(
        self,
        instrument_key: str,
        error: HistoricalMarketDataError,
    ) -> bool:
        message = str(error)
        missing_candle = any(
            detail in message
            for detail in (
                "No Upstox candle exists",
                "No Upstox OHLC candle exists",
                "Upstox returned no historical candles for contract",
                "Upstox returned no candles between",
                "No overlapping stored candle archive was supplied",
            )
        )
        return (
            self.allow_synthetic_option_pricing
            and instrument_key in self._contract_specs
            and missing_candle
        )

    def _realized_volatility_at(self, timestamp: pd.Timestamp) -> float:
        if self._underlying_candles is None:
            raise HistoricalMarketDataError(
                "Underlying candles are unavailable for synthetic option pricing."
            )
        key = self._to_ist_timestamp(timestamp)
        frame = self._underlying_candles
        previous_sessions = frame.loc[frame.index.date < key.date()]
        daily_closes = pd.to_numeric(
            previous_sessions.groupby(previous_sessions.index.normalize())["close"].last(),
            errors="coerce",
        ).dropna()
        returns = np.log(daily_closes / daily_closes.shift(1)).dropna().tail(20)
        if len(returns) < 5:
            return 0.20
        volatility = float(returns.std(ddof=1) * math.sqrt(252))
        if not math.isfinite(volatility) or volatility <= 0:
            return 0.20
        return min(max(volatility * 1.15, 0.05), 1.50)

    def _black_scholes_option_premium(
        self,
        spot: float,
        strike: float,
        expiry: date,
        timestamp: pd.Timestamp,
        option_type: str,
    ) -> float:
        if not math.isfinite(spot) or spot <= 0 or not math.isfinite(strike) or strike <= 0:
            raise HistoricalMarketDataError(
                "Underlying price or option strike is invalid for synthetic pricing."
            )
        key = self._to_ist_timestamp(timestamp)
        expiry_close = pd.Timestamp(expiry).tz_localize(IST) + pd.Timedelta(
            hours=15, minutes=30
        )
        years = max(0.0, (expiry_close - key).total_seconds()) / (
            365.0 * 24.0 * 60.0 * 60.0
        )
        if years == 0:
            premium = max(spot - strike, 0.0) if option_type == "CE" else max(strike - spot, 0.0)
        else:
            volatility = self._realized_volatility_at(key)
            root_time = math.sqrt(years)
            d1 = (
                math.log(spot / strike)
                + (0.065 + 0.5 * volatility * volatility) * years
            ) / (volatility * root_time)
            d2 = d1 - volatility * root_time

            def normal_cdf(value: float) -> float:
                return 0.5 * (1.0 + math.erf(value / math.sqrt(2.0)))

            discounted_strike = strike * math.exp(-0.065 * years)
            if option_type == "CE":
                premium = spot * normal_cdf(d1) - discounted_strike * normal_cdf(d2)
            else:
                premium = discounted_strike * normal_cdf(-d2) - spot * normal_cdf(-d1)
        return max(0.05, round(max(premium, 0.0) / 0.05) * 0.05)

    def _synthetic_option_ohlc_at(
        self,
        instrument_key: str,
        timestamp: pd.Timestamp,
    ) -> dict[str, float]:
        if not self.allow_synthetic_option_pricing or self._underlying_candles is None:
            raise HistoricalMarketDataError(
                "Synthetic option pricing is disabled for this market-data session."
            )
        spec = self._contract_specs.get(instrument_key)
        expiry = self._contract_expiries.get(instrument_key)
        if spec is None or expiry is None:
            raise HistoricalMarketDataError(
                f"Listed option metadata is unavailable for {instrument_key}; "
                "synthetic pricing will not guess its strike or expiry."
            )
        key = self._to_ist_timestamp(timestamp)
        try:
            candle = self._underlying_candles.loc[key]
        except KeyError as exc:
            raise HistoricalMarketDataError(
                f"No underlying candle exists at {key}; synthetic option pricing stopped."
            ) from exc
        if isinstance(candle, pd.DataFrame):
            raise HistoricalMarketDataError(
                f"Underlying candles are ambiguous at {key}; synthetic option pricing stopped."
            )
        option_type = str(spec["option_type"]).upper()
        values = {
            field: self._black_scholes_option_premium(
                float(candle[field]),
                float(spec["strike"]),
                expiry,
                key,
                option_type,
            )
            for field in ("open", "high", "low", "close")
        }
        values["high"] = max(values["high"], values["open"], values["close"])
        values["low"] = min(values["low"], values["open"], values["close"])
        self._synthetic_price_lookups.add((instrument_key, key))
        return values

    async def price_at(self, instrument_key: str, timestamp: pd.Timestamp) -> float:
        key = self._to_ist_timestamp(timestamp)
        if (instrument_key, key) in self._synthetic_price_lookups:
            return self._synthetic_option_ohlc_at(instrument_key, key)["close"]
        if instrument_key in self._no_option_candle_history:
            return self._synthetic_option_ohlc_at(instrument_key, key)["close"]
        try:
            return await self._price_at(instrument_key, timestamp)
        except HistoricalMarketDataError as exc:
            if not self._may_synthesize_missing_option_price(instrument_key, exc):
                raise
            if any(
                detail in str(exc)
                for detail in (
                    "Upstox returned no historical candles for contract",
                    "No overlapping stored candle archive was supplied",
                )
            ):
                self._no_option_candle_history.add(instrument_key)
            return self._synthetic_option_ohlc_at(instrument_key, timestamp)["close"]

    def synthetic_option_pricing_summary(self) -> dict[str, Any]:
        timestamps = [timestamp for _, timestamp in self._synthetic_price_lookups]
        return {
            "used": bool(timestamps),
            "model": (
                "Black-Scholes; prior 20-session realized volatility × 1.15, "
                "6.5% annual risk-free rate, zero dividend yield, 5%-150% volatility clamp, "
                "20% volatility warm-up fallback"
            ),
            "synthetic_price_lookups": len(timestamps),
            "first_synthetic_timestamp": (
                min(timestamps).isoformat() if timestamps else None
            ),
            "last_synthetic_timestamp": (
                max(timestamps).isoformat() if timestamps else None
            ),
        }

    async def get_futures_candles(
        self,
        candle_index: pd.DatetimeIndex,
        *,
        allow_partial: bool = False,
    ) -> pd.DataFrame:
        if not isinstance(candle_index, pd.DatetimeIndex) or candle_index.empty:
            raise HistoricalMarketDataError(
                "A dated candle index is required to align futures candles."
            )

        expiries = await self._expiries()
        contracts_by_expiry: dict[date, dict[str, Any]] = {}
        monthly_expiries: dict[date, bool] = {}
        dates_by_contract: dict[str, list[date]] = {}
        for trade_date in sorted(set(candle_index.date)):
            future_contract = None
            for expiry in (candidate for candidate in expiries if candidate >= trade_date):
                if expiry not in monthly_expiries:
                    option_contracts = self._validated_option_contracts(
                        expiry,
                        await self._contract_list("option", expiry),
                        require_weekly_flag=True,
                    )
                    monthly_expiries[expiry] = any(
                        contract["weekly"] is False
                        for contract in option_contracts
                    )
                if not monthly_expiries[expiry]:
                    continue
                if expiry not in contracts_by_expiry:
                    try:
                        contracts = await self._contract_list("future", expiry)
                    except HistoricalMarketDataError as exc:
                        if "UDAPI100060" not in str(exc):
                            raise
                        contracts_by_expiry[expiry] = {}
                        continue
                    contracts_by_expiry[expiry] = next(
                        (
                            contract
                            for contract in contracts
                            if str(contract.get("instrument_type", "")).upper() == "FUT"
                            and contract.get("instrument_key")
                        ),
                        {},
                    )
                future_contract = contracts_by_expiry[expiry]
                if future_contract:
                    break

            if not future_contract:
                if allow_partial:
                    continue
                raise HistoricalMarketDataError(
                    f"Upstox returned no eligible index-futures contract for {trade_date}."
                )
            instrument_key = str(future_contract["instrument_key"])
            dates_by_contract.setdefault(instrument_key, []).append(trade_date)
            self._contract_expiries[instrument_key] = date.fromisoformat(
                str(future_contract["expiry"])
            ) if future_contract.get("expiry") else next(
                expiry
                for expiry, contract in contracts_by_expiry.items()
                if contract is future_contract
            )

        candle_parts = []
        current_date = datetime.now(IST).date()
        refresh_live_session = (
            self._candle_archives is None
            and datetime.now(IST).time() >= datetime.strptime("09:15", "%H:%M").time()
            and datetime.now(IST).time() < datetime.strptime("15:30", "%H:%M").time()
        )
        for instrument_key, trade_dates in dates_by_contract.items():
            expiry = self._contract_expiries[instrument_key]
            request_from_date = max(self.from_date, min(trade_dates))
            request_to_date = min(self.to_date, expiry, max(trade_dates))
            if request_from_date > request_to_date:
                raise HistoricalMarketDataError(
                    f"Futures candle range {request_from_date} to {request_to_date} "
                    f"does not overlap contract expiry {expiry}."
                )

            try:
                if refresh_live_session and current_date in trade_dates:
                    cached_through = min(request_to_date, current_date - timedelta(days=1))
                    frames = []
                    if request_from_date <= cached_through:
                        frames.append(
                            await self._load_raw_candles(
                                instrument_key,
                                request_from_date,
                                cached_through,
                                require_open_interest=False,
                            )
                        )
                    live_frame = await _LIVE_FUTURES_CANDLE_CACHE.get_or_load(
                        (instrument_key, self.timeframe, current_date.isoformat()),
                        5,
                        lambda: self._load_raw_candles(
                            instrument_key,
                            current_date,
                            current_date,
                            require_open_interest=False,
                            refresh=True,
                        ),
                    )
                    frames.append(live_frame)
                    frame = pd.concat(frames).sort_index()
                else:
                    frame = await self._load_raw_candles(
                        instrument_key,
                        request_from_date,
                        request_to_date,
                        require_open_interest=False,
                    )
            except HistoricalMarketDataError as exc:
                if not (
                    allow_partial
                    and any(
                        missing_data in str(exc)
                        for missing_data in (
                            "Upstox returned no historical candles for contract",
                            "Upstox returned no candles between",
                            "No overlapping stored candle archive was supplied",
                        )
                    )
                ):
                    raise
                continue
            frame = frame.copy()
            for column in ("open", "high", "low", "close", "volume"):
                frame[column] = pd.to_numeric(frame[column], errors="coerce")
            frame = frame.sort_index()
            underlying_has_candle_start = any(
                getattr(t, "hour", 0) == 9 and getattr(t, "minute", 0) == 15
                for t in candle_index.time
            )
            if self.timeframe == "1d":
                frame.index = frame.index.normalize()
            elif self.timeframe == "1m":
                if not underlying_has_candle_start:
                    frame.index = frame.index + timedelta(minutes=1)
            else:
                frame = frame.resample(
                    self.rule,
                    origin="start_day",
                    offset="9h15min",
                    label="left" if underlying_has_candle_start else "right",
                    closed="left",
                ).agg({
                    "open": "first",
                    "high": "max",
                    "low": "min",
                    "close": "last",
                    "volume": "sum",
                }).dropna(subset=["close"])
            candle_parts.append(frame[["open", "high", "low", "close", "volume"]])

        if not candle_parts:
            if not allow_partial:
                raise HistoricalMarketDataError(
                    "Upstox returned no eligible historical index-futures candles "
                    "for the requested range."
                )
            return pd.DataFrame(
                np.nan,
                index=candle_index,
                columns=["open", "high", "low", "close", "volume"],
            )

        candles = pd.concat(candle_parts).sort_index()
        candles = candles.loc[~candles.index.duplicated(keep="last")]
        aligned = candles.reindex(candle_index)
        if not pd.to_numeric(aligned["volume"], errors="coerce").gt(0).any():
            if not allow_partial:
                raise HistoricalMarketDataError(
                    "Upstox returned no positive-volume futures candles aligned to the underlying "
                    "index bars; VWAP and other volume indicators remain unavailable."
                )
        return aligned

    async def get_futures_volume_series(
        self,
        candle_index: pd.DatetimeIndex,
    ) -> pd.Series:
        """Return the aligned futures volume for older volume-only callers."""
        return (await self.get_futures_candles(candle_index))["volume"]

    async def _price_at(self, instrument_key: str, timestamp: pd.Timestamp) -> float:
        trade_date = self._to_ist_timestamp(timestamp).date()
        self._first_needed_dates.setdefault(instrument_key, trade_date)
        key = self._to_ist_timestamp(timestamp)
        cache_key = (instrument_key, key)
        if self._price_at_cache_max_bytes:
            cached_price = self._price_at_cache.get(cache_key)
            if cached_price is not None:
                self._price_at_cache.move_to_end(cache_key)
                self._price_at_cache_hits += 1
                return cached_price[0]
            self._price_at_cache_misses += 1
        if instrument_key not in self._prices:
            expiry = self._contract_expiries.get(instrument_key)
            if expiry is None:
                raise HistoricalMarketDataError(
                    f"Expiry metadata is missing for Upstox contract {instrument_key}; "
                    "refusing to request candles with an unverified date range."
                )
            self._prices[instrument_key] = await self._load_prices(
                instrument_key,
                expiry,
                self._first_needed_dates[instrument_key],
            )
        series = self._prices[instrument_key]
        try:
            price = float(series.at[key])
        except KeyError as exc:
            raise HistoricalMarketDataError(
                f"No Upstox candle exists for contract {instrument_key} at "
                f"{key.strftime('%Y-%m-%d %H:%M %Z')}. The backtest stopped rather than filling "
                "from an estimated price."
            ) from exc
        if not math.isfinite(price) or price <= 0:
            raise HistoricalMarketDataError(
                f"Upstox returned an invalid candle price for contract {instrument_key} at {key}."
            )
        if self._price_at_cache_max_bytes:
            entry_bytes = (
                sys.getsizeof(cache_key)
                + sys.getsizeof(instrument_key)
                + sys.getsizeof(key)
                + sys.getsizeof(price)
                + 64
            )
            if entry_bytes <= self._price_at_cache_max_bytes:
                while (
                    self._price_at_cache
                    and self._price_at_cache_bytes + entry_bytes
                    > self._price_at_cache_max_bytes
                ):
                    _, (_, evicted_bytes) = self._price_at_cache.popitem(last=False)
                    self._price_at_cache_bytes -= evicted_bytes
                self._price_at_cache[cache_key] = (price, entry_bytes)
                self._price_at_cache_bytes += entry_bytes
        return price

    async def _historical_ohlc_at(
        self,
        instrument_key: str,
        timestamp: pd.Timestamp,
    ) -> dict[str, float]:
        """Return actual archived/provider OHLC for the strategy candle."""
        key = self._to_ist_timestamp(timestamp)
        if instrument_key not in self._ohlc_prices:
            expiry = self._contract_expiries.get(instrument_key)
            if expiry is None:
                raise HistoricalMarketDataError(
                    f"Expiry metadata is missing for Upstox contract {instrument_key}; "
                    "refusing to request OHLC with an unverified date range."
                )
            first_needed_date = self._first_needed_dates.get(
                instrument_key,
                key.date(),
            )
            request_to_date = min(self.to_date, expiry)
            request_from_date = max(self.from_date, first_needed_date)
            if request_from_date > request_to_date:
                raise HistoricalMarketDataError(
                    f"Requested OHLC range {request_from_date} to {request_to_date} "
                    f"does not overlap contract expiry {expiry}."
                )
            frame = await self._load_raw_candles(
                instrument_key,
                request_from_date,
                request_to_date,
                require_open_interest=True,
            )
            if self.timeframe == "1m":
                frame.index = frame.index + timedelta(minutes=1)
            elif self.timeframe != "1d":
                frame = frame.resample(
                    self.rule,
                    origin="start_day",
                    offset="9h15min",
                    label="right",
                    closed="left",
                ).agg({
                    "open": "first",
                    "high": "max",
                    "low": "min",
                    "close": "last",
                    "volume": "sum",
                    "oi": "last",
                }).dropna(subset=["close"])
            self._ohlc_prices[instrument_key] = frame[
                ["open", "high", "low", "close"]
            ].apply(pd.to_numeric, errors="coerce")
        series = self._ohlc_prices[instrument_key]
        try:
            candle = series.loc[key]
        except KeyError as exc:
            raise HistoricalMarketDataError(
                f"No Upstox OHLC candle exists for contract {instrument_key} at "
                f"{key.strftime('%Y-%m-%d %H:%M %Z')}. The backtest stopped rather than "
                "using estimated prices."
            ) from exc
        values = {
            name: float(candle[name])
            for name in ("open", "high", "low", "close")
        }
        if any(not math.isfinite(value) or value <= 0 for value in values.values()):
            raise HistoricalMarketDataError(
                f"Upstox returned invalid OHLC values for {instrument_key} at {key}."
            )
        return values

    async def ohlc_at(
        self,
        instrument_key: str,
        timestamp: pd.Timestamp,
    ) -> dict[str, float]:
        key = self._to_ist_timestamp(timestamp)
        if (instrument_key, key) in self._synthetic_price_lookups:
            return self._synthetic_option_ohlc_at(instrument_key, key)
        if instrument_key in self._no_option_candle_history:
            return self._synthetic_option_ohlc_at(instrument_key, key)
        try:
            return await self._historical_ohlc_at(instrument_key, timestamp)
        except HistoricalMarketDataError as exc:
            if not self._may_synthesize_missing_option_price(instrument_key, exc):
                raise
            if any(
                detail in str(exc)
                for detail in (
                    "Upstox returned no historical candles for contract",
                    "No overlapping stored candle archive was supplied",
                )
            ):
                self._no_option_candle_history.add(instrument_key)
            return self._synthetic_option_ohlc_at(instrument_key, timestamp)

    async def _load_raw_candles(
        self,
        instrument_key: str,
        request_from_date: date,
        request_to_date: date,
        *,
        require_open_interest: bool,
        refresh: bool = False,
    ) -> pd.DataFrame:
        raw_frame_cache_key = (
            instrument_key,
            request_from_date,
            request_to_date,
            require_open_interest,
        )
        cached_raw_frame = (
            None if refresh else self._raw_candle_frames.get(raw_frame_cache_key)
        )
        if cached_raw_frame is not None:
            return cached_raw_frame.copy()

        if self._candle_archives is not None:
            matching_references = [
                item
                for item in self._candle_archives
                if item.get("instrument_key") == instrument_key
                and item.get("timeframe") == self.timeframe
            ]
            overlapping_references = []
            for item in matching_references:
                try:
                    archive_start = date.fromisoformat(item["from_date"])
                    archive_end = date.fromisoformat(item["to_date"])
                except (KeyError, TypeError, ValueError) as exc:
                    raise HistoricalMarketDataError(
                        f"Stored candle archive metadata for {instrument_key} "
                        "has an invalid date range."
                    ) from exc
                if archive_start > archive_end:
                    raise HistoricalMarketDataError(
                        f"Stored candle archive metadata for {instrument_key} "
                        "has a reversed date range."
                    )
                if archive_end < request_from_date or archive_start > request_to_date:
                    continue
                if require_open_interest and "oi" not in item.get("columns", []):
                    raise HistoricalMarketDataError(
                        f"Stored candle archive for {instrument_key} is missing "
                        "open-interest data required by historical derivative replay."
                    )
                overlapping_references.append(item)

            if not overlapping_references:
                raise HistoricalMarketDataError(
                    f"No overlapping stored candle archive was supplied for contract "
                    f"{instrument_key} from {request_from_date} to {request_to_date}; "
                    "provider access is disabled during candle replay."
                )
            required_columns = {"open", "high", "low", "close", "volume"}
            if require_open_interest:
                required_columns.add("oi")
            archived_frames = []
            for archive_reference in overlapping_references:
                try:
                    expected = {
                        "expected_instrument_key": instrument_key,
                        "expected_timeframe": self.timeframe,
                        "expected_from_date": archive_reference["from_date"],
                        "expected_to_date": archive_reference["to_date"],
                    }
                    archive_hash = str(archive_reference.get("archive_hash") or "")
                    if self._archive_cache is None:
                        archived_frame, manifest = load_candle_archive(
                            archive_hash,
                            **expected,
                        )
                    else:
                        archived_frame, manifest = self._archive_cache.load(
                            archive_hash,
                            **expected,
                        )
                except (CandleArchiveError, KeyError) as exc:
                    raise HistoricalMarketDataError(str(exc)) from exc
                if manifest.get("provider") != "upstox":
                    raise HistoricalMarketDataError(
                        f"Candle archive for contract {instrument_key} is not Upstox data."
                    )
                missing_columns = required_columns - set(archived_frame.columns)
                if missing_columns:
                    missing = ", ".join(sorted(missing_columns))
                    raise HistoricalMarketDataError(
                        f"Historical candles for contract {instrument_key} are "
                        f"missing fields: {missing}."
                    )
                archived_frames.append(archived_frame)
            frame = pd.concat(archived_frames).sort_index()
            if frame.index.has_duplicates:
                duplicate_rows = frame.loc[frame.index.duplicated(keep=False)]
                for timestamp, group in duplicate_rows.groupby(level=0, sort=False):
                    if group[list(required_columns)].nunique(dropna=False).gt(1).any():
                        raise HistoricalMarketDataError(
                            f"Overlapping candle archives disagree for {instrument_key} "
                            f"at {timestamp}."
                        )
                frame = frame.loc[~frame.index.duplicated(keep="first")]
        else:
            shared_raw_cache_key = (
                instrument_key,
                self.timeframe,
                request_from_date,
                request_to_date,
                require_open_interest,
            )
            cached_frame = (
                None
                if refresh
                else self._shared_raw_candle_cache.get(shared_raw_cache_key)
            )
            if cached_frame is not None:
                frame = cached_frame.copy()
            else:
                interval = UPSTOX_CANDLE_INTERVALS[self.timeframe]
                candles = await self._get_candles(
                    quote(instrument_key, safe=""),
                    interval,
                    request_from_date,
                    request_to_date,
                )
                if not candles:
                    raise HistoricalMarketDataError(
                        f"Upstox returned no historical candles for contract {instrument_key} "
                        f"from {request_from_date} to {request_to_date}."
                    )
                columns = ["timestamp", "open", "high", "low", "close", "volume", "oi"]
                if not require_open_interest and len(candles[0]) < len(columns):
                    columns = columns[:-1]
                try:
                    frame = pd.DataFrame(candles, columns=columns)
                except ValueError as exc:
                    raise HistoricalMarketDataError(
                        f"Upstox returned malformed historical candles for {instrument_key}."
                    ) from exc
                frame["timestamp"] = pd.to_datetime(
                    frame["timestamp"],
                    utc=True,
                    errors="coerce",
                ).dt.tz_convert(IST)
                frame = frame.dropna(subset=["timestamp"])
                frame = frame.drop_duplicates("timestamp").sort_values("timestamp").set_index(
                    "timestamp"
                )

        required_columns = {"open", "high", "low", "close", "volume"}
        if require_open_interest:
            required_columns.add("oi")
        if not required_columns.issubset(frame.columns):
            missing = ", ".join(sorted(required_columns - set(frame.columns)))
            raise HistoricalMarketDataError(
                f"Historical candles for contract {instrument_key} are missing fields: {missing}."
            )
        frame.index = pd.to_datetime(frame.index, utc=True).tz_convert(IST)
        frame = frame.loc[frame.index.dayofweek < 5]
        frame = frame.loc[~frame.index.duplicated(keep="last")].sort_index()
        frame = frame.loc[
            (frame.index.date >= request_from_date)
            & (frame.index.date <= request_to_date)
        ]
        if frame.empty:
            raise HistoricalMarketDataError(
                f"Upstox returned no candles between {request_from_date} and "
                f"{request_to_date} for {instrument_key}."
            )
        if not refresh:
            self._raw_candle_frames[raw_frame_cache_key] = frame.copy()
        if self._candle_archives is None and not refresh:
            self._shared_raw_candle_cache[shared_raw_cache_key] = frame.copy()
        return frame

    async def _load_prices(
        self,
        instrument_key: str,
        expiry: date,
        first_needed_date: date,
    ) -> pd.Series:
        request_to_date = min(self.to_date, expiry)
        request_from_date = max(self.from_date, first_needed_date)
        if request_from_date > request_to_date:
            raise HistoricalMarketDataError(
                f"Requested candle range {request_from_date} to {request_to_date} does not overlap "
                f"Upstox contract expiry {expiry}. No invalid date range was sent."
            )
        shared_key = (
            instrument_key,
            self.timeframe,
            request_from_date,
            request_to_date,
            expiry,
        )
        frame = await self._load_raw_candles(
            instrument_key,
            request_from_date,
            request_to_date,
            require_open_interest=True,
        )
        if self._candle_archives is None:
            cached_prices = self._shared_price_cache.get(shared_key)
            if cached_prices is not None:
                return cached_prices.copy()

        if self.timeframe == "1m":
            frame.index = frame.index + timedelta(minutes=1)
        elif self.timeframe != "1d":
            frame = frame.resample(
                self.rule,
                origin="start_day",
                offset="9h15min",
                label="right",
                closed="left",
            ).agg(
                {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum", "oi": "last"}
            ).dropna(subset=["close"])
        prices = pd.to_numeric(frame["close"], errors="coerce").dropna()
        if prices.empty:
            raise HistoricalMarketDataError(
                f"Upstox returned no usable close prices for contract {instrument_key}."
            )
        self._shared_price_cache[shared_key] = prices.copy()
        return prices

    async def _get_candles(
        self,
        encoded_key: str,
        interval: str,
        from_date: date,
        to_date: date,
    ) -> list[list[Any]]:
        # Contract keys for expired instruments have an expiry suffix; use the
        # expired endpoint for them, and the standard endpoint for current keys.
        is_expired = len(encoded_key.split("%7C")) >= 3 or len(encoded_key.split("|")) >= 3
        candles: list[list[Any]] = []
        chunk_start = from_date
        current_date = datetime.now(IST).date()
        while chunk_start <= to_date:
            chunk_end = min(to_date, chunk_start + timedelta(days=27))
            chunk_candles = None
            if callable(self._candle_chunk_loader):
                chunk_candles = await self._candle_chunk_loader(
                    encoded_key,
                    interval,
                    chunk_start,
                    chunk_end,
                )
            if chunk_candles is not None:
                candles.extend(chunk_candles)
                chunk_start = chunk_end + timedelta(days=1)
                continue

            # Upstox's historical-candle endpoint does not return candles for the current trading day.
            # When requesting today's candles for an active instrument, fetch from the intraday endpoint.
            if not is_expired and chunk_start == current_date and interval in ("1minute", "30minute"):
                endpoint = f"/historical-candle/intraday/{encoded_key}/{interval}"
                try:
                    data = await self._get(endpoint)
                    chunk_candles = data.get("candles", [])
                except HistoricalMarketDataError as exc:
                    if not callable(self._candle_chunk_saver):
                        raise HistoricalMarketDataError(
                            f"Upstox intraday candle request failed for {chunk_start} ({interval}): {exc}"
                        ) from exc
                    await self._candle_chunk_saver(
                        encoded_key,
                        interval,
                        chunk_start,
                        chunk_end,
                        [],
                        str(exc),
                    )
                    chunk_start = chunk_end + timedelta(days=1)
                    continue
                candles.extend(chunk_candles)
                if callable(self._candle_chunk_saver):
                    await self._candle_chunk_saver(
                        encoded_key,
                        interval,
                        chunk_start,
                        chunk_end,
                        chunk_candles,
                        None,
                    )
                chunk_start = chunk_end + timedelta(days=1)
                continue

            if not is_expired and chunk_start < current_date <= chunk_end and interval in ("1minute", "30minute"):
                chunk_candles = []
                hist_end = current_date - timedelta(days=1)
                try:
                    hist_endpoint = (
                        f"/historical-candle/{encoded_key}/{interval}/"
                        f"{hist_end.isoformat()}/{chunk_start.isoformat()}"
                    )
                    hist_data = await self._get(hist_endpoint)
                    chunk_candles.extend(hist_data.get("candles", []))
                except HistoricalMarketDataError:
                    pass
                try:
                    intra_endpoint = f"/historical-candle/intraday/{encoded_key}/{interval}"
                    intra_data = await self._get(intra_endpoint)
                    chunk_candles.extend(intra_data.get("candles", []))
                except HistoricalMarketDataError:
                    pass
                candles.extend(chunk_candles)
                if callable(self._candle_chunk_saver):
                    await self._candle_chunk_saver(
                        encoded_key,
                        interval,
                        chunk_start,
                        chunk_end,
                        chunk_candles,
                        None,
                    )
                chunk_start = chunk_end + timedelta(days=1)
                continue

            if is_expired:
                endpoint = (
                    f"/expired-instruments/historical-candle/{encoded_key}/{interval}/"
                    f"{chunk_end.isoformat()}/{chunk_start.isoformat()}"
                )
            else:
                endpoint = (
                    f"/historical-candle/{encoded_key}/{interval}/"
                    f"{chunk_end.isoformat()}/{chunk_start.isoformat()}"
                )
            try:
                data = await self._get(endpoint)
            except HistoricalMarketDataError as exc:
                if not callable(self._candle_chunk_saver):
                    raise HistoricalMarketDataError(
                        f"Upstox candle request failed for {chunk_start} to {chunk_end} "
                        f"({interval}): {exc}"
                    ) from exc
                await self._candle_chunk_saver(
                    encoded_key,
                    interval,
                    chunk_start,
                    chunk_end,
                    [],
                    str(exc),
                )
                chunk_start = chunk_end + timedelta(days=1)
                continue
            chunk_candles = data.get("candles", [])
            candles.extend(chunk_candles)
            if callable(self._candle_chunk_saver):
                await self._candle_chunk_saver(
                    encoded_key,
                    interval,
                    chunk_start,
                    chunk_end,
                    chunk_candles,
                    None,
                )
            chunk_start = chunk_end + timedelta(days=1)
        return candles

    @staticmethod
    def _to_ist_timestamp(timestamp: pd.Timestamp) -> pd.Timestamp:
        result = pd.Timestamp(timestamp)
        if result.tzinfo is None:
            return result.tz_localize(IST)
        return result.tz_convert(IST)
