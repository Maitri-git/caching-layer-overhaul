"""Course business service with versioned cache-aside and cross-entity invalidation."""

from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import RecordNotFoundError
from app.repositories.course_repo import CourseRepository
from app.services.cache_manager import CacheManager
from app.services.dto import (
    CourseDetailDTO,
    CourseDTO,
    PaginatedDTO,
    ServiceResponse,
)


def _paginated_courses_to_dict(page: PaginatedDTO[CourseDTO]) -> dict[str, Any]:
    return {
        "items": [item.to_dict() for item in page.items],
        "total": page.total,
        "offset": page.offset,
        "limit": page.limit,
    }


def _paginated_courses_from_dict(payload: dict[str, Any]) -> PaginatedDTO[CourseDTO]:
    return PaginatedDTO(
        items=[CourseDTO.from_dict(item) for item in payload["items"]],
        total=int(payload["total"]),
        offset=int(payload["offset"]),
        limit=int(payload["limit"]),
    )


class CourseService:
    """Coordinates Course persistence and Redis cache consistency."""

    def __init__(
        self,
        cache: CacheManager,
        repo: CourseRepository | None = None,
    ) -> None:
        self._cache = cache
        self._repo = repo or CourseRepository()

    async def get_course(
        self,
        session: AsyncSession,
        course_id: int,
        *,
        include_materials: bool = False,
    ) -> ServiceResponse[CourseDTO | CourseDetailDTO]:
        """Fetch an active Course using version-guarded cache-aside."""
        keys = self._cache.keys
        if include_materials:

            async def _load_detail() -> CourseDetailDTO:
                course = await self._repo.get_by_id_or_raise(
                    session, course_id, include_materials=True
                )
                return CourseDetailDTO.from_model(course)

            dto, status = await self._cache.get_or_load_item(
                data_key=keys.course_detail(course_id),
                version_key=keys.course_materials_version(course_id),
                loader=_load_detail,
                to_dict=lambda item: item.to_dict(),
                from_dict=CourseDetailDTO.from_dict,
            )
            return ServiceResponse(data=dto, cache_status=status)

        async def _load_course() -> CourseDTO:
            course = await self._repo.get_by_id_or_raise(session, course_id)
            return CourseDTO.from_model(course)

        dto, status = await self._cache.get_or_load_item(
            data_key=keys.course_item(course_id),
            version_key=keys.course_item_version(course_id),
            loader=_load_course,
            to_dict=lambda item: item.to_dict(),
            from_dict=CourseDTO.from_dict,
        )
        return ServiceResponse(data=dto, cache_status=status)

    async def list_courses(
        self,
        session: AsyncSession,
        *,
        offset: int = 0,
        limit: int = 20,
        exam_category: str | None = None,
        is_published: bool | None = None,
    ) -> ServiceResponse[PaginatedDTO[CourseDTO]]:
        """Return paginated active Courses using a versioned list namespace."""
        keys = self._cache.keys

        async def _load_list() -> PaginatedDTO[CourseDTO]:
            items, total = await self._repo.list_active(
                session,
                offset=offset,
                limit=limit,
                exam_category=exam_category,
                is_published=is_published,
            )
            return PaginatedDTO(
                items=[CourseDTO.from_model(c) for c in items],
                total=total,
                offset=offset,
                limit=limit,
            )

        page, status = await self._cache.get_or_load_list(
            version_key=keys.courses_list_version(),
            list_key_builder=lambda ver: keys.courses_list(
                ver,
                offset=offset,
                limit=limit,
                exam_category=exam_category,
                is_published=is_published,
            ),
            loader=_load_list,
            to_dict=_paginated_courses_to_dict,
            from_dict=_paginated_courses_from_dict,
        )
        return ServiceResponse(data=page, cache_status=status)

    async def create_course(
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
    ) -> CourseDTO:
        """Create a Course, commit PostgreSQL first, then bump course list version."""
        course = await self._repo.create(
            session,
            code=code,
            title=title,
            exam_category=exam_category,
            instructor_name=instructor_name,
            fee_inr=fee_inr,
            description=description,
            is_published=is_published,
        )
        await session.commit()

        await self._cache.delete_and_bump(
            version_keys=[self._cache.keys.courses_list_version()],
        )
        return CourseDTO.from_model(course)

    async def update_course(
        self,
        session: AsyncSession,
        course_id: int,
        **fields: Any,
    ) -> CourseDTO:
        """Update an active Course, commit first, then invalidate course and list caches."""
        course = await self._repo.update(session, course_id, **fields)
        await session.commit()

        keys = self._cache.keys
        await self._cache.delete_and_bump(
            data_keys=[keys.course_item(course_id), keys.course_detail(course_id)],
            version_keys=[
                keys.course_item_version(course_id),
                keys.courses_list_version(),
                keys.course_materials_version(course_id),
            ],
        )
        return CourseDTO.from_model(course)

    async def soft_delete_course(self, session: AsyncSession, course_id: int) -> CourseDTO:
        """Soft-delete a Course (7-year retention) and invalidate course & material caches."""
        child_material_ids = await self._repo.list_active_material_ids(session, course_id)
        course = await self._repo.soft_delete(session, course_id)
        await session.commit()

        await self._invalidate_course_and_materials(course_id, child_material_ids)
        return CourseDTO.from_model(course)

    async def restore_course(self, session: AsyncSession, course_id: int) -> CourseDTO:
        """Restore a soft-deleted Course and invalidate course & material caches."""
        course = await self._repo.restore(session, course_id)
        child_material_ids = await self._repo.list_active_material_ids(session, course_id)
        await session.commit()

        await self._invalidate_course_and_materials(course_id, child_material_ids)
        return CourseDTO.from_model(course)

    async def _invalidate_course_and_materials(
        self,
        course_id: int,
        child_material_ids: list[int],
    ) -> None:
        """Invalidate course caches, list caches, and individually cached child materials."""
        keys = self._cache.keys
        data_keys = [
            keys.course_item(course_id),
            keys.course_detail(course_id),
            *(keys.material_item(mid) for mid in child_material_ids),
        ]
        version_keys = [
            keys.course_item_version(course_id),
            keys.courses_list_version(),
            keys.course_materials_version(course_id),
            keys.materials_list_version(),
            *(keys.material_item_version(mid) for mid in child_material_ids),
        ]
        await self._cache.delete_and_bump(data_keys=data_keys, version_keys=version_keys)

    async def list_archived_courses(
        self,
        session: AsyncSession,
        *,
        offset: int = 0,
        limit: int = 20,
    ) -> ServiceResponse[PaginatedDTO[CourseDTO]]:
        """Retrieve soft-deleted Courses directly from PostgreSQL (bypasses active cache)."""
        items, total = await self._repo.list_archived(session, offset=offset, limit=limit)
        page = PaginatedDTO(
            items=[CourseDTO.from_model(c) for c in items],
            total=total,
            offset=offset,
            limit=limit,
        )
        return ServiceResponse(data=page, cache_status="BYPASS")

    async def get_archived_course(
        self,
        session: AsyncSession,
        course_id: int,
    ) -> ServiceResponse[CourseDTO]:
        """Retrieve a single soft-deleted Course directly from PostgreSQL."""
        course = await self._repo.get_archived_by_id(session, course_id)
        if course is None:
            raise RecordNotFoundError(f"Archived course with id={course_id} was not found.")
        return ServiceResponse(data=CourseDTO.from_model(course), cache_status="BYPASS")
