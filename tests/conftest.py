"""Shared pytest fixtures for async PostgreSQL and Redis test isolation."""

from collections.abc import AsyncGenerator
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import Settings, get_settings
from app.core.database import prevent_orm_physical_delete  # noqa: F401 — ensure listener registered
from app.core.redis import RedisClientManager
from app.services.cache_keys import CacheKeyBuilder
from app.services.cache_manager import CacheManager


@pytest.fixture
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    """Provide an isolated AsyncSession wrapped in an outer rolled-back transaction.

    Because PostgreSQL triggers prohibit physical DELETE statements on retained tables,
    rolling back the outer transaction keeps the database clean after every test.
    """
    settings = get_settings()
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    async with engine.connect() as connection:
        outer_tx = await connection.begin()
        session = AsyncSession(
            bind=connection,
            join_transaction_mode="create_savepoint",
            expire_on_commit=False,
            autoflush=False,
        )
        try:
            yield session
        finally:
            await session.close()
            await outer_tx.rollback()
            await engine.dispose()


@pytest.fixture
def redis_prefix() -> str:
    """Unique Redis key namespace per test so parallel/repeated runs never collide."""
    return f"test_{uuid4().hex[:10]}"


@pytest.fixture
async def redis_manager(redis_prefix: str) -> AsyncGenerator[RedisClientManager, None]:
    """Provide a real RedisClientManager and clean up only keys under `redis_prefix`."""
    settings = get_settings()
    manager = RedisClientManager(settings=settings)
    try:
        yield manager
    finally:
        keys = [k async for k in manager.client.scan_iter(match=f"{redis_prefix}:*")]
        if keys:
            await manager.client.delete(*keys)
        await manager.close()


@pytest.fixture
def cache_manager(redis_manager: RedisClientManager, redis_prefix: str) -> CacheManager:
    """Provide a CacheManager with caching enabled and an isolated key prefix."""
    base = get_settings()
    enabled_settings = Settings(
        DATABASE_URL=base.DATABASE_URL,
        REDIS_URL=base.REDIS_URL,
        CACHE_ENABLED=True,
        CACHE_DATA_TTL_SECONDS=base.CACHE_DATA_TTL_SECONDS,
        CACHE_TTL_JITTER_PERCENT=base.CACHE_TTL_JITTER_PERCENT,
        CACHE_VERSION_TTL_SECONDS=base.CACHE_VERSION_TTL_SECONDS,
    )
    return CacheManager(
        redis_manager,
        settings=enabled_settings,
        key_builder=CacheKeyBuilder(prefix=redis_prefix),
    )


@pytest.fixture
def disabled_cache_manager(redis_manager: RedisClientManager, redis_prefix: str) -> CacheManager:
    """Provide a CacheManager with CACHE_ENABLED=false."""
    base = get_settings()
    disabled_settings = Settings(
        DATABASE_URL=base.DATABASE_URL,
        REDIS_URL=base.REDIS_URL,
        CACHE_ENABLED=False,
        CACHE_DATA_TTL_SECONDS=base.CACHE_DATA_TTL_SECONDS,
        CACHE_TTL_JITTER_PERCENT=base.CACHE_TTL_JITTER_PERCENT,
        CACHE_VERSION_TTL_SECONDS=base.CACHE_VERSION_TTL_SECONDS,
    )
    return CacheManager(
        redis_manager,
        settings=disabled_settings,
        key_builder=CacheKeyBuilder(prefix=redis_prefix),
    )
