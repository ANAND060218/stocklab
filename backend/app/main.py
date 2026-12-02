import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Dict, Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from backend.app.core.config import settings
from backend.app.core.db import init_db, close_db
from backend.app.core.websocket import ws_manager
from backend.app.core.performance import monitor_event_loop
from backend.app.core.workers import workload_manager
from backend.app.market_data.upstox_feed import INSTRUMENT_KEYS, upstox_market_feed

# Configure logging
logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s"
)
logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════════════════
# LIFESPAN
# ═══════════════════════════════════════════════════════════════════════════════

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan events."""
    logger.info(f"🚀 {settings.APP_NAME} {settings.APP_VERSION} starting up...")
    if settings.STRICT_REFERENCE_DATA:
        from backend.app.costs import validate_charge_profile
        from backend.app.market.calendar import validate_reference_data

        market_status = validate_reference_data(strict=True)
        charge_status = validate_charge_profile(strict=True)
        logger.info(
            "Verified market reference data (%d documents) and charge profile %s",
            len(market_status["documents"]),
            charge_status["profile_id"],
        )
    await init_db()
    logger.info("✅ Database initialized")
    await workload_manager.start()
    from backend.app.optimization.jobs import resume_queued_optimization_jobs

    await resume_queued_optimization_jobs()
    app.state.performance_monitor = asyncio.create_task(
        monitor_event_loop(), name="stocklab-performance-monitor"
    )
    from backend.app.ai.jobs import reconcile_interrupted_jobs

    await reconcile_interrupted_jobs()

    from backend.app.execution.paper_engine import PaperExecutionEngine
    from backend.app.strategies.engine import StrategyEngine
    from backend.app.execution.strategy_runtime import strategy_runtime

    app.state.paper_engine = PaperExecutionEngine()
    app.state.strategy_engine = StrategyEngine()
    app.state.ws_clients = set()
    app.state.strategy_runtime = strategy_runtime
    await strategy_runtime.start()
    
    logger.info("✅ Strategy and execution engines initialized")
    
    yield
    
    logger.info("🛑 Shutting down...")
    from backend.app.optimization.jobs import stop_optimization_jobs

    await stop_optimization_jobs()
    await strategy_runtime.stop()
    app.state.performance_monitor.cancel()
    try:
        await app.state.performance_monitor
    except asyncio.CancelledError:
        pass
    await workload_manager.stop()
    await close_db()
    logger.info("👋 Goodbye!")


# ═══════════════════════════════════════════════════════════════════════════════
# APP
# ═══════════════════════════════════════════════════════════════════════════════

app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="Multi-strategy paper trading with Upstox market data, fundamentals, and news.",
    lifespan=lifespan,
)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ═══════════════════════════════════════════════════════════════════════════════
# HEALTH
# ═══════════════════════════════════════════════════════════════════════════════

@app.get("/health")
async def health_check():
    """Health check endpoint."""
    return {
        "status": "healthy",
        "app": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/")
async def root():
    """Root endpoint."""
    return {
        "message": f"Welcome to {settings.APP_NAME}",
        "version": settings.APP_VERSION,
        "docs": "/docs",
        "health": "/health",
    }


# ═══════════════════════════════════════════════════════════════════════════════
# WEBSOCKET MANAGER
# ═══════════════════════════════════════════════════════════════════════════════

@app.websocket("/ws/{client_id}")
async def websocket_endpoint(websocket: WebSocket, client_id: str):
    """WebSocket endpoint for real-time data streaming."""
    await ws_manager.connect(websocket, client_id)
    subscribed_market_symbols: set[str] = set()
    subscribed_instrument_keys: set[str] = set()
    try:
        while True:
            data = await websocket.receive_json()
            if data.get("action") == "subscribe":
                requested = data.get("channels", [])
                if not isinstance(requested, list) or any(not isinstance(item, str) for item in requested):
                    await ws_manager.send_to_client(client_id, {
                        "type": "subscription_error",
                        "detail": "channels must be a list of strings.",
                    })
                    continue
                channels = []
                market_symbols = set(subscribed_market_symbols)
                instrument_keys = set(subscribed_instrument_keys)
                invalid_symbols = []
                invalid_instruments = []
                for channel in requested:
                    if channel.startswith("market:"):
                        symbol = channel.removeprefix("market:").strip().upper()
                        if symbol not in INSTRUMENT_KEYS:
                            invalid_symbols.append(symbol)
                            continue
                        market_symbols.add(symbol)
                    elif channel.startswith("instrument:"):
                        instrument_key = channel.removeprefix("instrument:").strip()
                        if (
                            not instrument_key.startswith(("NSE_FO|", "BSE_FO|"))
                            or len(instrument_key) > 128
                            or any(ord(char) < 32 for char in instrument_key)
                        ):
                            invalid_instruments.append(instrument_key)
                            continue
                        instrument_keys.add(instrument_key)
                    channels.append(channel)
                if invalid_symbols:
                    await ws_manager.send_to_client(client_id, {
                        "type": "subscription_error",
                        "detail": f"Unsupported market symbol(s): {', '.join(sorted(set(invalid_symbols)))}",
                    })
                if invalid_instruments:
                    await ws_manager.send_to_client(client_id, {
                        "type": "subscription_error",
                        "detail": "One or more option instrument subscriptions were invalid.",
                    })
                if len(instrument_keys) > 500:
                    await ws_manager.send_to_client(client_id, {
                        "type": "subscription_error",
                        "detail": "A client may subscribe to at most 500 option instruments.",
                    })
                    instrument_keys = subscribed_instrument_keys
                    channels = [
                        channel for channel in channels
                        if not channel.startswith("instrument:")
                    ]
                logger.info(f"Client {client_id} subscribed to: {channels}")
                await ws_manager.subscribe(client_id, channels)
                subscribed_market_symbols = market_symbols
                subscribed_instrument_keys = instrument_keys
                await upstox_market_feed.set_client_symbols(client_id, subscribed_market_symbols)
                await upstox_market_feed.set_client_instrument_keys(client_id, subscribed_instrument_keys)
                await ws_manager.send_to_client(client_id, {
                    "type": "subscription_confirmed",
                    "channels": channels
                })
                for symbol in market_symbols:
                    quote = await upstox_market_feed.get_quote(symbol)
                    if quote:
                        await ws_manager.send_to_client(client_id, {
                            "type": "market_tick",
                            "channel": f"market:{symbol}",
                            "symbol": symbol,
                            "price": quote["ltp"],
                            "change": (
                                quote["ltp"] - quote["previous_close"]
                                if quote.get("previous_close") is not None
                                else None
                            ),
                            "change_pct": (
                                (quote["ltp"] - quote["previous_close"])
                                / quote["previous_close"] * 100
                                if quote.get("previous_close")
                                else None
                            ),
                            "quote_timestamp": quote["received_at"],
                            "source": quote["source"],
                        })
                for instrument_key in instrument_keys:
                    quote = await upstox_market_feed.get_instrument_quote(instrument_key)
                    if quote:
                        await ws_manager.send_to_client(client_id, {
                            "type": "market_tick",
                            "channel": f"instrument:{instrument_key}",
                            "instrument_key": instrument_key,
                            "price": quote["ltp"],
                            "quote_timestamp": quote["received_at"],
                            "source": quote["source"],
                        })
            elif data.get("action") == "unsubscribe":
                requested = data.get("channels", [])
                channels = requested if isinstance(requested, list) else []
                await ws_manager.unsubscribe(client_id, channels)
                unsubscribed_symbols = {
                    channel.removeprefix("market:").strip().upper()
                    for channel in channels
                    if isinstance(channel, str) and channel.startswith("market:")
                }
                subscribed_market_symbols -= unsubscribed_symbols
                await upstox_market_feed.set_client_symbols(client_id, subscribed_market_symbols)
                subscribed_instrument_keys -= {
                    channel.removeprefix("instrument:").strip()
                    for channel in channels
                    if isinstance(channel, str) and channel.startswith("instrument:")
                }
                await upstox_market_feed.set_client_instrument_keys(client_id, subscribed_instrument_keys)
            elif data.get("action") == "ping":
                await ws_manager.send_to_client(client_id, {"type": "pong"})
    except WebSocketDisconnect:
        await ws_manager.disconnect(client_id)
        await upstox_market_feed.remove_client(client_id)


# ═══════════════════════════════════════════════════════════════════════════════
# ROUTERS
# ═══════════════════════════════════════════════════════════════════════════════

from backend.app.api import (
    ai,
    backtest,
    fundamentals,
    market_data,
    optimization,
    performance,
    portfolio,
    strategies,
    trading,
    upstox_charges,
)

app.include_router(
    ai.router,
    prefix="/api/ai",
    tags=["Algoverse AI"],
)

app.include_router(
    market_data.router,
    prefix="/api/market",
    tags=["Market Data"]
)

app.include_router(
    fundamentals.router,
    prefix="/api/fundamentals",
    tags=["Fundamentals and News"]
)

app.include_router(
    backtest.router,
    prefix="/api/backtest",
    tags=["Backtesting"]
)

app.include_router(
    optimization.router,
    prefix="/api/optimization",
    tags=["Optimization"],
)

app.include_router(
    strategies.router,
    prefix="/api/strategies",
    tags=["Strategies"]
)

app.include_router(
    trading.router,
    prefix="/api/trading",
    tags=["Paper Trading"]
)

app.include_router(
    portfolio.router,
    prefix="/api/portfolio",
    tags=["Portfolio"]
)

app.include_router(
    performance.router,
    prefix="/api/performance",
    tags=["Performance"]
)

app.include_router(
    upstox_charges.router,
    prefix="/api/upstox",
    tags=["Upstox Charges and Margin"],
)
