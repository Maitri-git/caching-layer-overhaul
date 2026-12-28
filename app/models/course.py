"""Course ORM model representing an EdTech competitive exam batch/course."""

from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, Index, Numeric, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, SoftDeleteRetentionMixin

if TYPE_CHECKING:
    from app.models.material import StudyMaterial


class Course(SoftDeleteRetentionMixin, Base):
    """Coaching institute course (e.g., JEE Advanced, NEET UG, UPSC Prelims)."""

    __tablename__ = "courses"

    code: Mapped[str] = mapped_column(String(50), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    exam_category: Mapped[str] = mapped_column(String(50), nullable=False)
    instructor_name: Mapped[str] = mapped_column(String(120), nullable=False)
    fee_inr: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )
    is_published: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )

    # Never use delete-orphan cascade; physical deletion is prohibited.
    materials: Mapped[list["StudyMaterial"]] = relationship(
        "StudyMaterial",
        back_populates="course",
        cascade="save-update, merge",
        passive_deletes=True,
        order_by="StudyMaterial.order_index, StudyMaterial.id",
    )

    __table_args__ = (
        # Unique code applies only to active records so soft-deleted codes can be reused.
        Index(
            "uq_courses_active_code",
            "code",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
        Index(
            "ix_courses_active_exam_category",
            "exam_category",
            postgresql_where=text("is_deleted = false"),
        ),
        Index(
            "ix_courses_active_created_at",
            "created_at",
            postgresql_where=text("is_deleted = false"),
        ),
        Index("ix_courses_is_deleted", "is_deleted"),
        Index("ix_courses_retain_until", "retain_until"),
    )

    def __repr__(self) -> str:
        return f"<Course id={self.id} code={self.code!r} is_deleted={self.is_deleted}>"
