"""
StockLab Database Connection

Async SQLite + SQLAlchemy setup
"""

from typing import AsyncGenerator
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from contextlib import asynccontextmanager
from sqlalchemy import event
import time

from backend.app.core.config import settings
from backend.app.core.performance import performance_metrics

# Async engine
connect_args = {}
if settings.DATABASE_URL.startswith("sqlite"):
    connect_args["check_same_thread"] = False

engine = create_async_engine(
    settings.DATABASE_URL,
    echo=False,
    future=True,
    connect_args=connect_args
)


@event.listens_for(engine.sync_engine, "before_cursor_execute")
def _start_query_timer(_connection, _cursor, _statement, _parameters, context, _executemany):
    context._stocklab_query_started = time.perf_counter()


@event.listens_for(engine.sync_engine, "after_cursor_execute")
def _record_query_latency(_connection, _cursor, _statement, _parameters, context, _executemany):
    started = getattr(context, "_stocklab_query_started", None)
    if started is not None:
        performance_metrics.record_latency(
            "database.query", (time.perf_counter() - started) * 1000
        )

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Dependency for injecting async database sessions."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


@asynccontextmanager
async def get_db_context():
    """Context manager for background tasks."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def _sync_sqlite_columns(sync_conn):
    """Ensure newly added columns exist in existing SQLite databases."""
    columns_to_add = {
        "sl_paper_orders": [
            ("parent_order_id", "VARCHAR(50)"),
            ("leg_id", "VARCHAR(50)"),
            ("instrument_key", "VARCHAR(100)"),
            ("trading_symbol", "VARCHAR(100)"),
            ("expiry", "VARCHAR(30)"),
            ("strike", "FLOAT"),
            ("option_type", "VARCHAR(10)"),
            ("lots", "INTEGER"),
            ("lot_size", "INTEGER"),
            ("remaining_quantity", "FLOAT DEFAULT 0.0"),
            ("market_price", "FLOAT"),
            ("bid_at_order", "FLOAT"),
            ("ask_at_order", "FLOAT"),
            ("pricing_provenance", "VARCHAR(50)"),
            ("rejection_reason", "TEXT"),
            ("meta", "JSON"),
        ],
        "sl_paper_order_fills": [
            ("fill_id", "VARCHAR(50)"),
            ("parent_order_id", "VARCHAR(50)"),
            ("leg_id", "VARCHAR(50)"),
            ("slippage", "FLOAT DEFAULT 0.0"),
            ("pricing_provenance", "VARCHAR(50)"),
        ],
        "sl_paper_positions": [
            ("parent_position_id", "VARCHAR(50)"),
            ("leg_id", "VARCHAR(50)"),
            ("instrument_key", "VARCHAR(100)"),
            ("trading_symbol", "VARCHAR(100)"),
            ("expiry", "VARCHAR(30)"),
            ("strike", "FLOAT"),
            ("option_type", "VARCHAR(10)"),
            ("pricing_provenance", "VARCHAR(50)"),
            ("total_charges", "FLOAT DEFAULT 0.0"),
            ("realized_pnl", "FLOAT DEFAULT 0.0"),
            ("meta", "JSON"),
        ],
        "sl_paper_trades": [
            ("parent_trade_id", "VARCHAR(50)"),
            ("leg_id", "VARCHAR(50)"),
            ("instrument_key", "VARCHAR(100)"),
            ("trading_symbol", "VARCHAR(100)"),
            ("option_type", "VARCHAR(10)"),
            ("strike", "FLOAT"),
            ("expiry", "VARCHAR(30)"),
            ("brokerage", "FLOAT DEFAULT 0.0"),
            ("stt", "FLOAT DEFAULT 0.0"),
            ("exchange_charges", "FLOAT DEFAULT 0.0"),
            ("gst", "FLOAT DEFAULT 0.0"),
            ("stamp_duty", "FLOAT DEFAULT 0.0"),
            ("sebi_charges", "FLOAT DEFAULT 0.0"),
            ("ipft_charges", "FLOAT DEFAULT 0.0"),
            ("entry_slippage", "FLOAT DEFAULT 0.0"),
            ("exit_slippage", "FLOAT DEFAULT 0.0"),
            ("spread_cost", "FLOAT DEFAULT 0.0"),
            ("price_provenance", "VARCHAR(50)"),
            ("charges_breakdown", "JSON"),
            ("legs_data", "JSON"),
            ("meta", "JSON"),
        ],
        "sl_broker_orders": [
            ("intent_id", "VARCHAR(80)"),
            ("order_type", "VARCHAR(20) DEFAULT 'MARKET'"),
            ("price", "FLOAT"),
            ("trigger_price", "FLOAT"),
            ("product", "VARCHAR(20) DEFAULT 'I'"),
            ("exchange", "VARCHAR(10) DEFAULT 'NSE'"),
            ("execution_policy", "VARCHAR(30)"),
            ("broker_status", "VARCHAR(32)"),
            ("last_reconciled_at", "DATETIME"),
            ("reconciliation_status", "VARCHAR(32) DEFAULT 'SYNCED'"),
            ("fills_json", "JSON"),
            ("meta", "JSON"),
        ],
        "sl_broker_trades": [
            ("brokerage", "FLOAT DEFAULT 0.0"),
            ("stt", "FLOAT DEFAULT 0.0"),
            ("exchange_charges", "FLOAT DEFAULT 0.0"),
            ("gst", "FLOAT DEFAULT 0.0"),
            ("stamp_duty", "FLOAT DEFAULT 0.0"),
            ("sebi_charges", "FLOAT DEFAULT 0.0"),
            ("ipft_charges", "FLOAT DEFAULT 0.0"),
            ("total_charges", "FLOAT DEFAULT 0.0"),
            ("gross_pnl", "FLOAT DEFAULT 0.0"),
            ("charges_breakdown", "JSON"),
        ],
    }
    cursor = sync_conn.connection.cursor()
    for table_name, cols in columns_to_add.items():
        try:
            cursor.execute(f"PRAGMA table_info({table_name})")
            existing = {row[1] for row in cursor.fetchall()}
            if not existing:
                continue
            for col_name, col_def in cols:
                if col_name not in existing:
                    cursor.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}")
        except Exception:
            pass


async def init_db():
    """Create all tables."""
    from backend.app.models import Base
    async with engine.begin() as conn:
        if settings.DATABASE_URL.startswith("sqlite"):
            await conn.exec_driver_sql("PRAGMA journal_mode=WAL")
            await conn.exec_driver_sql("PRAGMA busy_timeout=5000")
        await conn.run_sync(Base.metadata.create_all)
        if settings.DATABASE_URL.startswith("sqlite"):
            await conn.run_sync(_sync_sqlite_columns)


async def close_db():
    """Dispose engine on shutdown."""
    await engine.dispose()
