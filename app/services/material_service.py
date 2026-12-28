"""StudyMaterial service with versioned cache-aside and cross-entity invalidation."""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import RecordNotFoundError
from app.repositories.material_repo import StudyMaterialRepository
from app.services.cache_manager import CacheManager
from app.services.dto import PaginatedDTO, ServiceResponse, StudyMaterialDTO


def _paginated_materials_to_dict(page: PaginatedDTO[StudyMaterialDTO]) -> dict[str, Any]:
    return {
        "items": [item.to_dict() for item in page.items],
        "total": page.total,
        "offset": page.offset,
        "limit": page.limit,
    }


def _paginated_materials_from_dict(payload: dict[str, Any]) -> PaginatedDTO[StudyMaterialDTO]:
    return PaginatedDTO(
        items=[StudyMaterialDTO.from_dict(item) for item in payload["items"]],
        total=int(payload["total"]),
        offset=int(payload["offset"]),
        limit=int(payload["limit"]),
    )


class StudyMaterialService:
    """Coordinates StudyMaterial persistence and cross-entity cache invalidation."""

    def __init__(
        self,
        cache: CacheManager,
        repo: StudyMaterialRepository | None = None,
    ) -> None:
        self._cache = cache
        self._repo = repo or StudyMaterialRepository()

    async def get_material(
        self,
        session: AsyncSession,
        material_id: int,
    ) -> ServiceResponse[StudyMaterialDTO]:
        """Fetch an active StudyMaterial using version-guarded cache-aside."""
        keys = self._cache.keys

        async def _load_material() -> StudyMaterialDTO:
            material = await self._repo.get_by_id_or_raise(session, material_id)
            return StudyMaterialDTO.from_model(material)

        dto, status = await self._cache.get_or_load_item(
            data_key=keys.material_item(material_id),
            version_key=keys.material_item_version(material_id),
            loader=_load_material,
            to_dict=lambda item: item.to_dict(),
            from_dict=StudyMaterialDTO.from_dict,
        )
        return ServiceResponse(data=dto, cache_status=status)

    async def list_materials(
        self,
        session: AsyncSession,
        *,
        offset: int = 0,
        limit: int = 20,
        course_id: int | None = None,
        subject: str | None = None,
        material_type: str | None = None,
    ) -> ServiceResponse[PaginatedDTO[StudyMaterialDTO]]:
        """Return paginated active StudyMaterials using the global materials version."""
        keys = self._cache.keys

        async def _load_list() -> PaginatedDTO[StudyMaterialDTO]:
            items, total = await self._repo.list_active(
                session,
                offset=offset,
                limit=limit,
                course_id=course_id,
                subject=subject,
                material_type=material_type,
            )
            return PaginatedDTO(
                items=[StudyMaterialDTO.from_model(m) for m in items],
                total=total,
                offset=offset,
                limit=limit,
            )

        page, status = await self._cache.get_or_load_list(
            version_key=keys.materials_list_version(),
            list_key_builder=lambda ver: keys.materials_list(
                ver,
                offset=offset,
                limit=limit,
                course_id=course_id,
                subject=subject,
                material_type=material_type,
            ),
            loader=_load_list,
            to_dict=_paginated_materials_to_dict,
            from_dict=_paginated_materials_from_dict,
        )
        return ServiceResponse(data=page, cache_status=status)

    async def list_materials_by_course(
        self,
        session: AsyncSession,
        course_id: int,
        *,
        offset: int = 0,
        limit: int = 50,
    ) -> ServiceResponse[PaginatedDTO[StudyMaterialDTO]]:
        """Return paginated active StudyMaterials for a specific Course."""
        keys = self._cache.keys

        async def _load_course_materials() -> PaginatedDTO[StudyMaterialDTO]:
            items, total = await self._repo.list_by_course(
                session,
                course_id,
                offset=offset,
                limit=limit,
            )
            return PaginatedDTO(
                items=[StudyMaterialDTO.from_model(m) for m in items],
                total=total,
                offset=offset,
                limit=limit,
            )

        page, status = await self._cache.get_or_load_list(
            version_key=keys.course_materials_version(course_id),
            list_key_builder=lambda ver: keys.course_materials_list(
                course_id,
                ver,
                offset=offset,
                limit=limit,
            ),
            loader=_load_course_materials,
            to_dict=_paginated_materials_to_dict,
            from_dict=_paginated_materials_from_dict,
        )
        return ServiceResponse(data=page, cache_status=status)

    async def create_material(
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
    ) -> StudyMaterialDTO:
        """Create a StudyMaterial, commit first, then invalidate affected list & course caches."""
        material = await self._repo.create(
            session,
            course_id=course_id,
            title=title,
            subject=subject,
            material_type=material_type,
            resource_url=resource_url,
            topic=topic,
            order_index=order_index,
            duration_minutes=duration_minutes,
        )
        await session.commit()

        await self._invalidate_after_material_mutation(
            material_id=material.id,
            course_ids=[course_id],
            delete_item=False,
        )
        return StudyMaterialDTO.from_model(material)

    async def update_material(
        self,
        session: AsyncSession,
        material_id: int,
        **fields: Any,
    ) -> StudyMaterialDTO:
        """Update a StudyMaterial and invalidate both old and new course caches if reassigned."""
        existing = await self._repo.get_by_id_or_raise(session, material_id)
        old_course_id = existing.course_id

        updated = await self._repo.update(session, material_id, **fields)
        await session.commit()

        affected_courses = sorted({old_course_id, updated.course_id})
        await self._invalidate_after_material_mutation(
            material_id=material_id,
            course_ids=affected_courses,
            delete_item=True,
        )
        return StudyMaterialDTO.from_model(updated)

    async def soft_delete_material(
        self,
        session: AsyncSession,
        material_id: int,
    ) -> StudyMaterialDTO:
        """Soft-delete a StudyMaterial and invalidate material & parent course caches."""
        deleted = await self._repo.soft_delete(session, material_id)
        await session.commit()

        await self._invalidate_after_material_mutation(
            material_id=material_id,
            course_ids=[deleted.course_id],
            delete_item=True,
        )
        return StudyMaterialDTO.from_model(deleted)

    async def restore_material(
        self,
        session: AsyncSession,
        material_id: int,
    ) -> StudyMaterialDTO:
        """Restore a soft-deleted StudyMaterial and invalidate material & parent course caches."""
        restored = await self._repo.restore(session, material_id)
        await session.commit()

        await self._invalidate_after_material_mutation(
            material_id=material_id,
            course_ids=[restored.course_id],
            delete_item=True,
        )
        return StudyMaterialDTO.from_model(restored)

    async def _invalidate_after_material_mutation(
        self,
        *,
        material_id: int,
        course_ids: list[int],
        delete_item: bool,
    ) -> None:
        """Invalidate material item, global list, course material-list, and course detail caches."""
        keys = self._cache.keys
        data_keys = [keys.course_detail(cid) for cid in course_ids]
        version_keys = [
            keys.materials_list_version(),
            *(keys.course_materials_version(cid) for cid in course_ids),
        ]
        if delete_item:
            data_keys.append(keys.material_item(material_id))
            version_keys.append(keys.material_item_version(material_id))

        await self._cache.delete_and_bump(data_keys=data_keys, version_keys=version_keys)

    async def list_archived_materials(
        self,
        session: AsyncSession,
        *,
        offset: int = 0,
        limit: int = 20,
        course_id: int | None = None,
    ) -> ServiceResponse[PaginatedDTO[StudyMaterialDTO]]:
        """Retrieve soft-deleted StudyMaterials directly from PostgreSQL (bypasses cache)."""
        items, total = await self._repo.list_archived(
            session,
            offset=offset,
            limit=limit,
            course_id=course_id,
        )
        page = PaginatedDTO(
            items=[StudyMaterialDTO.from_model(m) for m in items],
            total=total,
            offset=offset,
            limit=limit,
        )
        return ServiceResponse(data=page, cache_status="BYPASS")

    async def get_archived_material(
        self,
        session: AsyncSession,
        material_id: int,
    ) -> ServiceResponse[StudyMaterialDTO]:
        """Retrieve a single soft-deleted StudyMaterial directly from PostgreSQL."""
        material = await self._repo.get_archived_by_id(session, material_id)
        if material is None:
            raise RecordNotFoundError(
                f"Archived study material with id={material_id} was not found."
            )
        return ServiceResponse(data=StudyMaterialDTO.from_model(material), cache_status="BYPASS")
