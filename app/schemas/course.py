"""Pydantic request and response schemas for Course endpoints."""

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.material import StudyMaterialResponse


def _strip_non_blank(value: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError("Field cannot be empty or whitespace only.")
    return stripped


class CourseCreate(BaseModel):
    """Payload for creating a new Course."""

    code: str = Field(..., min_length=2, max_length=50)
    title: str = Field(..., min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    exam_category: str = Field(..., min_length=2, max_length=50)
    instructor_name: str = Field(..., min_length=2, max_length=120)
    fee_inr: Decimal = Field(..., gt=0, max_digits=10, decimal_places=2)
    is_published: bool = True

    @field_validator("code", "title", "exam_category", "instructor_name")
    @classmethod
    def validate_non_blank_strings(cls, value: str) -> str:
        """Trim surrounding whitespace and reject blank strings."""
        return _strip_non_blank(value)


class CourseUpdate(BaseModel):
    """Payload for partially updating an active Course."""

    code: str | None = Field(default=None, min_length=2, max_length=50)
    title: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    exam_category: str | None = Field(default=None, min_length=2, max_length=50)
    instructor_name: str | None = Field(default=None, min_length=2, max_length=120)
    fee_inr: Decimal | None = Field(default=None, gt=0, max_digits=10, decimal_places=2)
    is_published: bool | None = None

    @field_validator("code", "title", "exam_category", "instructor_name")
    @classmethod
    def validate_non_blank_optional_strings(cls, value: str | None) -> str | None:
        """Trim surrounding whitespace and reject blank strings when provided."""
        if value is None:
            return None
        return _strip_non_blank(value)

    @model_validator(mode="after")
    def validate_patch_payload(self) -> "CourseUpdate":
        """Require at least one field and prevent nulling non-nullable DB columns."""
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for update.")
        non_nullable = (
            "code",
            "title",
            "exam_category",
            "instructor_name",
            "fee_inr",
            "is_published",
        )
        for field_name in non_nullable:
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"Field '{field_name}' cannot be null.")
        return self


class CourseResponse(BaseModel):
    """Standard serialized Course response."""

    model_config = ConfigDict(from_attributes=True)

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


class CourseDetailResponse(CourseResponse):
    """Course response embedding its active StudyMaterials."""

    materials: list[StudyMaterialResponse] = []
