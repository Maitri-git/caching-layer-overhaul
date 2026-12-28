"""FastAPI endpoints for StudyMaterials, including soft deletion, restoration, and archives."""

from typing import Annotated

from fastapi import APIRouter, Path, Query, Response, status

from app.api.v1.deps import DbSession, MaterialServiceDep
from app.schemas import (
    MaterialType,
    PaginatedResponse,
    StudyMaterialCreate,
    StudyMaterialResponse,
    StudyMaterialUpdate,
)

router = APIRouter(prefix="/materials", tags=["Study Materials"])

MaterialIdPath = Annotated[int, Path(gt=0, description="Positive StudyMaterial ID")]
OffsetQuery = Annotated[int, Query(ge=0)]
LimitQuery = Annotated[int, Query(ge=1, le=100)]


@router.get("", response_model=PaginatedResponse[StudyMaterialResponse])
async def list_materials(
    response: Response,
    session: DbSession,
    service: MaterialServiceDep,
    offset: OffsetQuery = 0,
    limit: LimitQuery = 20,
    course_id: Annotated[int | None, Query(gt=0)] = None,
    subject: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    material_type: Annotated[MaterialType | None, Query()] = None,
) -> PaginatedResponse[StudyMaterialResponse]:
    """List active study materials with pagination and optional filtering."""
    result = await service.list_materials(
        session,
        offset=offset,
        limit=limit,
        course_id=course_id,
        subject=subject,
        material_type=material_type,
    )
    response.headers["X-Cache"] = result.cache_status
    return PaginatedResponse[StudyMaterialResponse](
        items=[StudyMaterialResponse.model_validate(item) for item in result.data.items],
        total=result.data.total,
        offset=result.data.offset,
        limit=result.data.limit,
    )


@router.get("/archived", response_model=PaginatedResponse[StudyMaterialResponse])
async def list_archived_materials(
    response: Response,
    session: DbSession,
    service: MaterialServiceDep,
    offset: OffsetQuery = 0,
    limit: LimitQuery = 20,
    course_id: Annotated[int | None, Query(gt=0)] = None,
) -> PaginatedResponse[StudyMaterialResponse]:
    """List soft-deleted study materials retained under the 7-year policy (bypasses cache)."""
    result = await service.list_archived_materials(
        session,
        offset=offset,
        limit=limit,
        course_id=course_id,
    )
    response.headers["X-Cache"] = result.cache_status
    return PaginatedResponse[StudyMaterialResponse](
        items=[StudyMaterialResponse.model_validate(item) for item in result.data.items],
        total=result.data.total,
        offset=result.data.offset,
        limit=result.data.limit,
    )


@router.get("/archived/{material_id}", response_model=StudyMaterialResponse)
async def get_archived_material(
    material_id: MaterialIdPath,
    response: Response,
    session: DbSession,
    service: MaterialServiceDep,
) -> StudyMaterialResponse:
    """Retrieve a single soft-deleted study material by ID (bypasses active cache)."""
    result = await service.get_archived_material(session, material_id)
    response.headers["X-Cache"] = result.cache_status
    return StudyMaterialResponse.model_validate(result.data)


@router.get("/{material_id}", response_model=StudyMaterialResponse)
async def get_material(
    material_id: MaterialIdPath,
    response: Response,
    session: DbSession,
    service: MaterialServiceDep,
) -> StudyMaterialResponse:
    """Retrieve an active study material by ID."""
    result = await service.get_material(session, material_id)
    response.headers["X-Cache"] = result.cache_status
    return StudyMaterialResponse.model_validate(result.data)


@router.post("", response_model=StudyMaterialResponse, status_code=status.HTTP_201_CREATED)
async def create_material(
    payload: StudyMaterialCreate,
    session: DbSession,
    service: MaterialServiceDep,
) -> StudyMaterialResponse:
    """Create a new study material under an active course."""
    created = await service.create_material(
        session,
        course_id=payload.course_id,
        title=payload.title,
        subject=payload.subject,
        topic=payload.topic,
        material_type=payload.material_type,
        resource_url=str(payload.resource_url),
        order_index=payload.order_index,
        duration_minutes=payload.duration_minutes,
    )
    return StudyMaterialResponse.model_validate(created)


@router.patch("/{material_id}", response_model=StudyMaterialResponse)
async def update_material(
    material_id: MaterialIdPath,
    payload: StudyMaterialUpdate,
    session: DbSession,
    service: MaterialServiceDep,
) -> StudyMaterialResponse:
    """Update an active study material and perform cross-entity cache invalidation."""
    updates = payload.model_dump(exclude_unset=True)
    if "resource_url" in updates and updates["resource_url"] is not None:
        updates["resource_url"] = str(updates["resource_url"])
    updated = await service.update_material(session, material_id, **updates)
    return StudyMaterialResponse.model_validate(updated)


@router.delete("/{material_id}", response_model=StudyMaterialResponse)
async def soft_delete_material(
    material_id: MaterialIdPath,
    session: DbSession,
    service: MaterialServiceDep,
) -> StudyMaterialResponse:
    """Soft-delete a study material under the 7-year retention policy."""
    deleted = await service.soft_delete_material(session, material_id)
    return StudyMaterialResponse.model_validate(deleted)


@router.post("/{material_id}/restore", response_model=StudyMaterialResponse)
async def restore_material(
    material_id: MaterialIdPath,
    session: DbSession,
    service: MaterialServiceDep,
) -> StudyMaterialResponse:
    """Restore a soft-deleted study material back to active state."""
    restored = await service.restore_material(session, material_id)
    return StudyMaterialResponse.model_validate(restored)
