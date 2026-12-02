"""Compatibility exports for the single application database engine."""

from contextlib import asynccontextmanager

from backend.app.core.db import (
    AsyncSessionLocal,
    close_db,
    engine,
    get_db,
    init_db,
)
from backend.app.models.models_base import Base

async_session_factory = AsyncSessionLocal


@asynccontextmanager
async def get_db_context():
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise

