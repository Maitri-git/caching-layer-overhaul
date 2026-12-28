"""Idempotent async database seeder for EdTech Courses and StudyMaterials."""

import argparse
import asyncio
from decimal import Decimal

from sqlalchemy import func, select

from app.core.database import dispose_database, get_session_factory
from app.models import Course, StudyMaterial

# Exam categories intentionally use realistic competitive-exam codes that do not
# collide with isolated test categories (e.g., "NEET", "JEE", "UPSC", "GATE").
EXAM_CATEGORIES = (
    "JEE-MAIN",
    "JEE-ADV",
    "NEET-UG",
    "UPSC-CSE",
    "GATE-CS",
    "CAT-MBA",
)

INSTRUCTORS = (
    "Prof. A. Verma",
    "Dr. S. Nair",
    "Prof. R. Iyer",
    "Dr. M. Kapoor",
    "Prof. K. Rao",
    "Dr. N. Kulkarni",
    "Prof. P. Sen",
    "Dr. V. Joshi",
)

CATEGORY_SUBJECTS: dict[str, tuple[tuple[str, str], ...]] = {
    "JEE-MAIN": (
        ("Physics", "Kinematics & Laws of Motion"),
        ("Physics", "Electrostatics & Capacitance"),
        ("Chemistry", "Chemical Bonding & Thermodynamics"),
        ("Mathematics", "Differential Calculus & Limits"),
        ("Mathematics", "Vectors & 3D Geometry"),
    ),
    "JEE-ADV": (
        ("Physics", "Rotational Dynamics"),
        ("Physics", "Electromagnetic Induction"),
        ("Chemistry", "Organic Reaction Mechanisms"),
        ("Mathematics", "Complex Numbers & Matrices"),
        ("Mathematics", "Definite Integration"),
    ),
    "NEET-UG": (
        ("Biology", "Cell Biology & Biomolecules"),
        ("Biology", "Genetics & Molecular Inheritance"),
        ("Biology", "Human Physiology"),
        ("Chemistry", "Coordination Compounds"),
        ("Physics", "Ray & Wave Optics"),
    ),
    "UPSC-CSE": (
        ("Polity", "Constitutional Framework"),
        ("Economy", "Monetary Policy & Banking"),
        ("History", "Modern Indian National Movement"),
        ("Geography", "Indian Monsoon & Climatology"),
        ("Environment", "Biodiversity & Conservation"),
    ),
    "GATE-CS": (
        ("Algorithms", "Dynamic Programming & Graphs"),
        ("Operating Systems", "Concurrency & Virtual Memory"),
        ("Databases", "Indexing & Transaction Isolation"),
        ("Computer Networks", "TCP/IP & Congestion Control"),
        ("Theory of Computation", "Automata & Decidability"),
    ),
    "CAT-MBA": (
        ("Quantitative Aptitude", "Arithmetic & Number Systems"),
        ("Quantitative Aptitude", "Algebra & Geometry"),
        ("DILR", "Logical Puzzles & Caselets"),
        ("VARC", "Reading Comprehension Strategies"),
        ("VARC", "Para Jumbles & Critical Reasoning"),
    ),
}

MATERIAL_TYPES = ("pdf", "video", "notes", "quiz")


