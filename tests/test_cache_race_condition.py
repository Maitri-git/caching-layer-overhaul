"""Tests for version-guarded cache writes, race protection, and concurrent reads/writes."""

import asyncio
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.core.redis import RedisClientManager
from app.repositories import CourseRepository
from app.services import CacheManager, CourseService


async def test_version_ttl_exceeds_data_ttl_and_cas_rejects_stale_version(
    redis_manager: RedisClientManager,
    cache_manager: CacheManager,
) -> None:
    """Version keys outlive data keys, and Lua CAS rejects writes with outdated versions."""
    keys = cache_manager.keys
    data_key = keys.course_item(99999)
    ver_key = keys.course_item_version(99999)

    ver_before = await cache_manager.get_version(ver_key)
    assert ver_before == "1"

    # Simulate a concurrent write invalidating and bumping the version token
    await cache_manager.delete_and_bump(data_keys=[data_key], version_keys=[ver_key])

    # Attempting to populate Redis using the stale pre-write version must fail
    stored = await cache_manager.set_json_if_version_matches(
        data_key=data_key,
        version_key=ver_key,
        payload={"id": 99999, "title": "Stale Snapshot"},
        expected_version=ver_before,
    )
    assert stored is False
    assert await cache_manager.get_json(data_key) is None

    # Writing with the current version succeeds and version TTL > data TTL
    current_ver = await cache_manager.get_version(ver_key)
    assert current_ver == "2"
    stored_fresh = await cache_manager.set_json_if_version_matches(
        data_key=data_key,
        version_key=ver_key,
        payload={"id": 99999, "title": "Fresh Snapshot"},
        expected_version=current_ver,
    )
    assert stored_fresh is True

    data_ttl = await redis_manager.client.ttl(data_key)
    ver_ttl = await redis_manager.client.ttl(ver_key)
    assert data_ttl > 0
    assert ver_ttl > data_ttl


async def test_in_flight_stale_read_does_not_overwrite_newer_write(
    cache_manager: CacheManager,
) -> None:
    """Slow DB read paused before cache write must not overwrite concurrent update."""
    settings = get_settings()
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    repo = CourseRepository()
    writer_service = CourseService(cache_manager, repo=CourseRepository())
    reader_service = CourseService(cache_manager, repo=repo)

    try:
        async with session_factory() as setup_session:
            course = await writer_service.create_course(
                setup_session,
                code=f"RACE-DET-{uuid4().hex[:8]}",
                title="Original Title",
                exam_category="RACE_DET_TEST",
                instructor_name="Prof. Race",
            )

        read_fetched = asyncio.Event()
        allow_cache_write = asyncio.Event()
        original_loader = repo.get_by_id_or_raise

        async def slow_loader(
            session: AsyncSession, course_id: int, *, include_materials: bool = False
        ):
            entity = await original_loader(session, course_id, include_materials=include_materials)
            read_fetched.set()
            await allow_cache_write.wait()
            return entity

        repo.get_by_id_or_raise = slow_loader  # type: ignore[method-assign]

        async def run_reader():
            async with session_factory() as r_session:
                return await reader_service.get_course(r_session, course.id)

        # Start Reader A; it misses Redis, captures ver=1, reads "Original Title", and pauses.
        reader_task = asyncio.create_task(run_reader())
        await read_fetched.wait()

        # Concurrent Writer B updates DB to "Updated Title" and bumps version 1 -> 2.
        async with session_factory() as w_session:
            await writer_service.update_course(w_session, course.id, title="Updated Title")

        # Resume Reader A so it attempts Lua CAS write with stale "Original Title" and ver=1.
        allow_cache_write.set()
        reader_result = await reader_task
        assert reader_result.data.title == "Original Title"

        # Crucial guarantee: Redis MUST NOT contain the stale "Original Title" payload.
        assert await cache_manager.get_json(cache_manager.keys.course_item(course.id)) is None

        # Subsequent reader fetches fresh "Updated Title" from DB and caches it cleanly.
        fresh_reader = CourseService(cache_manager)
        async with session_factory() as verify_session:
            res_fresh = await fresh_reader.get_course(verify_session, course.id)
            assert res_fresh.cache_status == "MISS"
            assert res_fresh.data.title == "Updated Title"

            res_hit = await fresh_reader.get_course(verify_session, course.id)
            assert res_hit.cache_status == "HIT"
            assert res_hit.data.title == "Updated Title"
    finally:
        await engine.dispose()


async def test_concurrent_readers_and_writers_converge_without_stale_cache(
    cache_manager: CacheManager,
) -> None:
    """Multi-session concurrent reads and writes never leave stale data in Redis."""
    settings = get_settings()
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    unique_code = f"CONC-{uuid4().hex[:8]}"
    service = CourseService(cache_manager)

    try:
        async with session_factory() as setup_session:
            course = await service.create_course(
                setup_session,
                code=unique_code,
                title="Initial Concurrent Title",
                exam_category="CONCURRENCY_TEST",
                instructor_name="Dr. Concurrency",
            )

        async def reader_loop() -> None:
            for _ in range(5):
                async with session_factory() as r_session:
                    res = await service.get_course(r_session, course.id)
                    assert res.data.id == course.id

        async def writer_task() -> None:
            await asyncio.sleep(0.01)
            async with session_factory() as w_session:
                await service.update_course(
                    w_session,
                    course.id,
                    title="Final Concurrent Title",
                )

        await asyncio.gather(reader_loop(), reader_loop(), writer_task())

        # After concurrent reads and write settle, reads must observe the final title
        async with session_factory() as verify_session:
            final_res = await service.get_course(verify_session, course.id)
            assert final_res.data.title == "Final Concurrent Title"
            second_res = await service.get_course(verify_session, course.id)
            assert second_res.data.title == "Final Concurrent Title"
    finally:
        await engine.dispose()
