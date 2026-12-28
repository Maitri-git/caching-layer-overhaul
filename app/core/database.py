"""Asynchronous SQLAlchemy connectivity and ORM-level physical delete guard."""

import logging
from collections.abc import AsyncGenerator
from functools import lru_cache

from sqlalchemy import event, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import RetentionPolicyViolationError

logger = logging.getLogger(__name__)


@event.listens_for(Session, "before_flush")
def prevent_orm_physical_delete(session: Session, _flush_context, _instances) -> None:
    """Block ORM-level physical deletions on models protected by the 7-year retention policy.

    PostgreSQL also enforces a BEFORE DELETE trigger as database-level protection;
    this listener provides an immediate, explicit application-layer guard.
    """
    for obj in session.deleted:
        if getattr(obj, "__protect_physical_delete__", False):
            raise RetentionPolicyViolationError(
                f"Physical delete blocked for {obj.__class__.__name__}. Use soft_delete() instead."
            )


@lru_cache(maxsize=1)
def get_engine() -> AsyncEngine:
    """Create and cache the async SQLAlchemy engine."""
    settings = get_settings()
    return create_async_engine(
        settings.DATABASE_URL,
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        pool_pre_ping=True,
        echo=settings.DB_ECHO,
    )


@lru_cache(maxsize=1)
def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Create and cache the async session factory."""
    return async_sessionmaker(
        bind=get_engine(),
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """Yield an async database session and roll back on unhandled errors."""
    session_factory = get_session_factory()
    async with session_factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


async def check_database_health() -> bool:
    """Verify PostgreSQL connectivity by executing a lightweight SELECT 1."""
    try:
        async with get_engine().connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except (SQLAlchemyError, OSError) as exc:
        logger.warning("PostgreSQL health check failed: %s", exc)
        return False


async def dispose_database() -> None:
    """Dispose the SQLAlchemy engine and reset cached factories on shutdown."""
    if get_engine.cache_info().currsize > 0:
        engine = get_engine()
        await engine.dispose()
    get_session_factory.cache_clear()
    get_engine.cache_clear()
