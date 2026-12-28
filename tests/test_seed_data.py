"""Tests for the idempotent EdTech database seeder."""

import pytest

from scripts.seed_data import seed_database


async def test_seed_database_validation_errors() -> None:
    """Seed helper rejects invalid course or material counts."""
    with pytest.raises(ValueError, match="num_courses"):
        await seed_database(num_courses=0)
    with pytest.raises(ValueError, match="materials_per_course"):
        await seed_database(num_courses=1, materials_per_course=-1)
    with pytest.raises(ValueError, match="batch_size"):
        await seed_database(num_courses=1, batch_size=0)


async def test_seed_database_is_idempotent_for_existing_seeded_prefix() -> None:
    """Re-running seed_database for already-seeded codes skips duplicates cleanly."""
    await seed_database(num_courses=10, materials_per_course=10, batch_size=10)
    summary = await seed_database(num_courses=10, materials_per_course=10, batch_size=10)
    assert summary["courses_created"] == 0
    assert summary["courses_skipped"] == 10
    assert summary["materials_created"] == 0
    assert summary["materials_skipped"] == 100
    assert summary["total_active_courses"] >= 10
    assert summary["total_active_materials"] >= 100
