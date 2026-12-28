"""Application configuration loaded from environment variables."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for the EdTech caching layer backend."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    APP_NAME: str = "EdTech Caching Layer API"
    APP_ENV: Literal["development", "test", "production"] = "development"
    LOG_LEVEL: str = "INFO"

    # PostgreSQL (required via environment; never hardcoded)
    DATABASE_URL: str = Field(..., description="Async PostgreSQL connection URL")
    DB_POOL_SIZE: int = Field(default=10, ge=1, le=100)
    DB_MAX_OVERFLOW: int = Field(default=20, ge=0, le=100)
    DB_ECHO: bool = False

    # Redis (required via environment; never hardcoded)
    REDIS_URL: str = Field(..., description="Redis connection URL")
    REDIS_SOCKET_TIMEOUT_SECONDS: float = Field(default=0.5, gt=0)
    REDIS_SOCKET_CONNECT_TIMEOUT_SECONDS: float = Field(default=0.5, gt=0)

    # Caching controls
    CACHE_ENABLED: bool = True
    CACHE_DATA_TTL_SECONDS: int = Field(default=300, ge=1)
    CACHE_TTL_JITTER_PERCENT: float = Field(default=0.10, ge=0.0, le=0.5)
    CACHE_VERSION_TTL_SECONDS: int = Field(default=86400, ge=60)

    @field_validator("DATABASE_URL")
    @classmethod
    def validate_async_database_url(cls, value: str) -> str:
        """Ensure SQLAlchemy uses the asyncpg PostgreSQL driver."""
        if not value.startswith("postgresql+asyncpg://"):
            raise ValueError(
                "DATABASE_URL must start with 'postgresql+asyncpg://' for async SQLAlchemy."
            )
        return value

    @field_validator("CACHE_VERSION_TTL_SECONDS")
    @classmethod
    def validate_version_ttl(cls, value: int, info) -> int:
        """Ensure version tokens outlive cached data payloads."""
        data_ttl = info.data.get("CACHE_DATA_TTL_SECONDS", 300)
        if value <= data_ttl:
            raise ValueError(
                "CACHE_VERSION_TTL_SECONDS must be greater than CACHE_DATA_TTL_SECONDS."
            )
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
