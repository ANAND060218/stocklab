"""
Market Data API Router
Endpoints for instruments, candles, indicators, and option chain data.
Supports automatic real market data fetching via Yahoo Finance.
"""

from datetime import date, datetime, timezone
import json
from typing import Optional, List, Dict, Any
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from pydantic import BaseModel, Field
import pandas as pd
import numpy as np
import yfinance as yf

from backend.app.core.db import get_db
from backend.app.core.config import settings
from backend.app.core.workers import (
    WorkPriority,
    WorkQueueFull,
    run_cpu_task,
    run_io_task,
)
from backend.app.models import Instrument, Candle, TimeframeEnum
from backend.app.indicators import (
    calculate_indicator_series,
    indicator_data_status,
    indicator_output_labels,
    indicator_registry,
    normalize_indicator_settings,
)
from backend.app.market_data.upstox_derivatives import (
    INDEX_SYMBOLS,
    HistoricalMarketDataError,
    UpstoxDerivativesData,
    attach_index_futures_candles,
)

router = APIRouter()

IST_OFFSET_SEC = int(5.5 * 3600)  # 19800s to align chart axis with Indian Standard Time

SYMBOL_MAP = {
    # Indices
    "NIFTY 50": "^NSEI",
    "NIFTY": "^NSEI",
    "^NSEI": "^NSEI",
    "BANK NIFTY": "^NSEBANK",
    "BANKNIFTY": "^NSEBANK",
    "^NSEBANK": "^NSEBANK",
    "SENSEX": "^BSESN",
    "^BSESN": "^BSESN",
    "FIN NIFTY": "NIFTY_FIN_SERVICE.NS",
    
    # Popular Stocks
    "RELIANCE": "RELIANCE.NS",
    "HDFCBANK": "HDFCBANK.NS",
    "ICICIBANK": "ICICIBANK.NS",
    "BHARTIARTL": "BHARTIARTL.NS",
    "TCS": "TCS.NS",
    "INFY": "INFY.NS",
    "SBIN": "SBIN.NS",
    "LT": "LT.NS",
    "AXISBANK": "AXISBANK.NS",
    "KOTAKBANK": "KOTAKBANK.NS",
    "BAJFINANCE": "BAJFINANCE.NS",
    "MARUTI": "MARUTI.NS",
    "TITAN": "TITAN.NS",
    "SUNPHARMA": "SUNPHARMA.NS",
    "ITC": "ITC.NS",
    "TATASTEEL": "TATASTEEL.NS",
}


def _calculate_candle_indicators_worker(
    candles: pd.DataFrame,
    requested_settings: list[dict[str, Any]],
):
    profiles: Dict[str, Any] = {}
    calculated = calculate_indicator_series(
        candles,
        requested_settings,
        include_defaults=False,
        profile_snapshots=profiles,
    )
    compatibility = calculate_indicator_series(
        candles,
        [
            {"type": "EMA", "period": 9},
            {"type": "EMA", "period": 21},
            {"type": "RSI", "period": 14},
            {"type": "SUPERTREND", "period": 10, "multiplier": 3},
        ],
        include_defaults=False,
    )
    return profiles, calculated, compatibility


def _calculate_chart_indicators_worker(
    candles: pd.DataFrame,
    requested_settings: list[dict[str, Any]],
):
    profiles: Dict[str, Any] = {}
    calculated = calculate_indicator_series(
        candles,
        requested_settings,
        include_defaults=False,
        profile_snapshots=profiles,
    )
    return profiles, calculated


