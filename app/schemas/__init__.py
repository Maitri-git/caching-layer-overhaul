"""Pydantic schemas package."""

from app.schemas.common import PaginatedResponse
from app.schemas.course import (
    CourseCreate,
    CourseDetailResponse,
    CourseResponse,
    CourseUpdate,
)
from app.schemas.material import (
    MaterialType,
    StudyMaterialCreate,
    StudyMaterialResponse,
    StudyMaterialUpdate,
)

__all__ = [
    "CourseCreate",
    "CourseDetailResponse",
    "CourseResponse",
    "CourseUpdate",
    "MaterialType",
    "PaginatedResponse",
    "StudyMaterialCreate",
    "StudyMaterialResponse",
    "StudyMaterialUpdate",
]
