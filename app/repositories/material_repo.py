"""Repository for StudyMaterial persistence, soft deletion, restoration, and archived queries."""

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import ConflictError, RecordNotFoundError, ValidationError
from app.models.base import utc_now
from app.models.course import Course
from app.models.material import StudyMaterial

_UPDATABLE_MATERIAL_FIELDS = frozenset(
    {
        "course_id",
        "title",
        "subject",
        "topic",
        "material_type",
        "resource_url",
        "order_index",
        "duration_minutes",
    }
)


class StudyMaterialRepository:
    """Async repository encapsulating SQLAlchemy operations for StudyMaterial records."""

    async def _ensure_active_course(self, session: AsyncSession, course_id: int) -> Course:
        """Verify the parent Course exists and is not soft-deleted."""
        stmt = select(Course).where(Course.id == course_id, Course.is_deleted.is_(False))
        course = (await session.execute(stmt)).scalar_one_or_none()
        if course is None:
            raise RecordNotFoundError(f"Active course with id={course_id} was not found.")
        return course

    async def create(
        self,
        session: AsyncSession,
        *,
        course_id: int,
        title: str,
        subject: str,
        material_type: str,
        resource_url: str,
        topic: str | None = None,
        order_index: int = 0,
        duration_minutes: int | None = None,
    ) -> StudyMaterial:
        """Create a new StudyMaterial under an active Course."""
        await self._ensure_active_course(session, course_id)

        material = StudyMaterial(
            course_id=course_id,
            title=title,
            subject=subject,
            topic=topic,
            material_type=material_type,
            resource_url=resource_url,
            order_index=order_index,
            duration_minutes=duration_minutes,
        )
        session.add(material)
        await session.flush()
        await session.refresh(material)
        return material

    async def get_by_id(
        self,
        session: AsyncSession,
        material_id: int,
        *,
        include_course: bool = False,
    ) -> StudyMaterial | None:
        """Fetch an active StudyMaterial belonging to an active Course."""
        stmt = (
            select(StudyMaterial)
            .join(Course, StudyMaterial.course_id == Course.id)
            .where(
                StudyMaterial.id == material_id,
                StudyMaterial.is_deleted.is_(False),
                Course.is_deleted.is_(False),
            )
        )
        if include_course:
            stmt = stmt.options(selectinload(StudyMaterial.course))
        return (await session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_or_raise(
        self,
        session: AsyncSession,
        material_id: int,
        *,
        include_course: bool = False,
    ) -> StudyMaterial:
        """Fetch an active StudyMaterial or raise RecordNotFoundError."""
        material = await self.get_by_id(
            session,
            material_id,
            include_course=include_course,
        )
        if material is None:
            raise RecordNotFoundError(f"Active study material with id={material_id} was not found.")
        return material

    async def list_active(
        self,
        session: AsyncSession,
        *,
        offset: int = 0,
        limit: int = 20,
        course_id: int | None = None,
        subject: str | None = None,
        material_type: str | None = None,
    ) -> tuple[list[StudyMaterial], int]:
        """Return paginated active study materials whose parent courses are also active."""
        filters = [
            StudyMaterial.is_deleted.is_(False),
            Course.is_deleted.is_(False),
        ]
        if course_id is not None:
            filters.append(StudyMaterial.course_id == course_id)
        if subject is not None:
            filters.append(StudyMaterial.subject == subject)
        if material_type is not None:
            filters.append(StudyMaterial.material_type == material_type)

        count_stmt = (
            select(func.count(StudyMaterial.id))
            .select_from(StudyMaterial)
            .join(Course, StudyMaterial.course_id == Course.id)
            .where(*filters)
        )
        total = int((await session.execute(count_stmt)).scalar_one())

        items_stmt = (
            select(StudyMaterial)
            .join(Course, StudyMaterial.course_id == Course.id)
            .where(*filters)
            .order_by(
                StudyMaterial.course_id.asc(),
                StudyMaterial.order_index.asc(),
                StudyMaterial.id.asc(),
            )
            .offset(offset)
            .limit(limit)
        )
        items = list((await session.execute(items_stmt)).scalars().all())
        return items, total

    async def list_by_course(
        self,
        session: AsyncSession,
        course_id: int,
        *,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[StudyMaterial], int]:
        """Return active study materials for an active Course."""
        await self._ensure_active_course(session, course_id)
        return await self.list_active(
            session,
            offset=offset,
            limit=limit,
            course_id=course_id,
        )

    async def update(
        self,
        session: AsyncSession,
        material_id: int,
        **fields: Any,
    ) -> StudyMaterial:
        """Update allowed fields on an active StudyMaterial."""
        invalid_fields = set(fields) - _UPDATABLE_MATERIAL_FIELDS
        if invalid_fields:
            raise ValidationError(
                f"Cannot update restricted or unknown material fields: {sorted(invalid_fields)}"
            )

        material = await self.get_by_id_or_raise(session, material_id)
        if "course_id" in fields and fields["course_id"] != material.course_id:
            if fields["course_id"] is None:
                raise ValidationError("course_id cannot be null.")
            await self._ensure_active_course(session, fields["course_id"])

        for key, value in fields.items():
            setattr(material, key, value)
        material.updated_at = utc_now()

        await session.flush()
        await session.refresh(material)
        return material

    async def soft_delete(self, session: AsyncSession, material_id: int) -> StudyMaterial:
        """Soft-delete a StudyMaterial and set its 7-year retention deadline."""
        stmt = select(StudyMaterial).where(StudyMaterial.id == material_id)
        material = (await session.execute(stmt)).scalar_one_or_none()
        if material is None:
            raise RecordNotFoundError(f"Study material with id={material_id} was not found.")
        if material.is_deleted:
            raise ConflictError(f"Study material with id={material_id} is already soft-deleted.")

        material.soft_delete()
        await session.flush()
        await session.refresh(material)
        return material

    async def restore(self, session: AsyncSession, material_id: int) -> StudyMaterial:
        """Restore a soft-deleted StudyMaterial if its parent Course is active."""
        stmt = select(StudyMaterial).where(StudyMaterial.id == material_id)
        material = (await session.execute(stmt)).scalar_one_or_none()
        if material is None:
            raise RecordNotFoundError(f"Study material with id={material_id} was not found.")
        if not material.is_deleted:
            raise ConflictError(f"Study material with id={material_id} is not soft-deleted.")

        parent_stmt = select(Course).where(Course.id == material.course_id)
        parent = (await session.execute(parent_stmt)).scalar_one_or_none()
        if parent is None or parent.is_deleted:
            raise ConflictError(
                f"Cannot restore study material id={material_id} while parent course "
                f"id={material.course_id} is soft-deleted."
            )

        material.restore()
        await session.flush()
        await session.refresh(material)
        return material

    async def list_archived(
        self,
        session: AsyncSession,
        *,
        offset: int = 0,
        limit: int = 20,
        course_id: int | None = None,
    ) -> tuple[list[StudyMaterial], int]:
        """Return soft-deleted StudyMaterial records for administrative inspection."""
        filters = [StudyMaterial.is_deleted.is_(True)]
        if course_id is not None:
            filters.append(StudyMaterial.course_id == course_id)

        count_stmt = select(func.count(StudyMaterial.id)).where(*filters)
        total = int((await session.execute(count_stmt)).scalar_one())

        items_stmt = (
            select(StudyMaterial)
            .where(*filters)
            .order_by(StudyMaterial.deleted_at.desc(), StudyMaterial.id.desc())
            .offset(offset)
            .limit(limit)
        )
        items = list((await session.execute(items_stmt)).scalars().all())
        return items, total

    async def get_archived_by_id(
        self,
        session: AsyncSession,
        material_id: int,
    ) -> StudyMaterial | None:
        """Fetch a single soft-deleted StudyMaterial by ID for administrative inspection."""
        stmt = select(StudyMaterial).where(
            StudyMaterial.id == material_id,
            StudyMaterial.is_deleted.is_(True),
        )
        return (await session.execute(stmt)).scalar_one_or_none()
