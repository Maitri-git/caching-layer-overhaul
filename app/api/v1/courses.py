"""FastAPI endpoints for Courses, including soft deletion, restoration, and archives."""

from typing import Annotated

from fastapi import APIRouter, Path, Query, Response, status

from app.api.v1.deps import CourseServiceDep, DbSession, MaterialServiceDep
from app.schemas import (
    CourseCreate,
    CourseDetailResponse,
    CourseResponse,
    CourseUpdate,
    PaginatedResponse,
    StudyMaterialResponse,
)

router = APIRouter(prefix="/courses", tags=["Courses"])

CourseIdPath = Annotated[int, Path(gt=0, description="Positive Course ID")]
OffsetQuery = Annotated[int, Query(ge=0)]
LimitQuery = Annotated[int, Query(ge=1, le=100)]


@router.get("", response_model=PaginatedResponse[CourseResponse])
async def list_courses(
    response: Response,
    session: DbSession,
    service: CourseServiceDep,
    offset: OffsetQuery = 0,
    limit: LimitQuery = 20,
    exam_category: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
    is_published: Annotated[bool | None, Query()] = None,
) -> PaginatedResponse[CourseResponse]:
    """List active courses with pagination and optional filtering."""
    result = await service.list_courses(
        session,
        offset=offset,
        limit=limit,
        exam_category=exam_category,
        is_published=is_published,
    )
    response.headers["X-Cache"] = result.cache_status
    return PaginatedResponse[CourseResponse](
        items=[CourseResponse.model_validate(item) for item in result.data.items],
        total=result.data.total,
        offset=result.data.offset,
        limit=result.data.limit,
    )


@router.get("/archived", response_model=PaginatedResponse[CourseResponse])
async def list_archived_courses(
    response: Response,
    session: DbSession,
    service: CourseServiceDep,
    offset: OffsetQuery = 0,
    limit: LimitQuery = 20,
) -> PaginatedResponse[CourseResponse]:
    """List soft-deleted courses retained under the 7-year policy (bypasses active cache)."""
    result = await service.list_archived_courses(session, offset=offset, limit=limit)
    response.headers["X-Cache"] = result.cache_status
    return PaginatedResponse[CourseResponse](
        items=[CourseResponse.model_validate(item) for item in result.data.items],
        total=result.data.total,
        offset=result.data.offset,
        limit=result.data.limit,
    )


@router.get("/archived/{course_id}", response_model=CourseResponse)
async def get_archived_course(
    course_id: CourseIdPath,
    response: Response,
    session: DbSession,
    service: CourseServiceDep,
) -> CourseResponse:
    """Retrieve a single soft-deleted course by ID (bypasses active cache)."""
    result = await service.get_archived_course(session, course_id)
    response.headers["X-Cache"] = result.cache_status
    return CourseResponse.model_validate(result.data)


@router.get("/{course_id}", response_model=CourseDetailResponse | CourseResponse)
async def get_course(
    course_id: CourseIdPath,
    response: Response,
    session: DbSession,
    service: CourseServiceDep,
    include_materials: Annotated[bool, Query()] = False,
) -> CourseDetailResponse | CourseResponse:
    """Retrieve an active course by ID, optionally embedding its active study materials."""
    result = await service.get_course(
        session,
        course_id,
        include_materials=include_materials,
    )
    response.headers["X-Cache"] = result.cache_status
    if include_materials:
        return CourseDetailResponse.model_validate(result.data)
    return CourseResponse.model_validate(result.data)


@router.get(
    "/{course_id}/materials",
    response_model=PaginatedResponse[StudyMaterialResponse],
)
async def list_course_materials(
    course_id: CourseIdPath,
    response: Response,
    session: DbSession,
    material_service: MaterialServiceDep,
    offset: OffsetQuery = 0,
    limit: LimitQuery = 50,
) -> PaginatedResponse[StudyMaterialResponse]:
    """List active study materials belonging to an active course."""
    result = await material_service.list_materials_by_course(
        session,
        course_id,
        offset=offset,
        limit=limit,
    )
    response.headers["X-Cache"] = result.cache_status
    return PaginatedResponse[StudyMaterialResponse](
        items=[StudyMaterialResponse.model_validate(item) for item in result.data.items],
        total=result.data.total,
        offset=result.data.offset,
        limit=result.data.limit,
    )


@router.post("", response_model=CourseResponse, status_code=status.HTTP_201_CREATED)
async def create_course(
    payload: CourseCreate,
    session: DbSession,
    service: CourseServiceDep,
) -> CourseResponse:
    """Create a new active course."""
    created = await service.create_course(
        session,
        code=payload.code,
        title=payload.title,
        description=payload.description,
        exam_category=payload.exam_category,
        instructor_name=payload.instructor_name,
        fee_inr=payload.fee_inr,
        is_published=payload.is_published,
    )
    return CourseResponse.model_validate(created)


@router.patch("/{course_id}", response_model=CourseResponse)
async def update_course(
    course_id: CourseIdPath,
    payload: CourseUpdate,
    session: DbSession,
    service: CourseServiceDep,
) -> CourseResponse:
    """Update an active course and invalidate affected caches."""
    updates = payload.model_dump(exclude_unset=True)
    updated = await service.update_course(session, course_id, **updates)
    return CourseResponse.model_validate(updated)


@router.delete("/{course_id}", response_model=CourseResponse)
async def soft_delete_course(
    course_id: CourseIdPath,
    session: DbSession,
    service: CourseServiceDep,
) -> CourseResponse:
    """Soft-delete a course under the 7-year retention policy."""
    deleted = await service.soft_delete_course(session, course_id)
    return CourseResponse.model_validate(deleted)


@router.post("/{course_id}/restore", response_model=CourseResponse)
async def restore_course(
    course_id: CourseIdPath,
    session: DbSession,
    service: CourseServiceDep,
) -> CourseResponse:
    """Restore a soft-deleted course back to active state."""
    restored = await service.restore_course(session, course_id)
    return CourseResponse.model_validate(restored)