async def seed_database(
    *,
    num_courses: int = 1000,
    materials_per_course: int = 10,
    batch_size: int = 100,
) -> dict[str, int]:
    """Populate realistic Courses and StudyMaterials idempotently without hard deletes."""
    if num_courses < 1:
        raise ValueError("num_courses must be at least 1.")
    if materials_per_course < 0:
        raise ValueError("materials_per_course cannot be negative.")
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1.")

    session_factory = get_session_factory()
    courses_created = 0
    courses_skipped = 0
    materials_created = 0
    materials_skipped = 0

    try:
        async with session_factory() as session:
            existing_codes_result = await session.execute(
                select(Course.code).where(Course.code.like("SEED-%"))
            )
            existing_codes = set(existing_codes_result.scalars().all())

        for batch_start in range(1, num_courses + 1, batch_size):
            batch_end = min(batch_start + batch_size - 1, num_courses)
            async with session_factory() as session:
                new_courses: list[Course] = []
                for idx in range(batch_start, batch_end + 1):
                    category = EXAM_CATEGORIES[(idx - 1) % len(EXAM_CATEGORIES)]
                    code = f"SEED-{category}-{idx:05d}"
                    if code in existing_codes:
                        courses_skipped += 1
                        materials_skipped += materials_per_course
                        continue

                    instructor = INSTRUCTORS[(idx - 1) % len(INSTRUCTORS)]
                    fee = Decimal(str(4999 + ((idx * 350) % 20000))) + Decimal("0.00")
                    course = Course(
                        code=code,
                        title=f"{category} Comprehensive Batch #{idx}",
                        description=(
                            f"Structured competitive exam preparation module #{idx} "
                            f"covering core concepts, practice sheets, and revision notes."
                        ),
                        exam_category=category,
                        instructor_name=instructor,
                        fee_inr=fee,
                        is_published=(idx % 10 != 0),
                    )
                    new_courses.append(course)
                    existing_codes.add(code)

                if new_courses:
                    session.add_all(new_courses)
                    await session.flush()
                    courses_created += len(new_courses)

                    new_materials: list[StudyMaterial] = []
                    for course in new_courses:
                        subjects = CATEGORY_SUBJECTS[course.exam_category]
                        for m_idx in range(1, materials_per_course + 1):
                            subject, topic = subjects[(m_idx - 1) % len(subjects)]
                            mat_type = MATERIAL_TYPES[(m_idx - 1) % len(MATERIAL_TYPES)]
                            duration = (
                                30 + ((m_idx * 15) % 90) if mat_type in ("video", "quiz") else None
                            )
                            new_materials.append(
                                StudyMaterial(
                                    course_id=course.id,
                                    title=f"{topic} — Part {m_idx} ({mat_type.upper()})",
                                    subject=subject,
                                    topic=topic,
                                    material_type=mat_type,
                                    resource_url=(
                                        f"https://cdn.example.edu/{course.exam_category.lower()}/"
                                        f"{course.code.lower()}/unit-{m_idx}.{mat_type}"
                                    ),
                                    order_index=m_idx,
                                    duration_minutes=duration,
                                )
                            )
                    if new_materials:
                        session.add_all(new_materials)
                        materials_created += len(new_materials)

                await session.commit()

        async with session_factory() as session:
            total_active_courses = int(
                (
                    await session.execute(
                        select(func.count(Course.id)).where(Course.is_deleted.is_(False))
                    )
                ).scalar_one()
            )
            total_active_materials = int(
                (
                    await session.execute(
                        select(func.count(StudyMaterial.id)).where(
                            StudyMaterial.is_deleted.is_(False)
                        )
                    )
                ).scalar_one()
            )
    finally:
        await dispose_database()

    return {
        "courses_created": courses_created,
        "courses_skipped": courses_skipped,
        "materials_created": materials_created,
        "materials_skipped": materials_skipped,
        "total_active_courses": total_active_courses,
        "total_active_materials": total_active_materials,
    }


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments for configurable dataset sizing."""
    parser = argparse.ArgumentParser(
        description="Seed realistic EdTech Courses and StudyMaterials idempotently."
    )
    parser.add_argument(
        "--courses",
        type=int,
        default=1000,
        help="Target number of seeded courses (default: 1000).",
    )
    parser.add_argument(
        "--materials-per-course",
        type=int,
        default=10,
        help="Study materials to create per newly seeded course (default: 10).",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=100,
        help="Number of courses committed per batch (default: 100).",
    )
    return parser.parse_args()


def main() -> None:
    """CLI entrypoint."""
    args = parse_args()
    summary = asyncio.run(
        seed_database(
            num_courses=args.courses,
            materials_per_course=args.materials_per_course,
            batch_size=args.batch_size,
        )
    )
    print("Seed completed:")
    print(f"  Courses created:        {summary['courses_created']}")
    print(f"  Courses skipped:        {summary['courses_skipped']}")
    print(f"  Materials created:      {summary['materials_created']}")
    print(f"  Materials skipped:      {summary['materials_skipped']}")
    print(f"  Total active courses:   {summary['total_active_courses']}")
    print(f"  Total active materials: {summary['total_active_materials']}")


if __name__ == "__main__":
    main()
