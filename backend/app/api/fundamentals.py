"""Upstox instrument discovery, fundamentals, quotes, and news."""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Query

from backend.app.core.config import PROJECT_ROOT, settings

router = APIRouter()
logger = logging.getLogger(__name__)

UPSTOX_BASE_URL = "https://api.upstox.com/v2"
CATALOG_TTL = timedelta(hours=24)
CATALOG_FILES = {
    "instruments": (
        "https://assets.upstox.com/market-quote/instruments/exchange/complete.json.gz",
        PROJECT_ROOT / "complete.json.gz",
    ),
    "mutual_funds": (
        "https://assets.upstox.com/market-quote/instruments/exchange/mf-instruments.json.gz",
        PROJECT_ROOT / "mf-instruments.json.gz",
    ),
}

_catalog: list[dict[str, Any]] | None = None
_catalog_loaded_at: datetime | None = None
_mutual_funds: list[dict[str, Any]] | None = None
_catalog_lock = asyncio.Lock()

FUNDAMENTAL_ENDPOINTS = {
    "profile": "profile",
    "key_ratios": "key-ratios",
    "balance_sheet": "balance-sheet",
    "cash_flow": "cash-flow",
    "income_statement": "income-statement",
    "share_holdings": "share-holdings",
    "corporate_actions": "corporate-actions",
    "competitors": "competitors",
}

MARKET_NEWS_STOCKS = [
    "RELIANCE", "HDFCBANK", "ICICIBANK", "INFY", "TCS", "ITC", "SBIN",
    "BHARTIARTL", "LT", "AXISBANK", "KOTAKBANK", "BAJFINANCE", "MARUTI",
    "TITAN", "SUNPHARMA", "TATASTEEL", "WIPRO", "HCLTECH", "ADANIENT",
    "ONGC", "NTPC", "POWERGRID", "ULTRACEMCO", "ASIANPAINT", "M&M", "ETERNAL",
]


class UpstoxDataError(RuntimeError):
    """Raised when an Upstox data request fails."""


def instrument_category(instrument: dict[str, Any]) -> str:
    if instrument.get("_catalog_type") == "mutual_fund":
        return "mutual_funds"

    segment = str(instrument.get("segment") or "").upper()
    if segment.endswith("_EQ"):
        return "stocks"
    if segment.endswith("_INDEX") or segment in {"GLOBAL_INDEX", "GLOBAL_INDICATOR"}:
        return "indices"
    if "CURR" in segment or segment.startswith(("BCD_", "NCD_")):
        return "currencies"
    if "COM" in segment or segment.startswith("MCX_"):
        return "commodities"
    if segment.endswith("_FO"):
        return "derivatives"
    return "other"


def _read_catalog_bytes(content: bytes, source: str) -> list[dict[str, Any]]:
    try:
        records = json.loads(gzip.decompress(content))
    except (OSError, EOFError, zlib.error, json.JSONDecodeError) as exc:
        raise UpstoxDataError(f"Upstox returned an invalid {source} instrument file.") from exc
    if not isinstance(records, list):
        raise UpstoxDataError(f"Upstox returned an invalid {source} instrument catalog.")
    return [record for record in records if isinstance(record, dict)]


async def _load_catalog_file(name: str) -> list[dict[str, Any]]:
    url, local_path = CATALOG_FILES[name]
    if local_path.is_file():
        modified_at = datetime.fromtimestamp(local_path.stat().st_mtime, timezone.utc)
        if datetime.now(timezone.utc) - modified_at < timedelta(hours=24):
            try:
                return _read_catalog_bytes(local_path.read_bytes(), name)
            except UpstoxDataError:
                logger.warning("Ignoring invalid local Upstox %s catalog.", name)

    try:
        async with httpx.AsyncClient(timeout=45.0, follow_redirects=True) as client:
            response = await client.get(url)
        response.raise_for_status()
        return _read_catalog_bytes(response.content, name)
    except (httpx.HTTPError, UpstoxDataError) as exc:
        if local_path.is_file():
            logger.warning("Using stale local Upstox %s catalog after refresh failed: %s", name, exc)
            return _read_catalog_bytes(local_path.read_bytes(), name)
        raise UpstoxDataError(f"Could not load the Upstox {name} instrument catalog.") from exc


