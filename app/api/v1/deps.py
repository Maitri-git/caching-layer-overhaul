"""FastAPI dependency providers wiring DB sessions, Redis cache manager, and services."""

from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import get_db_session
from app.core.redis import RedisClientManager, get_redis_manager
from app.services import CacheManager, CourseService, StudyMaterialService


def get_cache_manager(
    redis_manager: Annotated[RedisClientManager, Depends(get_redis_manager)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> CacheManager:
    """Create a CacheManager bound to the app Redis pool and runtime settings."""
    return CacheManager(redis_manager, settings=settings)


def get_course_service(
    cache: Annotated[CacheManager, Depends(get_cache_manager)],
) -> CourseService:
    """Provide CourseService backed by CacheManager."""
    return CourseService(cache)


def get_material_service(
    cache: Annotated[CacheManager, Depends(get_cache_manager)],
) -> StudyMaterialService:
    """Provide StudyMaterialService backed by CacheManager."""
    return StudyMaterialService(cache)


DbSession = Annotated[AsyncSession, Depends(get_db_session)]
CourseServiceDep = Annotated[CourseService, Depends(get_course_service)]
MaterialServiceDep = Annotated[StudyMaterialService, Depends(get_material_service)]
