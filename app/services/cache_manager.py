"""Versioned cache-aside orchestration with fail-open Redis error handling."""

import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from app.core.config import Settings, get_settings
from app.core.redis import RedisClientManager
from app.services.cache_keys import CacheKeyBuilder
from app.services.dto import CacheStatus

logger = logging.getLogger(__name__)

T = TypeVar("T")


class CacheManager:
    """Coordinates JSON serialization, TTL jitter, and version-guarded cache writes."""

    def __init__(
        self,
        redis_manager: RedisClientManager,
        *,
        settings: Settings | None = None,
        key_builder: CacheKeyBuilder | None = None,
    ) -> None:
        self._redis = redis_manager
        self._settings = settings or get_settings()
        self.keys = key_builder or CacheKeyBuilder()

    @property
    def enabled(self) -> bool:
        """Return True when caching is enabled in configuration."""
        return self._settings.CACHE_ENABLED

    async def get_json(self, key: str) -> dict[str, Any] | None:
        """Read and deserialize a JSON object from Redis, returning None on miss or error."""
        if not self.enabled:
            return None
        raw = await self._redis.get_value(key)
        if raw is None:
            return None
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, TypeError) as exc:
            logger.warning("Corrupt JSON in cache key '%s' (treating as miss): %s", key, exc)
            return None
        if not isinstance(parsed, dict):
            logger.warning("Unexpected non-dict cache payload at key '%s'", key)
            return None
        return parsed

    async def get_version(self, version_key: str) -> str | None:
        """Read or initialize a version token before querying PostgreSQL."""
        if not self.enabled:
            return None
        return await self._redis.ensure_and_get_version(version_key)

    async def set_json_if_version_matches(
        self,
        *,
        data_key: str,
        version_key: str,
        payload: dict[str, Any],
        expected_version: str | None,
        ttl_seconds: int | None = None,
    ) -> bool:
        """Write JSON payload only if the version token has not changed since DB read."""
        if not self.enabled or expected_version is None:
            return False
        serialized = json.dumps(payload)
        return await self._redis.set_if_version_matches(
            data_key=data_key,
            version_key=version_key,
            payload=serialized,
            expected_version=expected_version,
            ttl_seconds=ttl_seconds,
        )

    async def delete_and_bump(
        self,
        *,
        data_keys: list[str] | None = None,
        version_keys: list[str] | None = None,
    ) -> bool:
        """Atomically delete item keys and bump version keys after a PostgreSQL commit."""
        if not self.enabled:
            return True
        return await self._redis.invalidate_and_bump(
            data_keys=data_keys,
            version_keys=version_keys,
        )

    async def get_or_load_item(
        self,
        *,
        data_key: str,
        version_key: str,
        loader: Callable[[], Awaitable[T]],
        to_dict: Callable[[T], dict[str, Any]],
        from_dict: Callable[[dict[str, Any]], T],
        ttl_seconds: int | None = None,
    ) -> tuple[T, CacheStatus]:
        """Execute version-guarded cache-aside for an item or detail key.

        Flow when enabled:
        1. Check Redis (`data_key`); return HIT if valid JSON is found.
        2. Capture `expected_version` BEFORE querying PostgreSQL.
        3. Load fresh record from PostgreSQL via `loader()`.
        4. Populate Redis via Lua CAS (`SET_IF_VERSION_MATCHES_LUA`). If a concurrent
           write bumped the version while the DB read was in flight, Redis rejects the write.
        """
        if not self.enabled:
            return await loader(), "BYPASS"

        cached = await self.get_json(data_key)
        if cached is not None:
            try:
                return from_dict(cached), "HIT"
            except (KeyError, TypeError, ValueError) as exc:
                logger.warning("Invalid DTO payload in cache key '%s': %s", data_key, exc)

        expected_version = await self.get_version(version_key)
        entity = await loader()

        if expected_version is None:
            # Redis was unavailable; return DB result gracefully in BYPASS mode.
            return entity, "BYPASS"

        await self.set_json_if_version_matches(
            data_key=data_key,
            version_key=version_key,
            payload=to_dict(entity),
            expected_version=expected_version,
            ttl_seconds=ttl_seconds,
        )
        return entity, "MISS"

    async def get_or_load_list(
        self,
        *,
        version_key: str,
        list_key_builder: Callable[[str], str],
        loader: Callable[[], Awaitable[T]],
        to_dict: Callable[[T], dict[str, Any]],
        from_dict: Callable[[dict[str, Any]], T],
        ttl_seconds: int | None = None,
    ) -> tuple[T, CacheStatus]:
        """Execute versioned-namespace cache-aside for paginated/filtered lists."""
        if not self.enabled:
            return await loader(), "BYPASS"

        expected_version = await self.get_version(version_key)
        if expected_version is None:
            return await loader(), "BYPASS"

        data_key = list_key_builder(expected_version)
        cached = await self.get_json(data_key)
        if cached is not None:
            try:
                return from_dict(cached), "HIT"
            except (KeyError, TypeError, ValueError) as exc:
                logger.warning("Invalid list payload in cache key '%s': %s", data_key, exc)

        result = await loader()
        await self.set_json_if_version_matches(
            data_key=data_key,
            version_key=version_key,
            payload=to_dict(result),
            expected_version=expected_version,
            ttl_seconds=ttl_seconds,
        )
        return result, "MISS"