async def load_catalog(include_mutual_funds: bool = False) -> list[dict[str, Any]]:
    global _catalog, _catalog_loaded_at, _mutual_funds

    async with _catalog_lock:
        now = datetime.now(timezone.utc)
        if _catalog is None or _catalog_loaded_at is None or now - _catalog_loaded_at >= CATALOG_TTL:
            _catalog = await _load_catalog_file("instruments")
            _catalog_loaded_at = now
            _mutual_funds = None

        if include_mutual_funds and _mutual_funds is None:
            _mutual_funds = [
                {**instrument, "_catalog_type": "mutual_fund"}
                for instrument in await _load_catalog_file("mutual_funds")
            ]

        return _catalog + (_mutual_funds or [] if include_mutual_funds else [])


def _matches_category(instrument: dict[str, Any], category: str) -> bool:
    return category == "all" or instrument_category(instrument) == category


def _instrument_response(instrument: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": instrument.get("name") or instrument.get("short_name") or instrument.get("trading_symbol"),
        "short_name": instrument.get("short_name"),
        "trading_symbol": instrument.get("trading_symbol"),
        "instrument_key": instrument.get("instrument_key"),
        "isin": instrument.get("isin"),
        "exchange": instrument.get("exchange"),
        "segment": instrument.get("segment"),
        "instrument_type": instrument.get("instrument_type"),
        "category": instrument_category(instrument),
        "expiry": instrument.get("expiry"),
        "strike_price": instrument.get("strike_price"),
        "lot_size": instrument.get("lot_size"),
        "last_price": instrument.get("last_price"),
        "last_price_date": instrument.get("last_price_date"),
        "scheme_type": instrument.get("scheme_type"),
        "plan": instrument.get("plan"),
    }


async def _upstox_get(path: str, params: dict[str, Any] | None = None) -> Any:
    if not settings.UPSTOX_ACCESS_TOKEN:
        raise UpstoxDataError(
            "UPSTOX_ACCESS_TOKEN is not configured. Add a valid Upstox access token to the backend .env file."
        )

    try:
        async with httpx.AsyncClient(
            base_url=UPSTOX_BASE_URL,
            timeout=25.0,
            headers={
                "Authorization": f"Bearer {settings.UPSTOX_ACCESS_TOKEN}",
                "Accept": "application/json",
            },
        ) as client:
            response = await client.get(path, params=params)
    except httpx.HTTPError as exc:
        raise UpstoxDataError("Could not connect to the Upstox API.") from exc

    try:
        payload = response.json()
    except ValueError as exc:
        raise UpstoxDataError(
            f"Upstox returned a non-JSON response (HTTP {response.status_code})."
        ) from exc

    if not isinstance(payload, dict):
        raise UpstoxDataError(f"Upstox returned an invalid response (HTTP {response.status_code}).")
    if response.status_code >= 400 or payload.get("status") != "success":
        detail = payload.get("errors") or payload.get("message") or payload.get("error")
        raise UpstoxDataError(
            f"Upstox data request failed (HTTP {response.status_code}): {detail or 'unknown error'}"
        )
    return payload.get("data")


def _news_items(data: Any) -> list[dict[str, Any]]:
    if not isinstance(data, dict):
        return []
    articles: dict[str, dict[str, Any]] = {}
    for instrument_key, items in data.items():
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            article = {
                "heading": item.get("heading"),
                "summary": item.get("summary"),
                "thumbnail": item.get("thumbnail"),
                "article_link": item.get("article_link"),
                "published_time": item.get("published_time"),
                "instrument_key": instrument_key,
            }
            identity = str(article["article_link"] or article["heading"] or "")
            if identity:
                articles.setdefault(identity, article)
    return sorted(
        articles.values(),
        key=lambda item: int(item.get("published_time") or 0),
        reverse=True,
    )


