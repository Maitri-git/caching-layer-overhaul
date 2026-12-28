# Cache Invalidation Strategy

This document details how Redis cache keys are structured, invalidated across related entities, protected against concurrent read/write race conditions, and handled during Redis failures.

---

## 1. Key Naming Schema (`CacheKeyBuilder`)

All keys are built centrally in [`app/services/cache_keys.py`](../app/services/cache_keys.py) under a configurable namespace prefix (`edtech` in production; isolated per-test UUID prefixes in Pytest). Routine invalidation **never** uses `KEYS` or `SCAN`.

### Single-Item & Detail Keys
| Purpose | Data Key | Guarding Version Key |
| :--- | :--- | :--- |
| Course summary | `edtech:course:{course_id}` | `edtech:course:{course_id}:ver` |
| Course + active materials (`?include_materials=true`) | `edtech:course:{course_id}:detail` | `edtech:course:{course_id}:materials:ver` |
| Study material | `edtech:material:{material_id}` | `edtech:material:{material_id}:ver` |

### Versioned List Namespaces
| Purpose | Version Key | Versioned Data Key Pattern |
| :--- | :--- | :--- |
| Active course lists | `edtech:courses:list:ver` | `edtech:courses:list:v{ver}:o={offset}:l={limit}:cat={cat}:pub={pub}` |
| Global active material lists | `edtech:materials:list:ver` | `edtech:materials:list:v{ver}:o={offset}:l={limit}:cid={cid}:sub={sub}:type={type}` |
| Course-specific active materials | `edtech:course:{course_id}:materials:ver` | `edtech:course:{course_id}:materials:v{ver}:o={offset}:l={limit}` |

Filter values in list keys are URL-encoded (`urllib.parse.quote`), with `None` represented as `*` and booleans as `1` / `0` to prevent key collisions or whitespace ambiguity.

### Why Versioned Namespaces Instead of Pattern Deletion?
Paginated and filtered list queries produce many key permutations (`offset`, `limit`, `exam_category`, `is_published`, `subject`, `material_type`). Instead of scanning Redis for matching keys on every write, writers atomically increment (`INCR`) the namespace version token in **O(1)**. Subsequent readers immediately compute keys under `v{n+1}`, while older `v{n}` keys become unreachable and expire naturally via their jittered `~300s` TTL (or `allkeys-lru` eviction).

---

## 2. Complete Invalidation Matrix

Every mutation commits to PostgreSQL **first**, then calls `CacheManager.delete_and_bump(...)` ([`app/services/cache_manager.py`](../app/services/cache_manager.py)), which executes `INVALIDATE_AND_BUMP_LUA` ([`app/core/redis.py`](../app/core/redis.py)) in a single atomic Redis round-trip.

| Entity & Operation | Data Keys Deleted (`DEL`) | Version Keys Bumped (`INCR` + `EXPIRE`) | Notes |
| :--- | :--- | :--- | :--- |
| **`Course` Create** (`POST /api/v1/courses`) | *(none)* | `courses:list:ver` | New course was not cached yet; list version bump exposes it immediately. |
| **`Course` Update** (`PATCH /api/v1/courses/{id}`) | `course:{id}`, `course:{id}:detail` | `course:{id}:ver`, `courses:list:ver`, `course:{id}:materials:ver` | Bumps `course:{id}:materials:ver` because `course:{id}:detail` embeds course fields alongside materials. |
| **`Course` Soft Delete** (`DELETE /api/v1/courses/{id}`) | `course:{id}`, `course:{id}:detail`, `material:{mid}` *(for each active child material)* | `course:{id}:ver`, `courses:list:ver`, `course:{id}:materials:ver`, `materials:list:ver`, `material:{mid}:ver` *(for each active child material)* | Active child material IDs are fetched via `CourseRepository.list_active_material_ids` so individually cached materials are also invalidated immediately. |
| **`Course` Restore** (`POST /api/v1/courses/{id}/restore`) | `course:{id}`, `course:{id}:detail`, `material:{mid}` *(for each active child material)* | `course:{id}:ver`, `courses:list:ver`, `course:{id}:materials:ver`, `materials:list:ver`, `material:{mid}:ver` *(for each active child material)* | Immediately exposes the restored course and its active materials across all endpoints. |
| **`StudyMaterial` Create** (`POST /api/v1/materials`) | `course:{course_id}:detail` | `materials:list:ver`, `course:{course_id}:materials:ver` | Updates parent course detail and course material lists. |
| **`StudyMaterial` Update** (`PATCH /api/v1/materials/{id}`) | `material:{id}`, `course:{cid}:detail` *(for `old_course_id` and `new_course_id`)* | `material:{id}:ver`, `materials:list:ver`, `course:{cid}:materials:ver` *(for both old and new `course_id` if reassigned)* | Captures `old_course_id` before update so moving a material invalidates both courses cleanly. |
| **`StudyMaterial` Soft Delete** (`DELETE /api/v1/materials/{id}`) | `material:{id}`, `course:{course_id}:detail` | `material:{id}:ver`, `materials:list:ver`, `course:{course_id}:materials:ver` | Subsequent reads on the deleted material return `404` and lists exclude it. |
| **`StudyMaterial` Restore** (`POST /api/v1/materials/{id}/restore`) | `material:{id}`, `course:{course_id}:detail` | `material:{id}:ver`, `materials:list:ver`, `course:{course_id}:materials:ver` | Rejected with `409 Conflict` if parent course is still soft-deleted. |
| **Archived Reads** (`GET .../archived`, `GET .../archived/{id}`) | *(none)* | *(none)* | Always bypasses Redis (`X-Cache: BYPASS`) and reads directly from PostgreSQL. |

