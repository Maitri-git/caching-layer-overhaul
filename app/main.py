"""FastAPI application entry point and startup/shutdown lifecycle management."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, status
from fastapi.responses import JSONResponse

from app.api.v1.router import api_v1_router
from app.core.config import get_settings
from app.core.database import check_database_health, dispose_database, get_engine
from app.core.exceptions import register_exception_handlers
from app.core.redis import RedisClientManager


def configure_logging(log_level: str) -> None:
    """Configure baseline structured console logging."""
    logging.basicConfig(
        level=getattr(logging, log_level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize PostgreSQL & Redis connections on startup and clean up on shutdown."""
    settings = get_settings()
    configure_logging(settings.LOG_LEVEL)
    logger = logging.getLogger(__name__)

    # Initialize engine and Redis manager
    get_engine()
    redis_manager = RedisClientManager(settings=settings)
    app.state.redis = redis_manager

    db_ok = await check_database_health()
    redis_ok = await redis_manager.ping()
    logger.info(
        "Startup complete | env=%s | cache_enabled=%s | postgres=%s | redis=%s",
        settings.APP_ENV,
        settings.CACHE_ENABLED,
        "up" if db_ok else "down",
        "up" if redis_ok else "down",
    )

    try:
        yield
    finally:
        logger.info("Shutting down application resources...")
        await redis_manager.close()
        await dispose_database()
        logger.info("Shutdown complete.")


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = get_settings()
    application = FastAPI(
        title=settings.APP_NAME,
        version="0.1.0",
        description="Backend caching layer overhaul for an EdTech coaching platform.",
        lifespan=lifespan,
    )
    register_exception_handlers(application)
    application.include_router(api_v1_router, prefix="/api/v1")

    @application.get("/health", tags=["Infrastructure"])
    async def health_check() -> JSONResponse:
        """Verify PostgreSQL and Redis connectivity.

        Returns HTTP 200 when PostgreSQL (the source of truth) is reachable, even if
        Redis is temporarily unavailable (degraded/fail-open mode). Returns HTTP 503
        if PostgreSQL is down.
        """
        db_ok = await check_database_health()
        redis_manager = getattr(application.state, "redis", None)
        redis_ok = await redis_manager.ping() if redis_manager is not None else False

        overall_status = "ok" if (db_ok and redis_ok) else ("degraded" if db_ok else "unhealthy")
        http_status = status.HTTP_200_OK if db_ok else status.HTTP_503_SERVICE_UNAVAILABLE
        return JSONResponse(
            status_code=http_status,
            content={
                "status": overall_status,
                "cache_enabled": settings.CACHE_ENABLED,
                "services": {
                    "postgres": "up" if db_ok else "down",
                    "redis": "up" if redis_ok else "down",
                },
            },
        )

    return application


app = create_app()