async def _fetch_section(path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        return {"data": await _upstox_get(path, params), "error": None}
    except UpstoxDataError as exc:
        return {"data": None, "error": str(exc)}


@router.get("/instruments")
async def search_instruments(
    query: str = Query("", max_length=50),
    category: str = Query("stocks"),
    exchange: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(30, ge=1, le=100),
):
    """Search and page through Upstox's daily instrument universe."""
    categories = {
        "all", "stocks", "indices", "commodities", "derivatives",
        "currencies", "mutual_funds", "other",
    }
    if category not in categories:
        raise HTTPException(status_code=400, detail=f"Unsupported instrument category: {category}")

    try:
        records = await load_catalog(include_mutual_funds=category in {"all", "mutual_funds"})
    except UpstoxDataError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    normalized_query = query.strip().casefold()
    normalized_exchange = exchange.strip().upper() if exchange else None
    results = []
    for instrument in records:
        if not _matches_category(instrument, category):
            continue
        if normalized_exchange and str(instrument.get("exchange") or "").upper() != normalized_exchange:
            continue
        if normalized_query and not any(
            normalized_query in str(instrument.get(field) or "").casefold()
            for field in ("name", "short_name", "trading_symbol", "instrument_key", "isin")
        ):
            continue
        if instrument.get("instrument_key"):
            results.append(instrument)

    results.sort(key=lambda item: (
        str(item.get("name") or item.get("trading_symbol") or "").casefold(),
        str(item.get("trading_symbol") or "").casefold(),
        str(item.get("exchange") or ""),
    ))
    start = (page - 1) * page_size
    return {
        "items": [_instrument_response(item) for item in results[start:start + page_size]],
        "total": len(results),
        "page": page,
        "page_size": page_size,
        "page_count": (len(results) + page_size - 1) // page_size,
        "catalog_updated_at": _catalog_loaded_at.isoformat() if _catalog_loaded_at else None,
    }


@router.get("/details")
async def get_instrument_details(instrument_key: str = Query(..., min_length=3, max_length=120)):
    include_mutual_funds = instrument_key.split("|", 1)[0].upper().endswith("_MF")
    try:
        records = await load_catalog(include_mutual_funds=include_mutual_funds)
    except UpstoxDataError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    instrument = next(
        (item for item in records if item.get("instrument_key") == instrument_key),
        None,
    )
    if not instrument:
        raise HTTPException(status_code=404, detail="Instrument was not found in the current Upstox catalog.")

    company_isin = instrument.get("isin") if instrument_category(instrument) == "stocks" else None
    quote_task = _fetch_section("/market-quote/quotes", {"instrument_key": instrument_key})
    news_task = _fetch_section(
        "/news",
        {"category": "instrument_keys", "instrument_keys": instrument_key, "page_number": 1, "page_size": 30},
    )

    fundamentals: dict[str, Any] = {}
    if company_isin:
        endpoint_tasks = {
            name: _fetch_section(
                f"/fundamentals/{company_isin}/{endpoint}",
                (
                    {"type": "consolidated", "fs": "true", "time_period": "yearly"}
                    if name == "income_statement"
                    else {"type": "consolidated", "fs": "true"}
                    if name in {"balance_sheet", "cash_flow"}
                    else None
                ),
            )
            for name, endpoint in FUNDAMENTAL_ENDPOINTS.items()
        }
        names = list(endpoint_tasks)
        values = await asyncio.gather(quote_task, news_task, *endpoint_tasks.values())
        quote, news = values[:2]
        fundamentals = dict(zip(names, values[2:]))
    else:
        quote, news = await asyncio.gather(quote_task, news_task)

    return {
        "instrument": _instrument_response(instrument),
        "quote": quote,
        "fundamentals": fundamentals,
        "news": {
            "data": _news_items(news.get("data")),
            "error": news.get("error"),
        },
        "fundamentals_supported": bool(company_isin),
        "fundamentals_notice": (
            None if company_isin else "Company financial fundamentals are available only for supported equity instruments with an ISIN."
        ),
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/market-news")
async def get_market_news():
    """Aggregate recent Upstox news for a broad, documented instrument-key watchlist."""
    try:
        records = await load_catalog()
    except UpstoxDataError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    index_keys = [
        str(item["instrument_key"])
        for item in records
        if item.get("segment") in {"NSE_INDEX", "BSE_INDEX"}
        and item.get("instrument_key")
    ][:4]
    equities = {
        str(item.get("trading_symbol") or "").upper(): str(item["instrument_key"])
        for item in records
        if item.get("segment") == "NSE_EQ" and item.get("instrument_key")
    }
    keys = list(dict.fromkeys(index_keys + [
        equities[symbol] for symbol in MARKET_NEWS_STOCKS if symbol in equities
    ]))[:30]
    if not keys:
        raise HTTPException(status_code=502, detail="No instruments are available for the Upstox market-news request.")

    try:
        data = await _upstox_get(
            "/news",
            {
                "category": "instrument_keys",
                "instrument_keys": ",".join(keys),
                "page_number": 1,
                "page_size": 100,
            },
        )
    except UpstoxDataError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {
        "articles": _news_items(data),
        "coverage": "Recent news for popular NSE indices and liquid NSE equities",
        "instrument_count": len(keys),
        "lookback_days": 7,
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
    }