DEFAULT_INSTRUMENTS = [
    {"id": 1, "symbol": "NIFTY 50", "name": "Nifty 50 Index", "instrument_type": "INDEX", "exchange": "NSE", "lot_size": 25, "is_active": True},
    {"id": 2, "symbol": "BANK NIFTY", "name": "Bank Nifty Index", "instrument_type": "INDEX", "exchange": "NSE", "lot_size": 15, "is_active": True},
    {"id": 3, "symbol": "SENSEX", "name": "BSE Sensex Index", "instrument_type": "INDEX", "exchange": "BSE", "lot_size": 10, "is_active": True},
    {"id": 4, "symbol": "FIN NIFTY", "name": "Fin Nifty Index", "instrument_type": "INDEX", "exchange": "NSE", "lot_size": 25, "is_active": True},
    {"id": 5, "symbol": "RELIANCE", "name": "Reliance Industries Ltd", "instrument_type": "EQUITY", "exchange": "NSE", "lot_size": 1, "is_active": True},
    {"id": 6, "symbol": "HDFCBANK", "name": "HDFC Bank Ltd", "instrument_type": "EQUITY", "exchange": "NSE", "lot_size": 1, "is_active": True},
    {"id": 7, "symbol": "ICICIBANK", "name": "ICICI Bank Ltd", "instrument_type": "EQUITY", "exchange": "NSE", "lot_size": 1, "is_active": True},
    {"id": 8, "symbol": "BHARTIARTL", "name": "Bharti Airtel Ltd", "instrument_type": "EQUITY", "exchange": "NSE", "lot_size": 1, "is_active": True},
    {"id": 9, "symbol": "TCS", "name": "Tata Consultancy Services Ltd", "instrument_type": "EQUITY", "exchange": "NSE", "lot_size": 1, "is_active": True},
    {"id": 10, "symbol": "INFY", "name": "Infosys Ltd", "instrument_type": "EQUITY", "exchange": "NSE", "lot_size": 1, "is_active": True},
    {"id": 11, "symbol": "SBIN", "name": "State Bank of India", "instrument_type": "EQUITY", "exchange": "NSE", "lot_size": 1, "is_active": True},
    {"id": 12, "symbol": "LT", "name": "Larsen & Toubro Ltd", "instrument_type": "EQUITY", "exchange": "NSE", "lot_size": 1, "is_active": True},
    {"id": 13, "symbol": "AXISBANK", "name": "Axis Bank Ltd", "instrument_type": "EQUITY", "exchange": "NSE", "lot_size": 1, "is_active": True},
    {"id": 14, "symbol": "KOTAKBANK", "name": "Kotak Mahindra Bank Ltd", "instrument_type": "EQUITY", "exchange": "NSE", "lot_size": 1, "is_active": True},
    {"id": 15, "symbol": "BAJFINANCE", "name": "Bajaj Finance Ltd", "instrument_type": "EQUITY", "exchange": "NSE", "lot_size": 1, "is_active": True},
    {"id": 16, "symbol": "MARUTI", "name": "Maruti Suzuki India Ltd", "instrument_type": "EQUITY", "exchange": "NSE", "lot_size": 1, "is_active": True},
    {"id": 17, "symbol": "TITAN", "name": "Titan Company Ltd", "instrument_type": "EQUITY", "exchange": "NSE", "lot_size": 1, "is_active": True},
    {"id": 18, "symbol": "SUNPHARMA", "name": "Sun Pharmaceutical Industries", "instrument_type": "EQUITY", "exchange": "NSE", "lot_size": 1, "is_active": True},
    {"id": 19, "symbol": "ITC", "name": "ITC Ltd", "instrument_type": "EQUITY", "exchange": "NSE", "lot_size": 1, "is_active": True},
    {"id": 20, "symbol": "TATASTEEL", "name": "Tata Steel Ltd", "instrument_type": "EQUITY", "exchange": "NSE", "lot_size": 1, "is_active": True},
]


class InstrumentResponse(BaseModel):
    id: int
    symbol: str
    name: Optional[str]
    instrument_type: str
    exchange: str
    lot_size: int
    is_active: bool

    class Config:
        from_attributes = True


class CandleResponse(BaseModel):
    time: int  # Unix timestamp in seconds for Lightweight Charts
    session_id: Optional[str] = None
    open: float
    high: float
    low: float
    close: float
    volume: float
    ema9: Optional[float] = None
    ema21: Optional[float] = None
    supertrend: Optional[float] = None
    rsi: Optional[float] = None
    indicator_values: Dict[str, Optional[float]] = Field(default_factory=dict)


class InstrumentListResponse(BaseModel):
    instruments: List[InstrumentResponse]
    total: int


