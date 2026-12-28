"""Tests for cache-aside hit/miss, disabled mode, invalidation, and cross-entity consistency."""

from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import RecordNotFoundError
from app.repositories import CourseRepository, StudyMaterialRepository
from app.services import CacheManager, CourseService, StudyMaterialService


async def test_cache_miss_then_hit_for_course_and_lists(
    db_session: AsyncSession,
    cache_manager: CacheManager,
) -> None:
    """First read misses and warms Redis; second read hits Redis without querying PostgreSQL."""
    repo = CourseRepository()
    service = CourseService(cache_manager, repo=repo)

    created = await service.create_course(
        db_session,
        code="JEE-CACHE-1",
        title="JEE Physics Essentials",
        exam_category="JEE-CACHE",
        instructor_name="Prof. R. Sharma",
        fee_inr=Decimal("8500.00"),
    )

    # First single-item read -> MISS
    res1 = await service.get_course(db_session, created.id)
    assert res1.cache_status == "MISS"
    assert res1.data.title == "JEE Physics Essentials"
    assert res1.data.fee_inr == Decimal("8500.00")

    # Second single-item read -> HIT (spy confirms repo is NOT called)
    repo.get_by_id_or_raise = AsyncMock(side_effect=AssertionError("DB should not be queried"))  # type: ignore[method-assign]
    res2 = await service.get_course(db_session, created.id)
    assert res2.cache_status == "HIT"
    assert res2.data == res1.data

    # List read -> MISS then HIT
    list_service = CourseService(cache_manager)
    list1 = await list_service.list_courses(db_session, exam_category="JEE-CACHE")
    assert list1.cache_status == "MISS"
    assert list1.data.total == 1

    list2 = await list_service.list_courses(db_session, exam_category="JEE-CACHE")
    assert list2.cache_status == "HIT"
    assert [c.id for c in list2.data.items] == [created.id]


async def test_cache_disabled_mode_bypasses_redis(
    db_session: AsyncSession,
    disabled_cache_manager: CacheManager,
) -> None:
    """With CACHE_ENABLED=false, reads and writes bypass Redis completely."""
    service = CourseService(disabled_cache_manager)
    created = await service.create_course(
        db_session,
        code="BYPASS-101",
        title="Uncached Baseline Course",
        exam_category="BYPASS-CAT",
        instructor_name="Dr. P. Rao",
    )

    first = await service.get_course(db_session, created.id)
    second = await service.get_course(db_session, created.id)
    listed = await service.list_courses(db_session, exam_category="BYPASS-CAT")

    assert first.cache_status == "BYPASS"
    assert second.cache_status == "BYPASS"
    assert listed.cache_status == "BYPASS"
    assert (
        await disabled_cache_manager.get_json(disabled_cache_manager.keys.course_item(created.id))
        is None
    )


async def test_course_update_soft_delete_and_restore_invalidate_caches(
    db_session: AsyncSession,
    cache_manager: CacheManager,
) -> None:
    """No stale data is returned after course update, soft delete, or restore."""
    service = CourseService(cache_manager)
    course = await service.create_course(
        db_session,
        code="NEET-INV-1",
        title="NEET Organic v1",
        exam_category="NEET-INV",
        instructor_name="Dr. S. Iyer",
    )

    # Warm item & list caches
    assert (await service.get_course(db_session, course.id)).cache_status == "MISS"
    assert (await service.get_course(db_session, course.id)).cache_status == "HIT"
    assert (await service.list_courses(db_session, exam_category="NEET-INV")).cache_status == "MISS"
    assert (await service.list_courses(db_session, exam_category="NEET-INV")).cache_status == "HIT"

    # Update -> invalidates both item and list caches
    await service.update_course(db_session, course.id, title="NEET Organic v2")
    after_update = await service.get_course(db_session, course.id)
    assert after_update.cache_status == "MISS"
    assert after_update.data.title == "NEET Organic v2"

    list_after_update = await service.list_courses(db_session, exam_category="NEET-INV")
    assert list_after_update.cache_status == "MISS"
    assert list_after_update.data.items[0].title == "NEET Organic v2"

    # Soft delete -> active reads raise RecordNotFoundError; archived bypasses cache
    await service.soft_delete_course(db_session, course.id)
    with pytest.raises(RecordNotFoundError):
        await service.get_course(db_session, course.id)

    list_after_delete = await service.list_courses(db_session, exam_category="NEET-INV")
    assert list_after_delete.cache_status == "MISS"
    assert list_after_delete.data.total == 0

    archived = await service.get_archived_course(db_session, course.id)
    assert archived.cache_status == "BYPASS"
    assert archived.data.is_deleted is True
    assert archived.data.retain_until is not None

    # Restore -> immediately available again with fresh MISS -> HIT
    await service.restore_course(db_session, course.id)
    restored = await service.get_course(db_session, course.id)
    assert restored.cache_status == "MISS"
    assert restored.data.is_deleted is False
    assert restored.data.retain_until is None

    list_after_restore = await service.list_courses(db_session, exam_category="NEET-INV")
    assert list_after_restore.cache_status == "MISS"
    assert list_after_restore.data.total == 1


