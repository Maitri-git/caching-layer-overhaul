"""Pydantic request and response schemas for StudyMaterial endpoints."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

MaterialType = Literal["pdf", "video", "notes", "quiz"]


def _strip_non_blank(value: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError("Field cannot be empty or whitespace only.")
    return stripped


class StudyMaterialCreate(BaseModel):
    """Payload for creating a new StudyMaterial under an active Course."""

    course_id: int = Field(..., gt=0)
    title: str = Field(..., min_length=2, max_length=200)
    subject: str = Field(..., min_length=2, max_length=100)
    topic: str | None = Field(default=None, max_length=150)
    material_type: MaterialType
    resource_url: HttpUrl
    order_index: int = Field(default=0, ge=0)
    duration_minutes: int | None = Field(default=None, gt=0, le=1440)

    @field_validator("title", "subject")
    @classmethod
    def validate_non_blank_strings(cls, value: str) -> str:
        """Trim surrounding whitespace and reject blank strings."""
        return _strip_non_blank(value)


class StudyMaterialUpdate(BaseModel):
    """Payload for partially updating an active StudyMaterial."""

    course_id: int | None = Field(default=None, gt=0)
    title: str | None = Field(default=None, min_length=2, max_length=200)
    subject: str | None = Field(default=None, min_length=2, max_length=100)
    topic: str | None = Field(default=None, max_length=150)
    material_type: MaterialType | None = None
    resource_url: HttpUrl | None = None
    order_index: int | None = Field(default=None, ge=0)
    duration_minutes: int | None = Field(default=None, gt=0, le=1440)

    @field_validator("title", "subject")
    @classmethod
    def validate_non_blank_optional_strings(cls, value: str | None) -> str | None:
        """Trim surrounding whitespace and reject blank strings when provided."""
        if value is None:
            return None
        return _strip_non_blank(value)

    @model_validator(mode="after")
    def validate_patch_payload(self) -> "StudyMaterialUpdate":
        """Require at least one field and prevent nulling non-nullable DB columns."""
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for update.")
        non_nullable = (
            "course_id",
            "title",
            "subject",
            "material_type",
            "resource_url",
            "order_index",
        )
        for field_name in non_nullable:
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"Field '{field_name}' cannot be null.")
        return self


class StudyMaterialResponse(BaseModel):
    """Standard serialized StudyMaterial response."""

    model_config = ConfigDict(from_attributes=True)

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
