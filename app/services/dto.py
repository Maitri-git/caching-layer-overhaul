"""Typed service DTOs with lossless JSON serialization for Redis caching."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from app.models.course import Course
from app.models.material import StudyMaterial

CacheStatus = Literal["HIT", "MISS", "BYPASS"]


def _dt_to_iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _iso_to_dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value is not None else None


@dataclass(slots=True)
class StudyMaterialDTO:
    """Serializable representation of a StudyMaterial record."""

    id: int
    course_id: int
    title: str
    subject: str
    topic: str | None
    material_type: str
    resource_url: str
    order_index: int
    duration_minutes: int | None
    is_deleted: bool
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
    restored_at: datetime | None
    retain_until: datetime | None

    @classmethod
    def from_model(cls, model: StudyMaterial) -> "StudyMaterialDTO":
        """Build a DTO from an ORM StudyMaterial instance."""
        return cls(
            id=model.id,
            course_id=model.course_id,
            title=model.title,
            subject=model.subject,
            topic=model.topic,
            material_type=model.material_type,
            resource_url=model.resource_url,
            order_index=model.order_index,
            duration_minutes=model.duration_minutes,
            is_deleted=model.is_deleted,
            created_at=model.created_at,
            updated_at=model.updated_at,
            deleted_at=model.deleted_at,
            restored_at=model.restored_at,
            retain_until=model.retain_until,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize into a JSON-compatible dictionary."""
        return {
            "id": self.id,
            "course_id": self.course_id,
            "title": self.title,
            "subject": self.subject,
            "topic": self.topic,
            "material_type": self.material_type,
            "resource_url": self.resource_url,
            "order_index": self.order_index,
            "duration_minutes": self.duration_minutes,
            "is_deleted": self.is_deleted,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "deleted_at": _dt_to_iso(self.deleted_at),
            "restored_at": _dt_to_iso(self.restored_at),
            "retain_until": _dt_to_iso(self.retain_until),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "StudyMaterialDTO":
        """Reconstruct a DTO from a cached JSON dictionary."""
        return cls(
            id=int(payload["id"]),
            course_id=int(payload["course_id"]),
            title=str(payload["title"]),
            subject=str(payload["subject"]),
            topic=payload.get("topic"),
            material_type=str(payload["material_type"]),
            resource_url=str(payload["resource_url"]),
            order_index=int(payload["order_index"]),
            duration_minutes=payload.get("duration_minutes"),
            is_deleted=bool(payload["is_deleted"]),
            created_at=datetime.fromisoformat(payload["created_at"]),
            updated_at=datetime.fromisoformat(payload["updated_at"]),
            deleted_at=_iso_to_dt(payload.get("deleted_at")),
            restored_at=_iso_to_dt(payload.get("restored_at")),
            retain_until=_iso_to_dt(payload.get("retain_until")),
        )


@dataclass(slots=True)
class CourseDTO:
    """Serializable representation of a Course record."""

    id: int
    code: str
    title: str
    description: str | None
    exam_category: str
    instructor_name: str
    fee_inr: Decimal
    is_published: bool
    is_deleted: bool
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
    restored_at: datetime | None
    retain_until: datetime | None

    @classmethod
    def from_model(cls, model: Course) -> "CourseDTO":
        """Build a DTO from an ORM Course instance."""
        return cls(
            id=model.id,
            code=model.code,
            title=model.title,
            description=model.description,
            exam_category=model.exam_category,
            instructor_name=model.instructor_name,
            fee_inr=model.fee_inr,
            is_published=model.is_published,
            is_deleted=model.is_deleted,
            created_at=model.created_at,
            updated_at=model.updated_at,
            deleted_at=model.deleted_at,
            restored_at=model.restored_at,
            retain_until=model.retain_until,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize into a JSON-compatible dictionary."""
        return {
            "id": self.id,
            "code": self.code,
            "title": self.title,
            "description": self.description,
            "exam_category": self.exam_category,
            "instructor_name": self.instructor_name,
            "fee_inr": str(self.fee_inr),
            "is_published": self.is_published,
            "is_deleted": self.is_deleted,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "deleted_at": _dt_to_iso(self.deleted_at),
            "restored_at": _dt_to_iso(self.restored_at),
            "retain_until": _dt_to_iso(self.retain_until),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "CourseDTO":
        """Reconstruct a DTO from a cached JSON dictionary."""
        return cls(
            id=int(payload["id"]),
            code=str(payload["code"]),
            title=str(payload["title"]),
            description=payload.get("description"),
            exam_category=str(payload["exam_category"]),
            instructor_name=str(payload["instructor_name"]),
            fee_inr=Decimal(str(payload["fee_inr"])),
            is_published=bool(payload["is_published"]),
            is_deleted=bool(payload["is_deleted"]),
            created_at=datetime.fromisoformat(payload["created_at"]),
            updated_at=datetime.fromisoformat(payload["updated_at"]),
            deleted_at=_iso_to_dt(payload.get("deleted_at")),
            restored_at=_iso_to_dt(payload.get("restored_at")),
            retain_until=_iso_to_dt(payload.get("retain_until")),
        )


@dataclass(slots=True)
class CourseDetailDTO(CourseDTO):
    """Course representation embedding its active StudyMaterials."""

    materials: list[StudyMaterialDTO]

    @classmethod
    def from_model(cls, model: Course) -> "CourseDetailDTO":
        """Build a detailed Course DTO including loaded active materials."""
        return cls(
            id=model.id,
            code=model.code,
            title=model.title,
            description=model.description,
            exam_category=model.exam_category,
            instructor_name=model.instructor_name,
            fee_inr=model.fee_inr,
            is_published=model.is_published,
            is_deleted=model.is_deleted,
            created_at=model.created_at,
            updated_at=model.updated_at,
            deleted_at=model.deleted_at,
            restored_at=model.restored_at,
            retain_until=model.retain_until,
            materials=[StudyMaterialDTO.from_model(m) for m in model.materials],
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize course fields and embedded materials to a JSON dictionary."""
        data = CourseDTO.to_dict(self)
        data["materials"] = [m.to_dict() for m in self.materials]
        return data

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "CourseDetailDTO":
        """Reconstruct a detailed Course DTO from a cached JSON dictionary."""
        base = CourseDTO.from_dict(payload)
        materials = [StudyMaterialDTO.from_dict(item) for item in payload.get("materials", [])]
        return cls(
            id=base.id,
            code=base.code,
            title=base.title,
            description=base.description,
            exam_category=base.exam_category,
            instructor_name=base.instructor_name,
            fee_inr=base.fee_inr,
            is_published=base.is_published,
            is_deleted=base.is_deleted,
            created_at=base.created_at,
            updated_at=base.updated_at,
            deleted_at=base.deleted_at,
            restored_at=base.restored_at,
            retain_until=base.retain_until,
            materials=materials,
        )


@dataclass(slots=True)
class PaginatedDTO[T]:
    """Paginated list container."""

    items: list[T]
    total: int
    offset: int
    limit: int


@dataclass(slots=True)
class ServiceResponse[T]:
    """Service result paired with cache status (HIT, MISS, or BYPASS)."""

    data: T
    cache_status: CacheStatus