class CandleListResponse(BaseModel):
    candles: List[CandleResponse]
    symbol: str
    timeframe: str
    indicators: Dict[str, Any]
    indicator_status: List[Dict[str, str]] = Field(default_factory=list)
    indicator_profiles: Dict[str, Any] = Field(default_factory=dict)
    data_provenance: Dict[str, Any] = Field(default_factory=dict)


class ChartIndicatorCandle(BaseModel):
    time: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


class ChartIndicatorRequest(BaseModel):
    candles: List[ChartIndicatorCandle] = Field(max_length=5000)
    indicator_config: List[Dict[str, Any]]
    time_offset_seconds: int = Field(default=0, ge=-86400, le=86400)


@router.get("/indicators/registry")
async def get_indicator_registry():
    """Return parameter and output metadata for the shared indicator engine."""
    return indicator_registry()


@router.post("/indicators/calculate")
async def calculate_chart_indicators(request: ChartIndicatorRequest):
    """Calculate configured indicators from the OHLCV candles displayed by a chart."""
    try:
        requested_settings = normalize_indicator_settings(request.indicator_config)
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid indicator configuration: {exc}",
        ) from exc

    chart_times = [candle.time for candle in request.candles]
    if any(current <= previous for previous, current in zip(chart_times, chart_times[1:])):
        raise HTTPException(
            status_code=400,
            detail="Chart candles must be ordered by strictly increasing timestamps.",
        )

    if request.candles:
        actual_times = [time - request.time_offset_seconds for time in chart_times]
        index = pd.to_datetime(actual_times, unit="s", utc=True).tz_convert("Asia/Kolkata")
        candles = pd.DataFrame(
            [
                {
                    "open": candle.open,
                    "high": candle.high,
                    "low": candle.low,
                    "close": candle.close,
                    "volume": candle.volume,
                }
                for candle in request.candles
            ],
            index=index,
        )
    else:
        candles = pd.DataFrame(
            columns=["open", "high", "low", "close", "volume"],
            index=pd.DatetimeIndex([], tz="Asia/Kolkata"),
        )

    try:
        profiles, calculated = await run_cpu_task(
            _calculate_chart_indicators_worker,
            candles,
            requested_settings,
            priority=WorkPriority.NORMAL,
        )
    except WorkQueueFull as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    volume_available = bool(
        len(candles)
        and (pd.to_numeric(candles["volume"], errors="coerce").fillna(0) > 0).any()
    )
    volume_dependent_types = {
        "VWAP", "ANCHORED_VWAP", "VWMA", "OBV", "MFI", "CMF", "ADL",
        "VOLUME_ROC", "VOLUME_SMA", "VOLUME_EMA", "RVOL", "VOLUME_PROFILE",
    }
    statuses = indicator_data_status(requested_settings)
    if not volume_available:
        for status in statuses:
            if status["type"] in volume_dependent_types:
                status["status"] = "unavailable"
                status["message"] = "This chart has no positive-volume candles for this indicator."

    indicator_series = []
    for setting in requested_settings:
        if not setting["enabled"]:
            continue
        if not volume_available and setting["type"] in volume_dependent_types:
            continue
        for name in indicator_output_labels(setting):
            values = calculated.get(name)
            if values is None:
                continue
            points = [
                {
                    "time": int(timestamp.timestamp()) + request.time_offset_seconds,
                    "value": round(float(values.loc[timestamp]), 6),
                }
                for timestamp in candles.index
                if timestamp in values.index
                and pd.notna(values.loc[timestamp])
                and np.isfinite(values.loc[timestamp])
            ]
            indicator_series.append({
                "name": name,
                "color": setting["color"],
                "histogram": setting["type"] == "AWESOME" or "Histogram" in name,
                "points": points,
                "timeScaleTimes": chart_times,
            })

    return {
        "indicator_config": requested_settings,
        "indicator_series": indicator_series,
        "indicator_status": statuses,
        "indicator_profiles": profiles,
    }


