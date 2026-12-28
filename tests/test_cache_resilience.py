"""Tests verifying graceful fail-open fallback to PostgreSQL when Redis is unavailable."""

from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.redis import RedisClientManager
from app.services import CacheKeyBuilder, CacheManager, CourseService, StudyMaterialService


async def test_services_fall_back_to_postgresql_when_redis_is_unreachable(
    db_session: AsyncSession,
    redis_prefix: str,
) -> None:
    """When Redis fails or times out, reads and writes succeed directly via PostgreSQL."""
    base = get_settings()
    broken_redis_settings = Settings(
        DATABASE_URL=base.DATABASE_URL,
        # Unbound local port to trigger immediate connection failure
        REDIS_URL="redis://127.0.0.1:6399/0",
        REDIS_SOCKET_TIMEOUT_SECONDS=0.1,
        REDIS_SOCKET_CONNECT_TIMEOUT_SECONDS=0.1,
        CACHE_ENABLED=True,
        CACHE_DATA_TTL_SECONDS=base.CACHE_DATA_TTL_SECONDS,
        CACHE_TTL_JITTER_PERCENT=base.CACHE_TTL_JITTER_PERCENT,
        CACHE_VERSION_TTL_SECONDS=base.CACHE_VERSION_TTL_SECONDS,
    )
    failing_redis = RedisClientManager(settings=broken_redis_settings)
    try:
        cache = CacheManager(
            failing_redis,
            settings=broken_redis_settings,
            key_builder=CacheKeyBuilder(prefix=redis_prefix),
        )
        course_service = CourseService(cache)
        material_service = StudyMaterialService(cache)

        assert await failing_redis.ping() is False

        course = await course_service.create_course(
            db_session,
            code="FALLBACK-1",
            title="Resilient Course",
            exam_category="RESILIENCE",
            instructor_name="Prof. Fallback",
            fee_inr=Decimal("5000.00"),
        )
        material = await material_service.create_material(
            db_session,
            course_id=course.id,
            title="Fallback Notes",
            subject="Math",
            material_type="pdf",
            resource_url="https://cdn.example.edu/fallback.pdf",
        )

        course_res = await course_service.get_course(db_session, course.id)
        list_res = await course_service.list_courses(db_session, exam_category="RESILIENCE")
        mat_res = await material_service.get_material(db_session, material.id)
        course_mats = await material_service.list_materials_by_course(db_session, course.id)

        assert course_res.cache_status == "BYPASS"
        assert course_res.data.title == "Resilient Course"
        assert list_res.cache_status == "BYPASS"
        assert list_res.data.total == 1
        assert mat_res.cache_status == "BYPASS"
        assert mat_res.data.title == "Fallback Notes"
        assert course_mats.cache_status == "BYPASS"
        assert course_mats.data.total == 1

        # Updates, soft deletes, and restores also succeed without crashing
        updated = await course_service.update_course(
            db_session, course.id, title="Resilient Course Updated"
        )
        assert updated.title == "Resilient Course Updated"

        await material_service.soft_delete_material(db_session, material.id)
        restored = await material_service.restore_material(db_session, material.id)
        assert restored.is_deleted is False
    finally:
        await failing_redis.close()
