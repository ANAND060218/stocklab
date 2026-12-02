"""
StockLab application configuration using Pydantic Settings v2.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    """Application settings loaded from environment variables and .env file."""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Application ──────────────────────────────────────────────────────
    APP_NAME: str = "StockLab"
    APP_VERSION: str = "1.0.0"
    LOG_LEVEL: str = "INFO"

    # ── Database ─────────────────────────────────────────────────────────
    DATABASE_URL: str = "sqlite+aiosqlite:///./stocklab.db"

    # ── Data storage ─────────────────────────────────────────────────────
    PARQUET_DATA_DIR: str = "./data"

    # ── Groww API (optional – used when switching to live) ───────────────
    GROWW_API_KEY: str = ""
    GROWW_ACCESS_TOKEN: str = ""
    UPSTOX_ACCESS_TOKEN: str = ""
    UPSTOX_GATEWAY_URL: str = "http://44.218.214.153/upstox"
    AI_PROVIDER_BASE_URL: str = "http://localhost:11434/v1"
    AI_PROVIDER_MODEL: str = ""
    AI_ENCRYPTION_KEY: str = ""
    ENABLE_LIVE_TRADING: bool = False
    STRICT_REFERENCE_DATA: bool = False
    LIVE_MAX_ORDER_QUANTITY: int = 10
    LIVE_MAX_ORDER_NOTIONAL: float = 25_000.0
    LIVE_MAX_DAILY_LOSS: float = 1_000.0

    # ── Market hours (IST) ───────────────────────────────────────────────
    MARKET_OPEN_IST: str = "09:15"
    MARKET_CLOSE_IST: str = "15:30"

    # ── Paper trading ────────────────────────────────────────────────────
    PAPER_INITIAL_CAPITAL: float = 500_000.0

    # ── Strategy limits ──────────────────────────────────────────────────
    MAX_STRATEGIES: int = 20
    STRATEGY_POLL_INTERVAL_SEC: int = 30
    STRATEGY_MAX_CONCURRENCY: int = 8

    # ── Bounded workload isolation ──────────────────────────────────────
    CPU_WORKERS: int = 3
    IO_WORKERS: int = 8
    IO_QUEUE_CAPACITY: int = 64
    WORKER_QUEUE_CAPACITY: int = 32

    # ── Bounded variant optimization ─────────────────────────────────────
    OPTIMIZATION_MAX_VARIANTS: int = Field(default=256, gt=0)
    OPTIMIZATION_RUNTIME_CAP_SECONDS: float = Field(default=120.0, gt=0)
    OPTIMIZATION_MEMORY_CAP_MB: int = Field(default=512, gt=0)
    OPTIMIZATION_BASELINE_SECONDS_PER_VARIANT: float = Field(
        default=1.991270,
        gt=0,
    )
    OPTIMIZATION_INDICATOR_CACHE_MB: int = Field(default=128, gt=0)
    OPTIMIZATION_SIGNAL_CACHE_MB: int = Field(default=32, gt=0)
    OPTIMIZATION_PRICE_LOOKUP_CACHE_MB: int = Field(default=32, gt=0)
    OPTIMIZATION_MAX_CONCURRENT_JOBS: int = Field(default=1, gt=0)
    OPTIMIZATION_MAX_DATA_RANGE_DAYS: int = Field(default=365, gt=0)

    # ── WebSocket ────────────────────────────────────────────────────────
    WS_HEARTBEAT_SEC: int = 5

    # ── CORS ─────────────────────────────────────────────────────────────
    CORS_ORIGINS: list[str] = [
        "http://localhost:3000",
        "http://localhost:5173",
        "http://localhost:8000",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:5173",
        "http://127.0.0.1:8000",
        "*",
    ]


# ── Module-level singleton ───────────────────────────────────────────────
settings = Settings()