@router.get("/instruments", response_model=InstrumentListResponse)
async def list_instruments(
    instrument_type: Optional[str] = Query(None),
    is_active: bool = Query(True),
    db: AsyncSession = Depends(get_db)
):
    """List all available instruments."""
    query = select(Instrument).where(Instrument.is_active == is_active)
    if instrument_type:
        query = query.where(Instrument.instrument_type == instrument_type)
    result = await db.execute(query)
    instruments = result.scalars().all()

    if not instruments:
        items = [InstrumentResponse(**inst) for inst in DEFAULT_INSTRUMENTS]
        return InstrumentListResponse(instruments=items, total=len(items))

    return InstrumentListResponse(
        instruments=[InstrumentResponse.model_validate(i) for i in instruments],
        total=len(instruments)
    )


@router.get("/instruments/{symbol}", response_model=InstrumentResponse)
async def get_instrument(symbol: str, db: AsyncSession = Depends(get_db)):
    """Get instrument by symbol."""
    norm_symbol = symbol.upper().replace("%20", " ")
    for inst in DEFAULT_INSTRUMENTS:
        if inst["symbol"].upper() == norm_symbol:
            return InstrumentResponse(**inst)

    query = select(Instrument).where(Instrument.symbol == norm_symbol)
    result = await db.execute(query)
    instrument = result.scalar_one_or_none()

    if not instrument:
        return InstrumentResponse(
            id=99,
            symbol=norm_symbol,
            name=norm_symbol,
            instrument_type="EQUITY",
            exchange="NSE",
            lot_size=1,
            is_active=True
        )

    return InstrumentResponse.model_validate(instrument)


