# System Design Document — Caching Layer Overhaul (EdTech)

## 1. System Overview

This backend service powers the course catalog and study-material delivery layer for an online coaching institute serving competitive exam students (`JEE`, `NEET`, `UPSC`, `GATE`, `CAT`). Student traffic is heavily read-skewed—learners repeatedly browse published courses, filtered catalogs, and unit-level study materials—while instructors and administrators periodically create, update, archive (soft-delete), and restore records.

The system introduces a **Redis 7 cache-aside layer** in front of **PostgreSQL 16** with three primary engineering guarantees:
1. **PostgreSQL remains the single source of truth** at all times.
2. **Zero stale reads after mutations or under concurrent read/write races**, enforced via atomic Redis Lua scripts and versioned namespaces.
3. **Seven-year soft-delete retention**, enforced at both the ORM (`before_flush`) and PostgreSQL (`BEFORE DELETE` trigger + `ON DELETE RESTRICT` foreign keys) layers, with explicit restoration.

---

## 2. System Architecture

```mermaid
flowchart TD
    Client["Clients / Swagger UI / k6 Load Tests"] -->|HTTP/JSON| API["FastAPI API Layer (app/api/v1)"]
    API --> Deps["Dependency Wiring (app/api/v1/deps.py)"]
    Deps --> Services["Service Layer: CourseService & StudyMaterialService"]
    Services --> CacheMgr["CacheManager (app/services/cache_manager.py)"]
    Services --> Repos["Repositories: CourseRepository & StudyMaterialRepository"]
    CacheMgr --> RedisMgr["RedisClientManager + Lua Scripts (app/core/redis.py)"]
    RedisMgr -->|Read / CAS Write / Invalidate| Redis[("Redis 7")]
    Repos -->|Async SQLAlchemy 2.0| PG[("PostgreSQL 16 + Retention Triggers")]
```

### Component Responsibilities

| Layer | Modules | Responsibilities |
| :--- | :--- | :--- |
| **App Lifecycle & Health** | [`app/main.py`](../app/main.py) | Initializes PostgreSQL and Redis pools in `lifespan`, registers exception handlers, mounts `/api/v1`, and exposes `GET /health` (`ok`, `degraded`, or `unhealthy`). |
| **Configuration & Errors** | [`app/core/config.py`](../app/core/config.py), [`app/core/exceptions.py`](../app/core/exceptions.py) | Loads typed `Settings` via `pydantic-settings` (validates `postgresql+asyncpg://` and `CACHE_VERSION_TTL_SECONDS > CACHE_DATA_TTL_SECONDS`); maps domain/retention errors to structured JSON HTTP responses (`400`, `403`, `404`, `409`, `503`). |
| **Database & ORM Guard** | [`app/core/database.py`](../app/core/database.py) | Manages async engine/sessionmaker (`DB_POOL_SIZE=10`, `DB_MAX_OVERFLOW=20`, `pool_pre_ping=True`) and attaches the `before_flush` listener `prevent_orm_physical_delete`. |
| **Redis & Lua Engine** | [`app/core/redis.py`](../app/core/redis.py) | Manages async Redis connections (`socket_timeout=0.5s`, `health_check_interval=30s`), registers atomic Lua scripts, computes jittered TTLs, and fails open on `RedisError`/`OSError`/`TimeoutError`. |
| **ORM Models & Migrations** | [`app/models/`](../app/models/), [`alembic/`](../alembic/) | Defines `Course`, `StudyMaterial`, and `SoftDeleteRetentionMixin` (`retain_until = deleted_at + 7 years`), partial indexes (`WHERE is_deleted = false`), `ON DELETE RESTRICT` FK, and PostgreSQL `BEFORE DELETE` triggers. |
| **Repositories** | [`app/repositories/`](../app/repositories/) | Executes active-only queries (`is_deleted = false`), soft deletes, restorations, and admin-only archived queries; flushes changes without committing so services control transaction boundaries. |
| **Cache Manager & Keys** | [`app/services/cache_keys.py`](../app/services/cache_keys.py), [`app/services/cache_manager.py`](../app/services/cache_manager.py), [`app/services/dto.py`](../app/services/dto.py) | Builds consistent keys, serializes/deserializes lossless typed DTOs (`CourseDTO`, `CourseDetailDTO`, `StudyMaterialDTO`, `PaginatedDTO`), and runs version-guarded cache-aside (`get_or_load_item`, `get_or_load_list`). |
| **Business Services** | [`app/services/course_service.py`](../app/services/course_service.py), [`app/services/material_service.py`](../app/services/material_service.py) | Orchestrates DB commits followed by atomic cross-entity Redis invalidations; returns `ServiceResponse(data, cache_status)` for `X-Cache` headers. |
| **API v1 & Schemas** | [`app/api/v1/`](../app/api/v1/), [`app/schemas/`](../app/schemas/) | Validates HTTP payloads (`fee_inr > 0`, valid URLs, `duration_minutes > 0`, pagination bounds), delegates to services, and attaches `X-Cache: HIT \| MISS \| BYPASS`. |