async def test_cross_entity_invalidation_for_materials_and_courses(
    db_session: AsyncSession,
    cache_manager: CacheManager,
) -> None:
    """Material mutations invalidate course detail, course material lists, and global lists."""
    course_service = CourseService(cache_manager)
    material_service = StudyMaterialService(cache_manager)

    course_a = await course_service.create_course(
        db_session,
        code="CROSS-A",
        title="Course A",
        exam_category="CROSS-CAT",
        instructor_name="Prof. A",
    )
    course_b = await course_service.create_course(
        db_session,
        code="CROSS-B",
        title="Course B",
        exam_category="CROSS-CAT",
        instructor_name="Prof. B",
    )

    mat = await material_service.create_material(
        db_session,
        course_id=course_a.id,
        title="Electrostatics Part 1",
        subject="Physics",
        material_type="pdf",
        resource_url="https://cdn.example.edu/electrostatics-1.pdf",
        order_index=1,
    )

    # Warm course detail, course materials list, global materials list, and item cache
    assert (
        await course_service.get_course(db_session, course_a.id, include_materials=True)
    ).cache_status == "MISS"
    assert (
        await course_service.get_course(db_session, course_a.id, include_materials=True)
    ).cache_status == "HIT"
    assert (
        await material_service.list_materials_by_course(db_session, course_a.id)
    ).cache_status == "MISS"
    assert (
        await material_service.list_materials_by_course(db_session, course_a.id)
    ).cache_status == "HIT"
    assert (
        await material_service.list_materials(db_session, course_id=course_a.id)
    ).cache_status == "MISS"
    assert (await material_service.get_material(db_session, mat.id)).cache_status == "MISS"
    assert (await material_service.get_material(db_session, mat.id)).cache_status == "HIT"

    # Warm Course B material list before moving material from A -> B
    assert (
        await material_service.list_materials_by_course(db_session, course_b.id)
    ).cache_status == "MISS"
    assert (
        await material_service.list_materials_by_course(db_session, course_b.id)
    ).cache_status == "HIT"

    # Update material title AND move it from Course A to Course B
    await material_service.update_material(
        db_session,
        mat.id,
        title="Electrostatics Moved to B",
        course_id=course_b.id,
    )

    # Both Course A and Course B caches + item + global list must be invalidated
    course_a_detail = await course_service.get_course(
        db_session, course_a.id, include_materials=True
    )
    assert course_a_detail.cache_status == "MISS"
    assert course_a_detail.data.materials == []

    course_a_mats = await material_service.list_materials_by_course(db_session, course_a.id)
    assert course_a_mats.cache_status == "MISS"
    assert course_a_mats.data.total == 0

    course_b_mats = await material_service.list_materials_by_course(db_session, course_b.id)
    assert course_b_mats.cache_status == "MISS"
    assert [m.id for m in course_b_mats.data.items] == [mat.id]
    assert course_b_mats.data.items[0].title == "Electrostatics Moved to B"

    mat_after_update = await material_service.get_material(db_session, mat.id)
    assert mat_after_update.cache_status == "MISS"
    assert mat_after_update.data.title == "Electrostatics Moved to B"

    # Soft delete material -> invalidates item, global list, and Course B caches
    await material_service.soft_delete_material(db_session, mat.id)
    with pytest.raises(RecordNotFoundError):
        await material_service.get_material(db_session, mat.id)
    course_b_after_del = await material_service.list_materials_by_course(db_session, course_b.id)
    assert course_b_after_del.cache_status == "MISS"
    assert course_b_after_del.data.total == 0

    # Restore material -> immediately visible again
    await material_service.restore_material(db_session, mat.id)
    mat_restored = await material_service.get_material(db_session, mat.id)
    assert mat_restored.cache_status == "MISS"
    course_b_after_restore = await material_service.list_materials_by_course(
        db_session, course_b.id
    )
    assert course_b_after_restore.cache_status == "MISS"
    assert course_b_after_restore.data.total == 1

    # Soft-deleting parent Course B invalidates cached child material too
    assert (await material_service.get_material(db_session, mat.id)).cache_status == "HIT"
    await course_service.soft_delete_course(db_session, course_b.id)
    with pytest.raises(RecordNotFoundError):
        await material_service.get_material(db_session, mat.id)

    # Restoring parent Course B makes child material available again
    await course_service.restore_course(db_session, course_b.id)
    mat_after_course_restore = await material_service.get_material(db_session, mat.id)
    assert mat_after_course_restore.cache_status == "MISS"
    assert mat_after_course_restore.data.id == mat.id


async def test_material_repo_helper_types_unchanged(db_session: AsyncSession) -> None:
    """Sanity check that Stage 2 repository remains usable directly."""
    repo = StudyMaterialRepository()
    items, total = await repo.list_active(db_session, subject="__nonexistent__")
    assert items == []
    assert total == 0