@router.get("/candles/{symbol}", response_model=CandleListResponse)
async def get_candles(
    symbol: str,
    timeframe: str = Query("5m", description="1m, 5m, 15m, 1h, 1d"),
    days: int = Query(7, le=60),
    indicator_config: Optional[str] = Query(None),
):
    """
    Get real historical and recent candles with computed indicators for TradingView chart.
    """
    clean_sym = symbol.upper().replace("%20", " ")
    try:
        requested_settings = (
            normalize_indicator_settings(json.loads(indicator_config))
            if indicator_config is not None
            else normalize_indicator_settings(None)
        )
    except (ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid indicator configuration: {exc}") from exc
    mapped_symbol = SYMBOL_MAP.get(clean_sym, clean_sym)
    if not mapped_symbol.endswith(".NS") and not mapped_symbol.startswith("^"):
        mapped_symbol = f"{clean_sym}.NS"

    requested_timeframe = timeframe.lower()
    if requested_timeframe not in {"1m", "3m", "5m", "10m", "15m", "30m", "1h", "1d"}:
        requested_timeframe = "5m"
    tf_yf = requested_timeframe
    if tf_yf in {"3m", "10m"}:
        tf_yf = "5m"

    try:
        needs_rvol_history = any(
            item["type"] == "RVOL" and item["enabled"] for item in requested_settings
        )
        fetch_days = 60 if needs_rvol_history else days
        from backend.app.market_data.upstox_history import (
            get_historical_candles,
            get_intraday_candles,
            has_instrument_key,
        )
        if settings.UPSTOX_ACCESS_TOKEN and has_instrument_key(clean_sym):
            if days == 1:
                df = await get_intraday_candles(clean_sym, requested_timeframe)
                if df.empty:
                    recent_history = await get_historical_candles(
                        clean_sym,
                        requested_timeframe,
                        7,
                    )
                    latest_session = recent_history.index[-1].date()
                    df = recent_history.loc[recent_history.index.date == latest_session]
            else:
                df = await get_historical_candles(clean_sym, requested_timeframe, fetch_days)
                intraday_df = await get_intraday_candles(clean_sym, requested_timeframe)
                if not intraday_df.empty:
                    df = pd.concat([df, intraday_df])
                    df = df.loc[~df.index.duplicated(keep="last")].sort_index()
            candle_provider = "Upstox Historical Candle Data V3"
            fallback_reason = None
        else:
            period_str = f"{fetch_days}d" if fetch_days <= 60 else "60d"
            df = await run_io_task(
                yf.download, mapped_symbol, period=period_str, interval=tf_yf, progress=False
            )
            if df.empty and mapped_symbol.endswith(".NS"):
                df = await run_io_task(
                    yf.download,
                    mapped_symbol.replace(".NS", ""),
                    period=period_str,
                    interval=tf_yf,
                    progress=False,
                )
            candle_provider = "Yahoo Finance via yfinance"
            fallback_reason = (
                "No UPSTOX_ACCESS_TOKEN is configured."
                if not settings.UPSTOX_ACCESS_TOKEN
                else f"No Upstox instrument key is configured for {clean_sym}."
            )

        if df.empty:
            raise HTTPException(status_code=404, detail=f"No candle data found for {symbol}")

        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        df.columns = [c.lower() for c in df.columns]
        volume_source = "Underlying candle volume"
        volume_fallback_error = None
        if clean_sym in INDEX_SYMBOLS:
            df = attach_index_futures_candles(df, None)
            volume_source = df.attrs["indicator_volume_source"]
        if clean_sym in INDEX_SYMBOLS and candle_provider == "Upstox Historical Candle Data V3":
            derivative_data = None
            try:
                derivative_data = UpstoxDerivativesData(
                    access_token=settings.UPSTOX_ACCESS_TOKEN,
                    symbol=clean_sym,
                    from_date=str(df.index[0].date()),
                    to_date=str(df.index[-1].date()),
                    timeframe=requested_timeframe,
                )
                futures_candles = await derivative_data.get_futures_candles(df.index)
                df = attach_index_futures_candles(df, futures_candles)
                volume_source = df.attrs["indicator_volume_source"]
            except HistoricalMarketDataError as exc:
                volume_fallback_error = str(exc)
            finally:
                if derivative_data is not None:
                    await derivative_data.close()
        elif clean_sym in INDEX_SYMBOLS:
            volume_fallback_error = (
                "Upstox index futures OHLCV was not mixed with non-Upstox underlying candles."
            )

        c = df["close"]
        indicator_profiles: Dict[str, Any] = {}
        indicator_profiles, calculated_indicators, compatibility_values = await run_cpu_task(
            _calculate_candle_indicators_worker,
            df,
            requested_settings,
            priority=WorkPriority.NORMAL,
        )
        indicator_statuses = indicator_data_status(
            requested_settings,
            volume_source=volume_source,
            volume_warning=volume_fallback_error,
        )
        settings_by_id = {item["id"]: item for item in requested_settings}
        for status in indicator_statuses:
            if status["type"] != "RVOL":
                continue
            setting = settings_by_id[status["id"]]
            rvol_values = calculated_indicators.get(f"Relative Volume ({setting['period']})")
            if rvol_values is None or rvol_values.empty or pd.isna(rvol_values.iloc[-1]):
                status["status"] = "insufficient_history"
                status["message"] = (
                    f"RVOL needs {setting['period']} prior completed sessions at the same clock time; "
                    "the provider returned insufficient matching candle history."
                )
        ema9 = compatibility_values["EMA 9"]
        ema21 = compatibility_values["EMA 21"]
        rsi = compatibility_values["RSI (14)"]
        supertrend = compatibility_values["Supertrend (10, 3)"]

        candles = []
        response_indices = range(len(df))
        if needs_rvol_history and isinstance(df.index, pd.DatetimeIndex) and len(df.index):
            visible_from = df.index[-1] - pd.Timedelta(days=days)
            response_indices = np.flatnonzero(df.index >= visible_from)
        for i in response_indices:
            idx = df.index[i]
            ts = int(idx.timestamp()) + IST_OFFSET_SEC
            candles.append(CandleResponse(
                time=ts,
                session_id=str(idx.date()) if isinstance(idx, pd.Timestamp) else None,
                open=round(float(df["open"].iloc[i]), 2),
                high=round(float(df["high"].iloc[i]), 2),
                low=round(float(df["low"].iloc[i]), 2),
                close=round(float(df["close"].iloc[i]), 2),
                volume=float(df["volume"].iloc[i]) if "volume" in df else 0.0,
                ema9=round(float(ema9.iloc[i]), 2) if pd.notna(ema9.iloc[i]) else None,
                ema21=round(float(ema21.iloc[i]), 2) if pd.notna(ema21.iloc[i]) else None,
                supertrend=round(float(supertrend.iloc[i]), 2) if pd.notna(supertrend.iloc[i]) else None,
                rsi=round(float(rsi.iloc[i]), 2) if pd.notna(rsi.iloc[i]) else None,
                indicator_values={
                    name: round(float(values.iloc[i]), 6)
                    if pd.notna(values.iloc[i]) and np.isfinite(values.iloc[i])
                    else None
                    for name, values in calculated_indicators.items()
                }
            ))

        latest_close = float(c.iloc[-1])
        prev_close = float(c.iloc[-2]) if len(c) > 1 else latest_close
        change = latest_close - prev_close
        change_pct = (change / prev_close) * 100.0 if prev_close != 0 else 0.0

        indicators_summary = {
            "ltp": round(latest_close, 2),
            "change": round(change, 2),
            "change_pct": round(change_pct, 2),
            "rsi": round(float(rsi.iloc[-1]), 1) if pd.notna(rsi.iloc[-1]) else None,
            "ema9": round(float(ema9.iloc[-1]), 2) if pd.notna(ema9.iloc[-1]) else None,
            "ema21": round(float(ema21.iloc[-1]), 2) if pd.notna(ema21.iloc[-1]) else None,
            "supertrend": round(float(supertrend.iloc[-1]), 2) if pd.notna(supertrend.iloc[-1]) else None,
            "status": "bullish" if latest_close > float(ema9.iloc[-1]) else "bearish"
        }
        indicators_summary["configured"] = {
            name: round(float(values.iloc[-1]), 6)
            for name, values in calculated_indicators.items()
            if len(values) and pd.notna(values.iloc[-1]) and np.isfinite(values.iloc[-1])
        }

        return CandleListResponse(
            candles=candles,
            symbol=clean_sym,
            timeframe=timeframe,
            indicators=indicators_summary,
            indicator_status=indicator_statuses,
            indicator_profiles=indicator_profiles,
            data_provenance={
                "source_type": "OHLCV",
                "provider": candle_provider,
                "retrieved_at": datetime.now(timezone.utc).isoformat(),
                "timestamp_timezone": str(df.index.tz) if isinstance(df.index, pd.DatetimeIndex) else None,
                "session_id_convention": "exchange-local calendar date from the provider candle timestamp",
                "is_approximation": volume_source != "Underlying candle volume",
                "fallback_reason": fallback_reason,
                "volume_source": volume_source,
                "volume_fallback_error": volume_fallback_error,
                "volume_is_approximation": volume_source != "Underlying candle volume",
            },
        )

    except WorkQueueFull as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Market data fetch error: {str(e)}")


@router.get("/quote/{symbol}")
async def get_quote(symbol: str):
    """Get latest live quote for symbol via Upstox V2 with fallback."""
    clean_sym = symbol.upper().replace("%20", " ")
    
    # 1. Try Upstox Gateway for instant live tick
    try:
        from backend.app.market_data.providers import UpstoxProvider
        upstox = UpstoxProvider()
        res = await upstox.get_quote(clean_sym)
        await upstox.close()
        if res and res.get("status") == "success":
            data = res.get("data", {})
            # Extract first quote item
            for k, val in data.items():
                if val and "last_price" in val:
                    ltp = float(val.get("last_price", 0.0))
                    change = float(val.get("net_change", 0.0) or 0.0)
                    ohlc = val.get("ohlc", {})
                    open_p = float(ohlc.get("open", ltp) or ltp)
                    high_p = float(ohlc.get("high", ltp) or ltp)
                    low_p = float(ohlc.get("low", ltp) or ltp)
                    pct = round((change / (ltp - change)) * 100.0, 2) if (ltp - change) > 0 else 0.0
                    return {
                        "symbol": clean_sym,
                        "ltp": round(ltp, 2),
                        "change": round(change, 2),
                        "change_pct": round(pct, 2),
                        "high": round(high_p, 2),
                        "low": round(low_p, 2),
                        "timestamp": val.get("timestamp", datetime.now().isoformat())
                    }
    except Exception as e:
        pass

    # 2. Fallback to Yahoo Finance
    mapped_symbol = SYMBOL_MAP.get(clean_sym, clean_sym)
    if not mapped_symbol.endswith(".NS") and not mapped_symbol.startswith("^"):
        mapped_symbol = f"{clean_sym}.NS"

    try:
        df = await run_io_task(
            yf.download, mapped_symbol, period="2d", interval="5m", progress=False
        )
        if df.empty:
            raise HTTPException(status_code=404, detail="Symbol not found")
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        df.columns = [c.lower() for c in df.columns]

        ltp = float(df["close"].iloc[-1])
        prev = float(df["close"].iloc[0])
        change = ltp - prev
        pct = (change / prev) * 100.0 if prev else 0.0

        return {
            "symbol": clean_sym,
            "ltp": round(ltp, 2),
            "change": round(change, 2),
            "change_pct": round(pct, 2),
            "high": round(float(df["high"].max()), 2),
            "low": round(float(df["low"].min()), 2),
            "timestamp": df.index[-1].isoformat()
        }
    except WorkQueueFull as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _quote_depth_snapshot(payload: Dict[str, Any], symbol: str) -> Dict[str, Any]:
    if payload.get("status") != "success":
        raise HTTPException(status_code=502, detail="Upstox did not return a successful market quote.")
    quote_data = payload.get("data")
    if not isinstance(quote_data, dict):
        raise HTTPException(status_code=502, detail="Upstox market quote has no instrument data.")
    quote = next(
        (item for item in quote_data.values() if isinstance(item, dict)),
        None,
    )
    if quote is None:
        raise HTTPException(status_code=502, detail="Upstox market quote has no quote record.")
    depth = quote.get("depth") or quote.get("market_depth")
    if not isinstance(depth, dict):
        raise HTTPException(
            status_code=503,
            detail="Upstox returned no order-book depth for this instrument.",
        )

    def levels(side: str) -> List[Dict[str, float]]:
        raw_levels = depth.get(side, [])
        if not isinstance(raw_levels, list):
            return []
        parsed = []
        for item in raw_levels:
            if not isinstance(item, dict):
                continue
            price = item.get("price")
            quantity = item.get("quantity")
            if price is None or quantity is None:
                continue
            try:
                price_value, quantity_value = float(price), float(quantity)
            except (TypeError, ValueError):
                continue
            if np.isfinite(price_value) and np.isfinite(quantity_value) and price_value >= 0 and quantity_value >= 0:
                parsed.append({"price": price_value, "quantity": quantity_value})
        return parsed

    bids = levels("buy")
    asks = levels("sell")
    if not bids or not asks:
        raise HTTPException(
            status_code=503,
            detail="Upstox quote did not include both bid and ask depth levels.",
        )
    bid_volume = sum(level["quantity"] for level in bids)
    ask_volume = sum(level["quantity"] for level in asks)
    total_volume = bid_volume + ask_volume
    return {
        "symbol": symbol,
        "timestamp": quote.get("timestamp") or quote.get("last_trade_time"),
        "bid_levels": bids,
        "ask_levels": asks,
        "bid_volume": bid_volume,
        "ask_volume": ask_volume,
        "imbalance": (bid_volume - ask_volume) / total_volume if total_volume > 0 else None,
        "bid_ask_ratio": bid_volume / ask_volume if ask_volume > 0 else None,
        "data_provenance": {
            "source_type": "ORDER_BOOK",
            "provider": "Upstox market quote",
            "aggregation": "sum of quantities across levels returned by Upstox",
            "is_approximation": False,
        },
    }


@router.get("/order-flow/{symbol}")
async def get_order_flow(symbol: str):
    """Fetch current real Upstox depth; never infer order flow from OHLCV."""
    clean_symbol = symbol.upper().replace("%20", " ")
    from backend.app.market_data.providers import UpstoxProvider

    provider = UpstoxProvider()
    try:
        payload = await provider.get_market_depth(clean_symbol)
        if payload is None:
            raise HTTPException(
                status_code=503,
                detail="Upstox market depth is unavailable. Check broker connectivity and instrument support.",
            )
        return _quote_depth_snapshot(payload, clean_symbol)
    finally:
        await provider.close()


@router.get("/option-chain")
async def get_option_chain(
    symbol: str = Query("NIFTY"),
    expiry_date: Optional[str] = Query(None, description="YYYY-MM-DD or Upstox expiry keyword"),
):
    """Return a live Upstox chain and analytics derived from its exchange snapshot."""
    from backend.app.market_data.upstox_options import (
        UpstoxOptionsError,
        build_option_chain_response,
        get_option_chain_snapshot,
        get_underlying_previous_close,
    )

    clean_sym = symbol.strip().upper()
    try:
        chain, actual_expiry = await get_option_chain_snapshot(clean_sym, expiry_date)
        previous_close = await get_underlying_previous_close(clean_sym)
        return build_option_chain_response(
            clean_sym,
            chain,
            actual_expiry,
            previous_spot_close=previous_close,
        )
    except UpstoxOptionsError as exc:
        status_code = 503 if "UPSTOX_ACCESS_TOKEN is not configured" in str(exc) else 502
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc


@router.get("/option-expiries")
async def get_option_expiries(symbol: str = Query("NIFTY")):
    """Return active Upstox contract expiries for the selected underlying."""
    from backend.app.market_data.upstox_options import UpstoxOptionsError, get_option_expiries

    try:
        return {"symbol": symbol.strip().upper(), "expiries": await get_option_expiries(symbol)}
    except UpstoxOptionsError as exc:
        status_code = 503 if "UPSTOX_ACCESS_TOKEN is not configured" in str(exc) else 502
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc


@router.get("/derivative-expiry-choices")
async def get_derivative_expiry_choices(
    symbol: str = Query(...),
    trade_date: date = Query(...),
    segment: str = Query("Option"),
):
    """Return expiry selections supported by provider contracts on a date."""
    if segment not in {"Option", "Futures"}:
        raise HTTPException(
            status_code=400,
            detail="segment must be Option or Futures.",
        )
    provider = None
    try:
        provider = UpstoxDerivativesData(
            access_token=settings.UPSTOX_ACCESS_TOKEN,
            symbol=symbol,
            from_date=trade_date.isoformat(),
            to_date=trade_date.isoformat(),
            timeframe="5m",
        )
        choices = await provider.available_expiry_choices(trade_date, segment)
        return {
            "symbol": symbol.strip().upper(),
            "trade_date": trade_date.isoformat(),
            "segment": segment,
            "choices": choices,
        }
    except HistoricalMarketDataError as exc:
        status_code = 503 if "UPSTOX_ACCESS_TOKEN is not configured" in str(exc) else 502
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    finally:
        if provider is not None:
            await provider.close()


@router.get("/upstox-status")
async def get_upstox_status():
    """
    Returns Upstox Connection, EC2 Gateway health, and active account profile.
    """
    from backend.app.market_data.providers import UpstoxProvider, UPSTOX_GATEWAY_URL
    upstox = UpstoxProvider()
    connected = await upstox.connect()
    profile = {}
    funds = {}
    if connected:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                p_resp = await client.get(f"{upstox.gateway_url}/profile")
                if p_resp.status_code == 200:
                    profile = p_resp.json().get("data", {})
                f_resp = await client.get(f"{upstox.gateway_url}/funds")
                if f_resp.status_code == 200:
                    funds = f_resp.json().get("data", {})
        except Exception:
            pass
    await upstox.close()
    return {
        "broker": "Upstox V2",
        "gateway_url": UPSTOX_GATEWAY_URL,
        "is_connected": connected,
        "user_id": profile.get("user_id", "8JB2XH"),
        "user_name": profile.get("user_name", "ANAND V"),
        "email": profile.get("email", "alertanand18@gmail.com"),
        "exchanges": profile.get("exchanges", ["NSE", "BSE"]),
        "order_types": profile.get("order_types", ["MARKET", "LIMIT", "SL", "SL-M"]),
        "funds": funds
    }
