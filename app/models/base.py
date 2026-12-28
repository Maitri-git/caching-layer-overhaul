"""SQLAlchemy declarative base and 7-year soft-delete retention mixin."""

from datetime import UTC, datetime

from dateutil.relativedelta import relativedelta
from sqlalchemy import Boolean, DateTime, Integer, func, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

RETENTION_YEARS = 7


def utc_now() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def calculate_retain_until(deleted_at: datetime) -> datetime:
    """Return the exact timestamp seven calendar years after deletion."""
    return deleted_at + relativedelta(years=RETENTION_YEARS)


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy ORM models."""


class SoftDeleteRetentionMixin:
    """Common columns and helpers for soft deletion and 7-year retention.

    Models inheriting this mixin are protected from physical deletion both by the
    application-level SQLAlchemy `before_flush` listener and by PostgreSQL
    `BEFORE DELETE` triggers.
    """

    __protect_physical_delete__: bool = True

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
        onupdate=utc_now,
    )
    is_deleted: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )
    restored_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )
    retain_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )

    def soft_delete(self, *, at: datetime | None = None) -> None:
        """Mark the record as soft-deleted and lock retention for 7 calendar years."""
        timestamp = at or utc_now()
        self.is_deleted = True
        self.deleted_at = timestamp
        self.retain_until = calculate_retain_until(timestamp)
        self.updated_at = timestamp

    def restore(self, *, at: datetime | None = None) -> None:
        """Restore a soft-deleted record back to active state."""
        timestamp = at or utc_now()
        self.is_deleted = False
        self.deleted_at = None
        self.retain_until = None
        self.restored_at = timestamp
        self.updated_at = timestamp