---

## 3. Core Read & Write Flows

### Cache-Aside Read Flow (`GET`)
1. **Disabled / Bypass check:** If `CACHE_ENABLED=false` (or the endpoint is `/archived`), `CacheManager` skips Redis and returns the PostgreSQL result with `X-Cache: BYPASS`.
2. **Item / Detail lookup (`get_or_load_item`):**
   - Check Redis (`GET data_key`). On valid JSON hit, deserialize the DTO and return `X-Cache: HIT`.
   - On miss, atomically read/initialize `version_key` via `ENSURE_AND_GET_VERSION_LUA` **before** querying PostgreSQL.
   - Load active records from PostgreSQL via the repository. If missing or soft-deleted, `RecordNotFoundError` (`404`) propagates and nothing is cached.
   - Populate Redis via `SET_IF_VERSION_MATCHES_LUA` (`SET` only if `version_key` still equals `expected_version`), returning `X-Cache: MISS`.
3. **List lookup (`get_or_load_list`):**
   - Read/initialize the namespace version token (`courses:list:ver`, `materials:list:ver`, or `course:{id}:materials:ver`) first.
   - Embed that version into the list key (e.g., `edtech:courses:list:v3:o=0:l=20:cat=JEE-MAIN:pub=*`) and check Redis.
   - On miss, query PostgreSQL and populate via `SET_IF_VERSION_MATCHES_LUA`, returning `X-Cache: MISS`.

### Database Write Flow (`POST` / `PATCH` / `DELETE` / `POST .../restore`)
1. Validate request payload via Pydantic schemas (`422` on invalid input).
2. Execute repository mutation inside the `AsyncSession` and **`await session.commit()`** first.
   - If the DB commit fails (e.g., `409 ConflictError` on duplicate active course code or restoring a material whose parent course is deleted), Redis is **never** modified.
3. After commit succeeds, call `CacheManager.delete_and_bump(...)` to execute `INVALIDATE_AND_BUMP_LUA`, atomically deleting stale item/detail keys and incrementing affected version tokens.

---

## 4. Redis Lua Scripts & Version-Guarded Cache Fill

In naive cache-aside, a concurrent read can observe a stale PostgreSQL snapshot `V1`, pause before writing to Redis while a concurrent write commits `V2` and deletes the cache key, and then overwrite Redis with stale `V1`.

To prevent this without distributed read locks, `app/core/redis.py` registers three atomic Lua scripts:

1. **`ENSURE_AND_GET_VERSION_LUA`**
   - Reads `KEYS[1]` (`version_key`). If absent, initializes it to `"1"` with `EX CACHE_VERSION_TTL_SECONDS` and returns the version string.
2. **`SET_IF_VERSION_MATCHES_LUA`**
   - Compares `GET KEYS[2]` (`version_key`) against `ARGV[3]` (`expected_version` captured before the DB query).
   - Writes `KEYS[1]` (`data_key`) with jittered TTL only when the versions match (`return 1`); if a concurrent write bumped `version_key`, the script aborts (`return 0`) so stale DB data never enters Redis.
3. **`INVALIDATE_AND_BUMP_LUA`**
   - Deletes `KEYS[1..num_data]` (`DEL`) and increments `KEYS[num_data+1..#KEYS]` (`INCR` + `EXPIRE CACHE_VERSION_TTL_SECONDS`) in a single atomic Redis round-trip.

**Why `CACHE_VERSION_TTL_SECONDS` (`86400s`) > `CACHE_DATA_TTL_SECONDS` (`300s`):**
`Settings.validate_version_ttl` enforces `CACHE_VERSION_TTL_SECONDS > CACHE_DATA_TTL_SECONDS`. If a version key expired while a cached data key or an in-flight DB read was still active, a subsequent read could re-initialize the version to `"1"` and collide with an older version. Keeping version tokens alive far longer than data payloads (and refreshing their TTL on every invalidation bump) prevents premature version resets.

*(See [Cache Invalidation Strategy](./cache-invalidation-strategy.md) for sequence diagrams and the complete per-operation matrix.)*

---

## 5. TTL Jitter & Redis Outage Handling

### TTL Jitter (`compute_ttl_with_jitter`)
- Base data TTL is `CACHE_DATA_TTL_SECONDS = 300` (5 minutes) with `CACHE_TTL_JITTER_PERCENT = 0.10` (`±10%`, yielding `270s–330s`).
- Applying random jitter spreads key expirations across time so large batches of keys seeded or warmed together do not expire simultaneously and trigger a synchronized PostgreSQL stampede.