---

## 3. Parent-Child / Cross-Entity Invalidation

`Course` and `StudyMaterial` share a 1-to-many relationship (`study_materials.course_id → courses.id`), creating two cross-entity caching dependencies:

1. **Material → Course:**
   - Endpoints `GET /api/v1/courses/{course_id}/materials` and `GET /api/v1/courses/{course_id}?include_materials=true` cache material data scoped to a parent course.
   - `StudyMaterialService` shares the `course:{course_id}:materials:ver` version token across both `course:{course_id}:detail` and `course:{course_id}:materials:v{ver}:...` lists. Any material create, update, soft delete, or restore deletes `course:{course_id}:detail` and bumps `course:{course_id}:materials:ver` (for both the previous and target course if `course_id` changes).
2. **Course → Materials:**
   - Active material repositories (`StudyMaterialRepository.get_by_id`, `list_active`, `list_by_course`) join `Course` and require `Course.is_deleted = false`.
   - Therefore, when a `Course` is soft-deleted or restored, `CourseService` collects active child material IDs via `CourseRepository.list_active_material_ids(session, course_id)` and invalidates `material:{mid}` + `material:{mid}:ver` alongside `materials:list:ver` in the same atomic Lua call—preventing cached child materials from being served after their parent course is archived.

---

## 4. Preventing Stale Cache Fills Under Concurrency

A classic cache-aside race condition occurs when a slow read overlaps with a concurrent write:

```mermaid
sequenceDiagram
    participant R as "Reader A (Slow)"
    participant Redis as "Redis (Lua Scripts)"
    participant DB as "PostgreSQL"
    participant W as "Writer B"

    R->>Redis: "GET course:42 -> nil (MISS)"
    R->>Redis: "ENSURE_AND_GET_VERSION_LUA(course:42:ver) -> ver=1"
    R->>DB: "SELECT course 42 -> V1"
    W->>DB: "UPDATE course 42 = V2 & COMMIT"
    W->>Redis: "INVALIDATE_AND_BUMP_LUA(DEL course:42, INCR course:42:ver -> 2)"
    R->>Redis: "SET_IF_VERSION_MATCHES_LUA(course:42, V1, expected=1)"
    Redis-->>R: "current_ver (2) != expected (1) -> ABORT (returns 0)"
    Note over Redis: "Redis stays clean; next reader misses, gets ver=2, loads V2"
```

### Key Safeguards
- **Version capture before DB read:** `CacheManager` always calls `ensure_and_get_version` **before** invoking the repository loader.
- **Atomic Compare-and-Set:** `SET_IF_VERSION_MATCHES_LUA` runs atomically on the Redis single-threaded event loop; there is no window between checking `current_v` and calling `SET`.
- **Version TTL outlives data TTL:** `CACHE_VERSION_TTL_SECONDS` (`86400s`) is strictly greater than `CACHE_DATA_TTL_SECONDS` (`300s`), ensuring an active version counter is not prematurely dropped while an in-flight DB read or cached item exists.

---

## 5. Behavior During Redis Failures & Disabled Mode

- **`CACHE_ENABLED=false`:** `CacheManager` short-circuits all `get_*`, `set_*`, and `delete_and_bump` calls without opening Redis requests, emitting `X-Cache: BYPASS`.
- **Redis unreachable / timeout (`0.5s` socket & connect timeout):**
  - `RedisClientManager` catches `(RedisError, OSError, TimeoutError)`, logs a warning, and returns `None` or `False`.
  - `CacheManager` treats `expected_version is None` as a fail-open bypass: it queries PostgreSQL directly and returns `X-Cache: BYPASS` without raising HTTP 500 errors.
  - **Operational note:** If Redis goes down *strictly during* the invalidation step after a PostgreSQL write commits (and recovers before the `~300s` data TTL expires), previously cached values could remain until TTL expiration. Flushing Redis (`FLUSHDB`) upon restoring a failed Redis node eliminates any transient staleness window.

---

## 6. Automated Verification

The invalidation and concurrency guarantees above are tested against live PostgreSQL 16 and Redis 7 instances in:
- [`tests/test_cache_consistency.py`](../tests/test_cache_consistency.py) — Cache miss/hit, `CACHE_ENABLED=false`, CRUD + soft-delete/restore invalidation, and parent-child cross-entity invalidation (including moving a material between courses).
- [`tests/test_cache_race_condition.py`](../tests/test_cache_race_condition.py) — Lua CAS stale-version rejection, deterministic slow-read vs. concurrent-write race simulation across separate DB sessions, `ver_ttl > data_ttl` verification, and concurrent `asyncio.gather` reader/writer convergence.
- [`tests/test_cache_resilience.py`](../tests/test_cache_resilience.py) — Unreachable Redis fallback (`127.0.0.1:6399`) verifying uninterrupted reads, updates, soft deletes, and restores.
- [`tests/test_api_endpoints.py`](../tests/test_api_endpoints.py) — End-to-end HTTP verification of `X-Cache: HIT | MISS | BYPASS` headers across `/api/v1/courses` and `/api/v1/materials`.
