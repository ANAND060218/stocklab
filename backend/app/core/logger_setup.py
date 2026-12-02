"""
Loguru configuration for StockLab.

Imported once at application startup to configure log sinks.
"""

from __future__ import annotations

import sys

from loguru import logger

from app.core.config import settings

# ── Custom format ────────────────────────────────────────────────────────
LOG_FORMAT = (
    "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | "
    "{name}:{function}:{line} | {message}"
)


def setup_logging() -> None:
    """Remove default loguru handler and configure file + stdout sinks."""
    # Remove the default stderr handler
    logger.remove()

    # ── stdout (with colour) ─────────────────────────────────────────
    logger.add(
        sys.stdout,
        format=LOG_FORMAT,
        level=settings.LOG_LEVEL,
        colorize=True,
        backtrace=True,
        diagnose=True,
    )

    # ── Rotating file ────────────────────────────────────────────────
    logger.add(
        "logs/stocklab.log",
        format=LOG_FORMAT,
        level=settings.LOG_LEVEL,
        rotation="10 MB",
        retention="7 days",
        compression="gz",
        backtrace=True,
        diagnose=True,
        enqueue=True,  # thread-safe writes
    )

    logger.info("Logging initialised  (level={})", settings.LOG_LEVEL)