### Graceful Degradation (Fail-Open)
- `RedisClientManager` configures tight timeouts (`REDIS_SOCKET_TIMEOUT_SECONDS = 0.5`, `REDIS_SOCKET_CONNECT_TIMEOUT_SECONDS = 0.5`) and catches `(RedisError, OSError, TimeoutError)` on every `ping`, `get_value`, `ensure_and_get_version`, `set_if_version_matches`, and `invalidate_and_bump` call.
- On a Redis outage:
  - Read operations receive `expected_version = None`, skip cache writes, query PostgreSQL directly, and return `X-Cache: BYPASS`.
  - Corrupt JSON or schema-incompatible payloads in Redis are logged as warnings and treated as cache misses without failing requests.
  - `GET /health` reports `"status": "degraded"` with HTTP `200 OK` as long as PostgreSQL is reachable, and HTTP `503 Service Unavailable` only if PostgreSQL is down.

---

## 6. Seven-Year Soft-Delete Retention & Restoration

Physical deletions are prohibited across all retained tables (`courses` and `study_materials`):
- **Soft delete (`DELETE` endpoints):** `SoftDeleteRetentionMixin.soft_delete()` sets `is_deleted = True`, `deleted_at = utc_now()`, and `retain_until = deleted_at + relativedelta(years=7)` (calendar-accurate, including leap-day handling such as `2024-02-29 → 2031-02-28`).
- **Restore (`POST .../restore`):** `SoftDeleteRetentionMixin.restore()` sets `is_deleted = False`, clears `deleted_at = None` and `retain_until = None`, and records `restored_at = utc_now()`. Restoring a `StudyMaterial` is rejected (`409 Conflict`) if its parent `Course` is still soft-deleted; restoring a `Course` is rejected (`409 Conflict`) if another active course now owns the same `code`.
- **Multi-layer delete protection:**
  1. Repositories expose no physical delete methods.
  2. SQLAlchemy's `before_flush` listener (`prevent_orm_physical_delete`) raises `RetentionPolicyViolationError` (`403`) if `session.delete()` is ever called on a protected model.
  3. Alembic migration [`53d55bc3199f`](../alembic/versions/53d55bc3199f_create_courses_and_study_materials.py) installs `ON DELETE RESTRICT` on `study_materials.course_id` and PostgreSQL `BEFORE DELETE` triggers (`prevent_physical_delete()`) on both tables so even raw SQL `DELETE` statements fail at the database level.

---

## 7. Measured Performance Impact

Controlled `k6` load tests against `1,005` active courses and `10,000` active study materials (varying only `CACHE_ENABLED=false` vs. `CACHE_ENABLED=true`) demonstrated:
- **Read-Heavy Workload (`k6_read_heavy.js`):** Steady-state average latency dropped **86.83%** (`50.50 ms → 6.65 ms`), p99 dropped **90.17%** (`402.99 ms → 39.61 ms`), throughput rose **+69.81%** (`149.92 → 254.57 req/s`), with a **98.54%** steady-state cache hit ratio and `0.00%` errors.
- **Mixed Workload (`k6_mixed_workload.js`, 85% reads / 15% `PATCH`):** Steady-state read average latency dropped **84.67%** (`67.32 ms → 10.32 ms`), p99 dropped **90.23%** (`425.21 ms → 41.53 ms`), throughput rose **+83.73%** (`98.55 → 181.07 req/s`), with a **59.89%** hit ratio due to frequent invalidations on hot items and `0.00%` errors.

*(Full methodology, metrics, and analysis are in [Benchmark Report](./benchmark-report.md).)*

---

## 8. Design Trade-Offs & Limitations

| Design Choice | Benefit | Trade-Off / Limitation |
| :--- | :--- | :--- |
| **Cache-Aside + Delete/Bump on Write** | DB commits remain authoritative; avoids out-of-order blind cache overwrites; cold unused records are never cached. | First read after any write incurs a cache miss (`MISS`) and one PostgreSQL round-trip. |
| **Versioned Namespaces (`INCR`) for Lists** | O(1) invalidation across arbitrary pagination/filter permutations without `KEYS *` or `SCAN`. | Superseded `v{n}` list keys stay in Redis until their short TTL (`~300s`) expires or Redis LRU evicts them (`allkeys-lru`). |
| **Multi-Key Lua Scripts** | Guarantees atomic check-and-set and multi-key invalidation in one Redis round-trip. | Assumes a single Redis instance (or Redis Cluster slots aligned via `{hash_tags}`, which are not currently added to keys). |
| **Fail-Open on Redis Outage** | API remains available (`X-Cache: BYPASS`) when Redis restarts or times out. | A prolonged Redis outage shifts 100% of read traffic to PostgreSQL. Additionally, if Redis temporarily loses connectivity *during* a write invalidation and recovers immediately, stale keys could persist until their TTL (`~300s`) expires. |
| **No Distributed Single-Flight Lock** | Keeps read paths simple and lock-free. | Under extreme concurrency on a newly expired hot key, multiple requests could miss simultaneously and hit PostgreSQL (mitigated by `±10%` TTL jitter). |
| **Soft Deletes Only (No Purge)** | Guarantees 7-year compliance and instant recoverability. | Tables grow monotonically over time; active query speed is preserved using PostgreSQL partial indexes (`WHERE is_deleted = false`). |
