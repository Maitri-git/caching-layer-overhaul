"""Integration tests for FastAPI v1 endpoints, validation, status codes, and X-Cache headers."""

from collections.abc import AsyncGenerator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import get_cache_manager
from app.core.database import get_db_session
from app.main import create_app
from app.services import CacheManager


@pytest.fixture
async def api_client(
    db_session: AsyncSession,
    cache_manager: CacheManager,
) -> AsyncGenerator[AsyncClient, None]:
    """Async HTTP test client wired to isolated PostgreSQL session and enabled Redis cache."""
    test_app = create_app()
    test_app.dependency_overrides[get_db_session] = lambda: db_session
    test_app.dependency_overrides[get_cache_manager] = lambda: cache_manager

    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://testserver",
    ) as client:
        yield client

    test_app.dependency_overrides.clear()


@pytest.fixture
async def uncached_api_client(
    db_session: AsyncSession,
    disabled_cache_manager: CacheManager,
) -> AsyncGenerator[AsyncClient, None]:
    """Async HTTP test client with CACHE_ENABLED=false."""
    test_app = create_app()
    test_app.dependency_overrides[get_db_session] = lambda: db_session
    test_app.dependency_overrides[get_cache_manager] = lambda: disabled_cache_manager

    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://testserver",
    ) as client:
        yield client

    test_app.dependency_overrides.clear()


async def test_app_lifespan_health_and_swagger_docs() -> None:
    """FastAPI starts cleanly, /health reports PostgreSQL & Redis up, and /docs loads."""
    live_app = create_app()
    async with live_app.router.lifespan_context(live_app):
        async with AsyncClient(
            transport=ASGITransport(app=live_app),
            base_url="http://testserver",
        ) as client:
            health_res = await client.get("/health")
            assert health_res.status_code == 200
            health_body = health_res.json()
            assert health_body["status"] == "ok"
            assert health_body["services"]["postgres"] == "up"
            assert health_body["services"]["redis"] == "up"

            docs_res = await client.get("/docs")
            assert docs_res.status_code == 200
            assert "SwaggerUIBundle" in docs_res.text

            openapi_res = await client.get("/openapi.json")
            assert openapi_res.status_code == 200
            paths = openapi_res.json()["paths"]
            assert "/api/v1/courses" in paths
            assert "/api/v1/materials" in paths
            assert "/api/v1/courses/{course_id}/materials" in paths


