"""Repository for Course persistence, soft deletion, restoration, and archived queries."""

from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, with_loader_criteria

from app.core.exceptions import ConflictError, RecordNotFoundError, ValidationError
from app.models.base import utc_now
from app.models.course import Course
from app.models.material import StudyMaterial

_UPDATABLE_COURSE_FIELDS = frozenset(
    {"code", "title", "description", "exam_category", "instructor_name", "fee_inr", "is_published"}
)


class CourseRepository:
    """Async repository encapsulating SQLAlchemy operations for Course records."""

    async def create(
        self,
        session: AsyncSession,
        *,
        code: str,
        title: str,
        exam_category: str,
        instructor_name: str,
        fee_inr: Decimal = Decimal("0.00"),
        description: str | None = None,
        is_published: bool = True,
    ) -> Course:
        """Create a new active Course and flush to PostgreSQL."""
        course = Course(
            code=code,
            title=title,
            description=description,
            exam_category=exam_category,
            instructor_name=instructor_name,
            fee_inr=fee_inr,
            is_published=is_published,
        )
        session.add(course)
        try:
            await session.flush()
        except IntegrityError as exc:
            await session.rollback()
            raise ConflictError(f"An active course with code '{code}' already exists.") from exc
        await session.refresh(course)
        return course

    async def get_by_id(
        self,
        session: AsyncSession,
        course_id: int,
        *,
        include_materials: bool = False,
    ) -> Course | None:
        """Fetch an active (non-deleted) Course by ID."""
        stmt = select(Course).where(Course.id == course_id, Course.is_deleted.is_(False))
        if include_materials:
            stmt = stmt.options(
                selectinload(Course.materials),
                with_loader_criteria(StudyMaterial, StudyMaterial.is_deleted.is_(False)),
            )
        result = await session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_id_or_raise(
        self,
        session: AsyncSession,
        course_id: int,
        *,
        include_materials: bool = False,
    ) -> Course:
        """Fetch an active Course by ID or raise RecordNotFoundError."""
        course = await self.get_by_id(
            session,
            course_id,
            include_materials=include_materials,
        )
        if course is None:
            raise RecordNotFoundError(f"Active course with id={course_id} was not found.")
        return course

    async def list_active(
        self,
        session: AsyncSession,
        *,
        offset: int = 0,
        limit: int = 20,
        exam_category: str | None = None,
        is_published: bool | None = None,
    ) -> tuple[list[Course], int]:
        """Return paginated active courses and total count, excluding soft-deleted rows."""
        filters = [Course.is_deleted.is_(False)]
        if exam_category is not None:
            filters.append(Course.exam_category == exam_category)
        if is_published is not None:
            filters.append(Course.is_published.is_(is_published))

        count_stmt = select(func.count(Course.id)).where(*filters)
        total = int((await session.execute(count_stmt)).scalar_one())

        items_stmt = (
            select(Course)
            .where(*filters)
            .order_by(Course.created_at.desc(), Course.id.desc())
            .offset(offset)
            .limit(limit)
        )
        items = list((await session.execute(items_stmt)).scalars().all())
        return items, total

    async def update(
        self,
        session: AsyncSession,
        course_id: int,
        **fields: Any,
    ) -> Course:
        """Update allowed fields on an active Course."""
        invalid_fields = set(fields) - _UPDATABLE_COURSE_FIELDS
        if invalid_fields:
            raise ValidationError(
                f"Cannot update restricted or unknown course fields: {sorted(invalid_fields)}"
            )

        course = await self.get_by_id_or_raise(session, course_id)
        for key, value in fields.items():
            setattr(course, key, value)
        course.updated_at = utc_now()

        try:
            await session.flush()
        except IntegrityError as exc:
            await session.rollback()
            raise ConflictError(
                f"Course update conflicted with an existing active course code '{course.code}'."
            ) from exc
        await session.refresh(course)
        return course

    async def soft_delete(self, session: AsyncSession, course_id: int) -> Course:
        """Soft-delete a Course and set its 7-year retention deadline."""
        stmt = select(Course).where(Course.id == course_id)
        course = (await session.execute(stmt)).scalar_one_or_none()
        if course is None:
            raise RecordNotFoundError(f"Course with id={course_id} was not found.")
        if course.is_deleted:
            raise ConflictError(f"Course with id={course_id} is already soft-deleted.")

        course.soft_delete()
        await session.flush()
        await session.refresh(course)
        return course

    async def restore(self, session: AsyncSession, course_id: int) -> Course:
        """Restore a soft-deleted Course back to active state."""
        stmt = select(Course).where(Course.id == course_id)
        course = (await session.execute(stmt)).scalar_one_or_none()
        if course is None:
            raise RecordNotFoundError(f"Course with id={course_id} was not found.")
        if not course.is_deleted:
            raise ConflictError(f"Course with id={course_id} is not soft-deleted.")

        course.restore()
        try:
            await session.flush()
        except IntegrityError as exc:
            await session.rollback()
            raise ConflictError(
                f"Cannot restore course id={course_id}: "
                f"active course code '{course.code}' already exists."
            ) from exc
        await session.refresh(course)
        return course

    async def list_archived(
        self,
        session: AsyncSession,
        *,
        offset: int = 0,
        limit: int = 20,
    ) -> tuple[list[Course], int]:
        """Return soft-deleted Course records for administrative/audit inspection."""
        filters = [Course.is_deleted.is_(True)]
        count_stmt = select(func.count(Course.id)).where(*filters)
        total = int((await session.execute(count_stmt)).scalar_one())

        items_stmt = (
            select(Course)
            .where(*filters)
            .order_by(Course.deleted_at.desc(), Course.id.desc())
            .offset(offset)
            .limit(limit)
        )
        items = list((await session.execute(items_stmt)).scalars().all())
        return items, total

    async def get_archived_by_id(
        self,
        session: AsyncSession,
        course_id: int,
    ) -> Course | None:
        """Fetch a single soft-deleted Course by ID for administrative inspection."""
        stmt = select(Course).where(Course.id == course_id, Course.is_deleted.is_(True))
        return (await session.execute(stmt)).scalar_one_or_none()

    async def list_active_material_ids(
        self,
        session: AsyncSession,
        course_id: int,
    ) -> list[int]:
        """Return IDs of active StudyMaterials belonging to a Course for cache invalidation."""
        stmt = select(StudyMaterial.id).where(
            StudyMaterial.course_id == course_id,
            StudyMaterial.is_deleted.is_(False),
        )
        return list((await session.execute(stmt)).scalars().all())
