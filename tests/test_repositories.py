"""Tests for Course and StudyMaterial models, relationships, and repositories."""

from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, RecordNotFoundError, ValidationError
from app.repositories import CourseRepository, StudyMaterialRepository

course_repo = CourseRepository()
material_repo = StudyMaterialRepository()


async def test_course_and_material_relationships(db_session: AsyncSession) -> None:
    """One Course can have many StudyMaterials, and each material links back to its Course."""
    course = await course_repo.create(
        db_session,
        code="JEE-2027-REL",
        title="JEE Advanced Physics & Math",
        exam_category="JEE",
        instructor_name="Dr. A. Verma",
        fee_inr=Decimal("14999.00"),
    )

    m2 = await material_repo.create(
        db_session,
        course_id=course.id,
        title="Rotational Dynamics Notes",
        subject="Physics",
        topic="Mechanics",
        material_type="pdf",
        resource_url="https://cdn.example.edu/jee/rotational.pdf",
        order_index=2,
    )
    m1 = await material_repo.create(
        db_session,
        course_id=course.id,
        title="Kinematics Lecture 1",
        subject="Physics",
        topic="Mechanics",
        material_type="video",
        resource_url="https://cdn.example.edu/jee/kinematics-1.mp4",
        order_index=1,
        duration_minutes=55,
    )
    await db_session.commit()

    fetched_course = await course_repo.get_by_id_or_raise(
        db_session, course.id, include_materials=True
    )
    assert [m.id for m in fetched_course.materials] == [m1.id, m2.id]

    fetched_material = await material_repo.get_by_id_or_raise(
        db_session, m1.id, include_course=True
    )
    assert fetched_material.course.id == course.id
    assert fetched_material.course.code == "JEE-2027-REL"


async def test_active_queries_exclude_soft_deleted_records(db_session: AsyncSession) -> None:
    """Normal queries never return soft-deleted courses or materials."""
    c_active = await course_repo.create(
        db_session,
        code="NEET-ACTIVE",
        title="NEET Biology Masterclass",
        exam_category="NEET",
        instructor_name="Dr. S. Nair",
    )
    c_deleted = await course_repo.create(
        db_session,
        code="NEET-ARCHIVED",
        title="NEET Old Syllabus",
        exam_category="NEET",
        instructor_name="Dr. S. Nair",
    )
    mat_active = await material_repo.create(
        db_session,
        course_id=c_active.id,
        title="Cell Biology PDF",
        subject="Biology",
        material_type="pdf",
        resource_url="https://cdn.example.edu/neet/cell.pdf",
        order_index=1,
    )
    mat_deleted = await material_repo.create(
        db_session,
        course_id=c_active.id,
        title="Outdated Notes",
        subject="Biology",
        material_type="notes",
        resource_url="https://cdn.example.edu/neet/old.pdf",
        order_index=2,
    )
    await material_repo.soft_delete(db_session, mat_deleted.id)
    await course_repo.soft_delete(db_session, c_deleted.id)
    await db_session.commit()

    # Course queries
    assert await course_repo.get_by_id(db_session, c_deleted.id) is None
    active_courses, total_courses = await course_repo.list_active(db_session, exam_category="NEET")
    assert [c.id for c in active_courses] == [c_active.id]
    assert total_courses == 1

    # Archived course queries still see the deleted course
    archived_courses, archived_total = await course_repo.list_archived(db_session)
    assert any(c.id == c_deleted.id for c in archived_courses)
    assert archived_total >= 1

    # Material queries & eager loading exclude soft-deleted materials
    assert await material_repo.get_by_id(db_session, mat_deleted.id) is None
    course_materials, mat_total = await material_repo.list_by_course(db_session, c_active.id)
    assert [m.id for m in course_materials] == [mat_active.id]
    assert mat_total == 1

    course_with_mats = await course_repo.get_by_id_or_raise(
        db_session, c_active.id, include_materials=True
    )
    assert [m.id for m in course_with_mats.materials] == [mat_active.id]


async def test_material_queries_exclude_materials_of_soft_deleted_course(
    db_session: AsyncSession,
) -> None:
    """Materials under a soft-deleted course are hidden from active material queries."""
    course = await course_repo.create(
        db_session,
        code="UPSC-TEMP",
        title="UPSC GS Foundation",
        exam_category="UPSC",
        instructor_name="Prof. R. Iyer",
    )
    material = await material_repo.create(
        db_session,
        course_id=course.id,
        title="Polity Handbook",
        subject="Polity",
        material_type="pdf",
        resource_url="https://cdn.example.edu/upsc/polity.pdf",
    )
    await course_repo.soft_delete(db_session, course.id)
    await db_session.commit()

    assert await material_repo.get_by_id(db_session, material.id) is None
    with pytest.raises(RecordNotFoundError):
        await material_repo.list_by_course(db_session, course.id)


async def test_update_and_validation_errors(db_session: AsyncSession) -> None:
    """Repositories update allowed fields and reject restricted/invalid updates."""
    course = await course_repo.create(
        db_session,
        code="GATE-CS-01",
        title="GATE CS Core",
        exam_category="GATE",
        instructor_name="Prof. K. Rao",
        fee_inr=Decimal("9999.00"),
    )
    updated = await course_repo.update(
        db_session,
        course.id,
        title="GATE CS Complete 2027",
        fee_inr=Decimal("11999.00"),
    )
    assert updated.title == "GATE CS Complete 2027"
    assert updated.fee_inr == Decimal("11999.00")

    with pytest.raises(ValidationError):
        await course_repo.update(db_session, course.id, is_deleted=True)

    # Active unique code check
    await course_repo.create(
        db_session,
        code="GATE-CS-02",
        title="GATE CS Test Series",
        exam_category="GATE",
        instructor_name="Prof. K. Rao",
    )
    with pytest.raises(ConflictError):
        await course_repo.create(
            db_session,
            code="GATE-CS-02",
            title="Duplicate Active Code",
            exam_category="GATE",
            instructor_name="Prof. K. Rao",
        )