async def test_course_crud_cache_headers_and_soft_delete_restore(
    api_client: AsyncClient,
) -> None:
    """Verify course creation, MISS->HIT caching, update invalidation, archive, and restore."""
    create_res = await api_client.post(
        "/api/v1/courses",
        json={
            "code": "API-JEE-01",
            "title": "JEE Physics Target 2027",
            "description": "Complete mechanics and electrodynamics.",
            "exam_category": "JEE-API",
            "instructor_name": "Prof. H. Verma",
            "fee_inr": "12500.00",
            "is_published": True,
        },
    )
    assert create_res.status_code == 201
    course = create_res.json()
    course_id = course["id"]
    assert course["code"] == "API-JEE-01"
    assert course["is_deleted"] is False

    # First GET -> MISS, second GET -> HIT
    get1 = await api_client.get(f"/api/v1/courses/{course_id}")
    assert get1.status_code == 200
    assert get1.headers["X-Cache"] == "MISS"
    assert get1.json()["title"] == "JEE Physics Target 2027"

    get2 = await api_client.get(f"/api/v1/courses/{course_id}")
    assert get2.status_code == 200
    assert get2.headers["X-Cache"] == "HIT"
    assert get2.json()["title"] == "JEE Physics Target 2027"

    # PATCH updates record and invalidates item cache -> next GET is MISS with new title
    patch_res = await api_client.patch(
        f"/api/v1/courses/{course_id}",
        json={"title": "JEE Physics Advanced 2027", "fee_inr": "13999.00"},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["title"] == "JEE Physics Advanced 2027"

    get_after_patch = await api_client.get(f"/api/v1/courses/{course_id}")
    assert get_after_patch.status_code == 200
    assert get_after_patch.headers["X-Cache"] == "MISS"
    assert get_after_patch.json()["title"] == "JEE Physics Advanced 2027"
    assert get_after_patch.json()["fee_inr"] == "13999.00"

    # DELETE soft-deletes and sets 7-year retention; active GET returns 404
    del_res = await api_client.delete(f"/api/v1/courses/{course_id}")
    assert del_res.status_code == 200
    del_body = del_res.json()
    assert del_body["is_deleted"] is True
    assert del_body["deleted_at"] is not None
    assert del_body["retain_until"] is not None

    get_deleted = await api_client.get(f"/api/v1/courses/{course_id}")
    assert get_deleted.status_code == 404

    # Archived endpoints return soft-deleted record with X-Cache: BYPASS
    archived_list = await api_client.get("/api/v1/courses/archived")
    assert archived_list.status_code == 200
    assert archived_list.headers["X-Cache"] == "BYPASS"
    assert any(item["id"] == course_id for item in archived_list.json()["items"])

    archived_one = await api_client.get(f"/api/v1/courses/archived/{course_id}")
    assert archived_one.status_code == 200
    assert archived_one.headers["X-Cache"] == "BYPASS"
    assert archived_one.json()["id"] == course_id

    # Restore makes the course active again
    restore_res = await api_client.post(f"/api/v1/courses/{course_id}/restore")
    assert restore_res.status_code == 200
    assert restore_res.json()["is_deleted"] is False
    assert restore_res.json()["retain_until"] is None

    get_restored = await api_client.get(f"/api/v1/courses/{course_id}")
    assert get_restored.status_code == 200
    assert get_restored.headers["X-Cache"] == "MISS"


async def test_material_crud_parent_relationship_and_cross_invalidation(
    api_client: AsyncClient,
) -> None:
    """Verify materials CRUD, course->materials listing, and cross-entity cache invalidation."""
    course_res = await api_client.post(
        "/api/v1/courses",
        json={
            "code": "API-NEET-01",
            "title": "NEET Biology Complete",
            "exam_category": "NEET-API",
            "instructor_name": "Dr. M. Nair",
            "fee_inr": "9999.00",
        },
    )
    assert course_res.status_code == 201
    course_id = course_res.json()["id"]

    # Create two materials
    m1_res = await api_client.post(
        "/api/v1/materials",
        json={
            "course_id": course_id,
            "title": "Genetics Lecture Video",
            "subject": "Biology",
            "topic": "Genetics",
            "material_type": "video",
            "resource_url": "https://cdn.example.edu/neet/genetics.mp4",
            "order_index": 2,
            "duration_minutes": 45,
        },
    )
    assert m1_res.status_code == 201
    m1_id = m1_res.json()["id"]

    m2_res = await api_client.post(
        "/api/v1/materials",
        json={
            "course_id": course_id,
            "title": "Cell Structure Notes",
            "subject": "Biology",
            "material_type": "pdf",
            "resource_url": "https://cdn.example.edu/neet/cell.pdf",
            "order_index": 1,
        },
    )
    assert m2_res.status_code == 201
    m2_id = m2_res.json()["id"]

    # Warm course materials endpoint and course detail (?include_materials=true)
    cm1 = await api_client.get(f"/api/v1/courses/{course_id}/materials")
    assert cm1.status_code == 200
    assert cm1.headers["X-Cache"] == "MISS"
    assert [m["id"] for m in cm1.json()["items"]] == [m2_id, m1_id]

    cm2 = await api_client.get(f"/api/v1/courses/{course_id}/materials")
    assert cm2.headers["X-Cache"] == "HIT"

    detail1 = await api_client.get(f"/api/v1/courses/{course_id}?include_materials=true")
    assert detail1.status_code == 200
    assert detail1.headers["X-Cache"] == "MISS"
    assert len(detail1.json()["materials"]) == 2

    # Warm individual material endpoint
    mat_get1 = await api_client.get(f"/api/v1/materials/{m1_id}")
    assert mat_get1.headers["X-Cache"] == "MISS"
    mat_get2 = await api_client.get(f"/api/v1/materials/{m1_id}")
    assert mat_get2.headers["X-Cache"] == "HIT"

    # Update material -> invalidates both material cache AND course material-list / detail caches
    mat_patch = await api_client.patch(
        f"/api/v1/materials/{m1_id}",
        json={"title": "Genetics Lecture HD", "duration_minutes": 50},
    )
    assert mat_patch.status_code == 200
    assert mat_patch.json()["title"] == "Genetics Lecture HD"

    assert (await api_client.get(f"/api/v1/materials/{m1_id}")).headers["X-Cache"] == "MISS"
    cm_after_patch = await api_client.get(f"/api/v1/courses/{course_id}/materials")
    assert cm_after_patch.headers["X-Cache"] == "MISS"
    assert cm_after_patch.json()["items"][1]["title"] == "Genetics Lecture HD"

    detail_after_patch = await api_client.get(f"/api/v1/courses/{course_id}?include_materials=true")
    assert detail_after_patch.headers["X-Cache"] == "MISS"
    assert detail_after_patch.json()["materials"][1]["title"] == "Genetics Lecture HD"

    # Soft delete material -> hidden from active endpoints, visible in archived, restorable
    del_mat = await api_client.delete(f"/api/v1/materials/{m1_id}")
    assert del_mat.status_code == 200
    assert del_mat.json()["is_deleted"] is True

    assert (await api_client.get(f"/api/v1/materials/{m1_id}")).status_code == 404
    cm_after_del = await api_client.get(f"/api/v1/courses/{course_id}/materials")
    assert cm_after_del.headers["X-Cache"] == "MISS"
    assert [m["id"] for m in cm_after_del.json()["items"]] == [m2_id]

    mat_archived = await api_client.get("/api/v1/materials/archived")
    assert mat_archived.status_code == 200
    assert mat_archived.headers["X-Cache"] == "BYPASS"
    assert any(m["id"] == m1_id for m in mat_archived.json()["items"])

    mat_archived_one = await api_client.get(f"/api/v1/materials/archived/{m1_id}")
    assert mat_archived_one.status_code == 200
    assert mat_archived_one.headers["X-Cache"] == "BYPASS"

    restore_mat = await api_client.post(f"/api/v1/materials/{m1_id}/restore")
    assert restore_mat.status_code == 200
    assert restore_mat.json()["is_deleted"] is False
    assert (await api_client.get(f"/api/v1/materials/{m1_id}")).status_code == 200


async def test_pagination_and_filtering_on_courses_and_materials(
    api_client: AsyncClient,
) -> None:
    """Verify pagination (offset/limit) and filtering query parameters."""
    c1 = (
        await api_client.post(
            "/api/v1/courses",
            json={
                "code": "PAG-UPSC-1",
                "title": "UPSC Polity",
                "exam_category": "PAG-UPSC",
                "instructor_name": "Prof. A",
                "fee_inr": "5000.00",
                "is_published": True,
            },
        )
    ).json()
    c2 = (
        await api_client.post(
            "/api/v1/courses",
            json={
                "code": "PAG-UPSC-2",
                "title": "UPSC Economy",
                "exam_category": "PAG-UPSC",
                "instructor_name": "Prof. B",
                "fee_inr": "6000.00",
                "is_published": False,
            },
        )
    ).json()
    await api_client.post(
        "/api/v1/courses",
        json={
            "code": "PAG-GATE-1",
            "title": "GATE Algorithms",
            "exam_category": "PAG-GATE",
            "instructor_name": "Prof. C",
            "fee_inr": "7000.00",
            "is_published": True,
        },
    )

    page1 = await api_client.get("/api/v1/courses?exam_category=PAG-UPSC&offset=0&limit=1")
    assert page1.status_code == 200
    assert page1.headers["X-Cache"] == "MISS"
    assert page1.json()["total"] == 2
    assert len(page1.json()["items"]) == 1

    published_only = await api_client.get(
        "/api/v1/courses?exam_category=PAG-UPSC&is_published=true"
    )
    assert published_only.status_code == 200
    assert [c["id"] for c in published_only.json()["items"]] == [c1["id"]]

    # Material filtering by subject and material_type
    await api_client.post(
        "/api/v1/materials",
        json={
            "course_id": c1["id"],
            "title": "Constitution PDF",
            "subject": "Polity-Filter",
            "material_type": "pdf",
            "resource_url": "https://cdn.example.edu/upsc/const.pdf",
        },
    )
    await api_client.post(
        "/api/v1/materials",
        json={
            "course_id": c2["id"],
            "title": "Budget Quiz",
            "subject": "Economy-Filter",
            "material_type": "quiz",
            "resource_url": "https://cdn.example.edu/upsc/budget-quiz",
        },
    )

    mat_filtered = await api_client.get("/api/v1/materials?subject=Polity-Filter&material_type=pdf")
    assert mat_filtered.status_code == 200
    assert mat_filtered.headers["X-Cache"] == "MISS"
    assert mat_filtered.json()["total"] == 1
    assert mat_filtered.json()["items"][0]["title"] == "Constitution PDF"


async def test_validation_not_found_and_conflict_responses(
    api_client: AsyncClient,
) -> None:
    """Verify 422 validation errors, 404 not found, and 409 conflict status codes."""
    # 422: negative/zero fee, blank title, invalid pagination
    bad_course = await api_client.post(
        "/api/v1/courses",
        json={
            "code": "BAD-01",
            "title": "   ",
            "exam_category": "JEE",
            "instructor_name": "Prof. X",
            "fee_inr": "0.00",
        },
    )
    assert bad_course.status_code == 422

    bad_pagination = await api_client.get("/api/v1/courses?offset=-1&limit=500")
    assert bad_pagination.status_code == 422

    # Create valid course for conflict & material tests
    created = (
        await api_client.post(
            "/api/v1/courses",
            json={
                "code": "ERR-COURSE-1",
                "title": "Error Handling Course",
                "exam_category": "JEE",
                "instructor_name": "Prof. Y",
                "fee_inr": "1000.00",
            },
        )
    ).json()

    # 409: duplicate active course code
    dup_course = await api_client.post(
        "/api/v1/courses",
        json={
            "code": "ERR-COURSE-1",
            "title": "Duplicate Code",
            "exam_category": "JEE",
            "instructor_name": "Prof. Y",
            "fee_inr": "1000.00",
        },
    )
    assert dup_course.status_code == 409

    # 422: invalid material duration, URL, type, empty PATCH, nulling required field
    bad_mat = await api_client.post(
        "/api/v1/materials",
        json={
            "course_id": created["id"],
            "title": "Bad Material",
            "subject": "Physics",
            "material_type": "invalid_type",
            "resource_url": "not-a-url",
            "duration_minutes": 0,
        },
    )
    assert bad_mat.status_code == 422

    empty_patch = await api_client.patch(f"/api/v1/courses/{created['id']}", json={})
    assert empty_patch.status_code == 422

    null_patch = await api_client.patch(
        f"/api/v1/courses/{created['id']}",
        json={"title": None},
    )
    assert null_patch.status_code == 422

    # 404: missing resources
    assert (await api_client.get("/api/v1/courses/9999999")).status_code == 404
    assert (await api_client.get("/api/v1/materials/9999999")).status_code == 404
    assert (await api_client.get("/api/v1/courses/9999999/materials")).status_code == 404

    # 409: restoring an active (non-deleted) course or double soft-deleting
    assert (await api_client.post(f"/api/v1/courses/{created['id']}/restore")).status_code == 409
    assert (await api_client.delete(f"/api/v1/courses/{created['id']}")).status_code == 200
    assert (await api_client.delete(f"/api/v1/courses/{created['id']}")).status_code == 409


async def test_x_cache_bypass_header_when_cache_disabled(
    uncached_api_client: AsyncClient,
) -> None:
    """Verify endpoints emit X-Cache: BYPASS when CACHE_ENABLED=false."""
    created = (
        await uncached_api_client.post(
            "/api/v1/courses",
            json={
                "code": "BYPASS-API-1",
                "title": "Uncached Course",
                "exam_category": "BYPASS-API",
                "instructor_name": "Prof. Z",
                "fee_inr": "2500.00",
            },
        )
    ).json()

    r1 = await uncached_api_client.get(f"/api/v1/courses/{created['id']}")
    r2 = await uncached_api_client.get(f"/api/v1/courses/{created['id']}")
    r_list = await uncached_api_client.get("/api/v1/courses?exam_category=BYPASS-API")

    assert r1.status_code == 200
    assert r1.headers["X-Cache"] == "BYPASS"
    assert r2.headers["X-Cache"] == "BYPASS"
    assert r_list.headers["X-Cache"] == "BYPASS"
