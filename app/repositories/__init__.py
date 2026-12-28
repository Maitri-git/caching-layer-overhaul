"""Database repositories package."""

from app.repositories.course_repo import CourseRepository
from app.repositories.material_repo import StudyMaterialRepository

__all__ = ["CourseRepository", "StudyMaterialRepository"]
