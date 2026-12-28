"""Asynchronous Redis client management, Lua scripts, and fail-open helpers."""

import logging
import random
from typing import Any

from fastapi import Request
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

# Lua script 1: Atomically read an existing version token or initialize it to "1".
# KEYS[1] = version_key
# ARGV[1] = version_ttl_seconds
ENSURE_AND_GET_VERSION_LUA = """
local v = redis.call("GET", KEYS[1])
if not v then
    v = "1"
    redis.call("SET", KEYS[1], v, "EX", tonumber(ARGV[1]))
end
return v
"""

# Lua script 2: Atomically populate cache ONLY if the version token has not changed.
# Prevents an in-flight stale DB read from overwriting Redis after a concurrent write.
# KEYS[1] = data_key
# KEYS[2] = version_key
# ARGV[1] = serialized_payload
# ARGV[2] = data_ttl_seconds
# ARGV[3] = expected_version
SET_IF_VERSION_MATCHES_LUA = """
local current_v = redis.call("GET", KEYS[2])
if current_v == ARGV[3] then
    redis.call("SET", KEYS[1], ARGV[1], "EX", tonumber(ARGV[2]))
    return 1
end
return 0
"""

# Lua script 3: Atomically delete item keys and increment version keys after DB commit.
# KEYS[1..num_data]           = data keys to DEL
# KEYS[num_data + 1 .. #KEYS] = version keys to INCR and EXPIRE
# ARGV[1] = version_ttl_seconds
# ARGV[2] = num_data_keys
INVALIDATE_AND_BUMP_LUA = """
local ver_ttl = tonumber(ARGV[1])
local num_data = tonumber(ARGV[2])
for i = 1, num_data do
    redis.call("DEL", KEYS[i])
end
for i = num_data + 1, #KEYS do
    redis.call("INCR", KEYS[i])
    redis.call("EXPIRE", KEYS[i], ver_ttl)
end
return 1
"""


def compute_ttl_with_jitter(base_ttl: int, jitter_percent: float) -> int:
    """Apply +/- jitter to a TTL to reduce synchronized cache stampedes."""
    if base_ttl <= 1 or jitter_percent <= 0:
        return max(1, base_ttl)
    delta = int(base_ttl * jitter_percent)
    if delta == 0:
        return base_ttl
    return max(1, base_ttl + random.randint(-delta, delta))


class RedisClientManager:
    """Manages async Redis connections and fail-open Lua cache operations."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._client: Redis = Redis.from_url(
            self._settings.REDIS_URL,
            decode_responses=True,
            socket_timeout=self._settings.REDIS_SOCKET_TIMEOUT_SECONDS,
            socket_connect_timeout=self._settings.REDIS_SOCKET_CONNECT_TIMEOUT_SECONDS,
            health_check_interval=30,
        )
        self._ensure_version_script = self._client.register_script(ENSURE_AND_GET_VERSION_LUA)
        self._set_if_version_matches_script = self._client.register_script(
            SET_IF_VERSION_MATCHES_LUA
        )
        self._invalidate_and_bump_script = self._client.register_script(INVALIDATE_AND_BUMP_LUA)

    @property
    def client(self) -> Redis:
        """Expose underlying async Redis client when direct access is required."""
        return self._client

    async def ping(self) -> bool:
        """Return True if Redis responds to PING, otherwise False."""
        try:
            return bool(await self._client.ping())
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning("Redis ping failed (falling back to DB): %s", exc)
            return False

    async def get_value(self, key: str) -> str | None:
        """Fetch a cached string value, returning None on miss or Redis failure."""
        try:
            return await self._client.get(key)
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning("Redis GET failed for key '%s' (falling back to DB): %s", key, exc)
            return None

    async def ensure_and_get_version(self, version_key: str) -> str | None:
        """Read or initialize a version token before querying PostgreSQL.

        Returns None if Redis is unavailable so callers can skip cache writes safely.
        """
        try:
            result: Any = await self._ensure_version_script(
                keys=[version_key],
                args=[self._settings.CACHE_VERSION_TTL_SECONDS],
            )
            return str(result) if result is not None else None
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning(
                "Redis version lookup failed for '%s' (falling back to DB): %s",
                version_key,
                exc,
            )
            return None

    async def set_if_version_matches(
        self,
        data_key: str,
        version_key: str,
        payload: str,
        expected_version: str,
        ttl_seconds: int | None = None,
    ) -> bool:
        """Write payload to Redis only if version_key still equals expected_version.

        Returns True when stored, False when aborted due to concurrent write or Redis failure.
        """
        effective_ttl = ttl_seconds or compute_ttl_with_jitter(
            self._settings.CACHE_DATA_TTL_SECONDS,
            self._settings.CACHE_TTL_JITTER_PERCENT,
        )
        try:
            stored = await self._set_if_version_matches_script(
                keys=[data_key, version_key],
                args=[payload, effective_ttl, expected_version],
            )
            return bool(int(stored))
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning(
                "Redis conditional SET failed for key '%s' (continuing without cache): %s",
                data_key,
                exc,
            )
            return False

    async def invalidate_and_bump(
        self,
        data_keys: list[str] | None = None,
        version_keys: list[str] | None = None,
    ) -> bool:
        """Atomically delete data keys and increment version keys after a DB commit."""
        d_keys = data_keys or []
        v_keys = version_keys or []
        if not d_keys and not v_keys:
            return True

        try:
            await self._invalidate_and_bump_script(
                keys=[*d_keys, *v_keys],
                args=[self._settings.CACHE_VERSION_TTL_SECONDS, len(d_keys)],
            )
            return True
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning(
                "Redis invalidation failed for data=%s versions=%s: %s",
                d_keys,
                v_keys,
                exc,
            )
            return False

    async def close(self) -> None:
        """Close Redis connection pool gracefully on application shutdown."""
        try:
            await self._client.aclose()
        except (RedisError, OSError) as exc:
            logger.warning("Error while closing Redis client: %s", exc)


def get_redis_manager(request: Request) -> RedisClientManager:
    """FastAPI dependency returning the app-scoped RedisClientManager."""
    return request.app.state.redis
