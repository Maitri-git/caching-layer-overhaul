"""Shared Pydantic response schemas."""

from pydantic import BaseModel


class PaginatedResponse[T](BaseModel):
    """Standard paginated response wrapper."""

    items: list[T]
    total: int
    offset: int
    limit: int
