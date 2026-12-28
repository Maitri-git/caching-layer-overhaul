"""StudyMaterial ORM model belonging to a Course."""

from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, Index, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, SoftDeleteRetentionMixin

if TYPE_CHECKING:
    from app.models.course import Course


class StudyMaterial(SoftDeleteRetentionMixin, Base):
    """Learning resource (PDF, notes, video, quiz) associated with a Course."""

    __tablename__ = "study_materials"

    course_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("courses.id", ondelete="RESTRICT"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    subject: Mapped[str] = mapped_column(String(100), nullable=False)
    topic: Mapped[str | None] = mapped_column(String(150), nullable=True)
    material_type: Mapped[str] = mapped_column(String(30), nullable=False)
    resource_url: Mapped[str] = mapped_column(String(500), nullable=False)
    order_index: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    duration_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)

    course: Mapped["Course"] = relationship(
        "Course",
        back_populates="materials",
    )

    __table_args__ = (
        Index(
            "ix_study_materials_active_course_order",
            "course_id",
            "order_index",
            postgresql_where=text("is_deleted = false"),
        ),
        Index(
            "ix_study_materials_active_subject_type",
            "subject",
            "material_type",
            postgresql_where=text("is_deleted = false"),
        ),
        Index("ix_study_materials_is_deleted", "is_deleted"),
        Index("ix_study_materials_retain_until", "retain_until"),
    )

    def __repr__(self) -> str:
        return (
            f"<StudyMaterial id={self.id} course_id={self.course_id} "
            f"title={self.title!r} is_deleted={self.is_deleted}>"
        )
