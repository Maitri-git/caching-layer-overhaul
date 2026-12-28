"""Tests for soft deletion, 7-year retention, restoration, and physical delete protection."""

from datetime import UTC, datetime

import pytest
from dateutil.relativedelta import relativedelta
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, RetentionPolicyViolationError
from app.models.base import RETENTION_YEARS, calculate_retain_until
from app.repositories import CourseRepository, StudyMaterialRepository

course_repo = CourseRepository()
material_repo = StudyMaterialRepository()


def test_calculate_retain_until_seven_calendar_years() -> None:
    """Retention deadline is exactly 7 calendar years after deletion, including leap days."""
    normal_dt = datetime(2026, 12, 28, 10, 30, 0, tzinfo=UTC)
    assert calculate_retain_until(normal_dt) == datetime(2033, 12, 28, 10, 30, 0, tzinfo=UTC)

    leap_dt = datetime(2024, 2, 29, 12, 0, 0, tzinfo=UTC)
    assert calculate_retain_until(leap_dt) == datetime(2031, 2, 28, 12, 0, 0, tzinfo=UTC)


async def test_soft_delete_sets_seven_year_retention_and_restore_clears_it(
    db_session: AsyncSession,
) -> None:
    """Soft deletion retains for 7 years; restoration clears deletion/retention fields."""
    course = await course_repo.create(
        db_session,
        code="JEE-RET-1",
        title="JEE Chemistry Intensive",
        exam_category="JEE",
        instructor_name="Dr. M. Kapoor",
    )
    material = await material_repo.create(
        db_session,
        course_id=course.id,
        title="Organic Mechanisms",
        subject="Chemistry",
        material_type="pdf",
        resource_url="https://cdn.example.edu/jee/organic.pdf",
    )

    deleted_material = await material_repo.soft_delete(db_session, material.id)
    await db_session.commit()

    assert deleted_material.is_deleted is True
    assert deleted_material.deleted_at is not None
    assert deleted_material.retain_until == deleted_material.deleted_at + relativedelta(
        years=RETENTION_YEARS
    )

    # Double soft delete is rejected
    with pytest.raises(ConflictError):
        await material_repo.soft_delete(db_session, material.id)

    # Restore clears deleted_at and retain_until and records restored_at
    restored_material = await material_repo.restore(db_session, material.id)
    await db_session.commit()

    assert restored_material.is_deleted is False
    assert restored_material.deleted_at is None
    assert restored_material.retain_until is None
    assert restored_material.restored_at is not None

    fetched = await material_repo.get_by_id(db_session, material.id)
    assert fetched is not None
    assert fetched.id == material.id

    # Restoring an already active record is rejected
    with pytest.raises(ConflictError):
        await material_repo.restore(db_session, material.id)


async def test_cannot_restore_material_while_parent_course_is_deleted(
    db_session: AsyncSession,
) -> None:
    """Restoring a material requires its parent course to be active."""
    course = await course_repo.create(
        db_session,
        code="NEET-RET-2",
        title="NEET Physics Crash Course",
        exam_category="NEET",
        instructor_name="Prof. P. Sen",
    )
    material = await material_repo.create(
        db_session,
        course_id=course.id,
        title="Optics Worksheet",
        subject="Physics",
        material_type="pdf",
        resource_url="https://cdn.example.edu/neet/optics.pdf",
    )
    await material_repo.soft_delete(db_session, material.id)
    await course_repo.soft_delete(db_session, course.id)
    await db_session.commit()

    with pytest.raises(ConflictError):
        await material_repo.restore(db_session, material.id)

    # Once parent course is restored, material can be restored too
    await course_repo.restore(db_session, course.id)
    restored = await material_repo.restore(db_session, material.id)
    assert restored.is_deleted is False


async def test_orm_physical_delete_is_blocked(db_session: AsyncSession) -> None:
    """SQLAlchemy before_flush listener blocks ORM session.delete() on retained models."""
    course = await course_repo.create(
        db_session,
        code="ORM-PROTECT-1",
        title="Protected Course",
        exam_category="UPSC",
        instructor_name="Dr. V. Rao",
    )
    await db_session.commit()

    with pytest.raises(RetentionPolicyViolationError):
        await db_session.delete(course)
        await db_session.flush()

    await db_session.rollback()


async def test_postgresql_trigger_blocks_raw_physical_delete(db_session: AsyncSession) -> None:
    """PostgreSQL BEFORE DELETE triggers reject raw SQL DELETE on both tables."""
    course = await course_repo.create(
        db_session,
        code="PG-TRIG-1",
        title="Trigger Protected Course",
        exam_category="JEE",
        instructor_name="Dr. R. Gupta",
    )
    material = await material_repo.create(
        db_session,
        course_id=course.id,
        title="Protected Material",
        subject="Math",
        material_type="notes",
        resource_url="https://cdn.example.edu/jee/math.pdf",
    )
    await db_session.commit()

    # Attempt raw SQL DELETE on study_materials inside a savepoint
    with pytest.raises(DBAPIError) as mat_exc_info:
        async with db_session.begin_nested():
            await db_session.execute(
                text("DELETE FROM study_materials WHERE id = :id"),
                {"id": material.id},
            )
    assert "7-year retention policy" in str(mat_exc_info.value)

    # Attempt raw SQL DELETE on courses inside a savepoint
    with pytest.raises(DBAPIError) as course_exc_info:
        async with db_session.begin_nested():
            await db_session.execute(
                text("DELETE FROM courses WHERE id = :id"),
                {"id": course.id},
            )
    assert "7-year retention policy" in str(course_exc_info.value)

    # Confirm both records still exist intact in PostgreSQL
    assert await course_repo.get_by_id(db_session, course.id) is not None
    assert await material_repo.get_by_id(db_session, material.id) is not None


async def test_foreign_key_constraint_is_restrict(db_session: AsyncSession) -> None:
    """Verify study_materials.course_id FK uses ON DELETE RESTRICT in PostgreSQL."""
    result = await db_session.execute(
        text(
            """
            SELECT confdeltype::text
            FROM pg_constraint
            WHERE conrelid = 'study_materials'::regclass
              AND contype = 'f'
            """
        )
    )
    confdeltypes = [row[0] for row in result.fetchall()]
    assert confdeltypes == ["r"]
