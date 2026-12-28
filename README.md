# Caching Layer Overhaul — EdTech

Backend engineering project implementing a **Redis 7 cache-aside layer** over **PostgreSQL 16** for an online coaching institute serving competitive exam students, featuring atomic Lua version-guarded cache invalidation, cross-entity cache consistency, and a **7-year soft-delete retention policy**.

## Architecture Overview

```text
Clients / k6 ──► FastAPI (/api/v1) ──► CourseService / StudyMaterialService
                                              │                    │
                         Versioned Lua CAS    │                    │ Source of Truth
                         & O(1) Invalidation  ▼                    ▼
                                           Redis 7           PostgreSQL 16
                                      (Item & Versioned      (Partial Indexes &
                                         List Caches)       BEFORE DELETE Trigger)
```

- **PostgreSQL as Source of Truth:** All writes commit to PostgreSQL first before invalidating Redis keys.
- **Race-Free Cache-Aside:** Atomic Redis Lua scripts (`ENSURE_AND_GET_VERSION_LUA`, `SET_IF_VERSION_MATCHES_LUA`, `INVALIDATE_AND_BUMP_LUA`) prevent slow in-flight DB reads from overwriting Redis after concurrent updates.
- **O(1) List Invalidation:** Paginated/filtered list endpoints embed namespace version tokens (`courses:list:ver`, `materials:list:ver`, `course:{id}:materials:ver`) instead of running `KEYS` or `SCAN`.
- **Fail-Open Resilience:** Redis timeouts or outages fall back cleanly to PostgreSQL (`X-Cache: BYPASS`) while keeping `/health` operational (`degraded`).
- **7-Year Retention:** Physical deletions are blocked by both an ORM `before_flush` guard and PostgreSQL `BEFORE DELETE` triggers (`ON DELETE RESTRICT` FK); records are soft-deleted (`retain_until = deleted_at + 7 years`) and restorable.

### Tech Stack
- **Python 3.12**, **FastAPI**, **Pydantic v2**
- **PostgreSQL 16**, **Async SQLAlchemy 2.0** (`asyncpg`), **Alembic**
- **Redis 7** (`redis.asyncio` + registered Lua scripts)
- **Pytest**, **httpx**, **Ruff**, **k6**, **Docker Compose**

---

## Documentation

- [System Design Document](docs/design-document.md) — Architecture diagram, component responsibilities, Lua scripts, TTL jitter, outage handling, and trade-offs.
- [Cache Invalidation Strategy](docs/cache-invalidation-strategy.md) — Key schema, complete invalidation matrix, cross-entity invalidation, and concurrency race prevention.
- [Benchmark Report](docs/benchmark-report.md) — Controlled `k6` before/after comparison methodology and measured results.

---

## Setup & Starting the Application

1. **Create `.env` from the template** and configure your PostgreSQL credentials:
   ```powershell
   Copy-Item .env.example .env
   ```

2. **Create and activate the virtual environment, then install dependencies:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -e ".[dev]"
   ```

3. **Start PostgreSQL 16 and Redis 7:**
   ```powershell
   docker compose up -d
   docker compose ps
   ```

4. **Apply database migrations:**
   ```powershell
   alembic upgrade head
   ```

5. **Start the FastAPI server:**
   ```powershell
   uvicorn app.main:app --reload
   ```

6. **Interactive API Documentation & Health Check:**
   - Health check: `http://127.0.0.1:8000/health`
   - Swagger UI: `http://127.0.0.1:8000/docs`
   - ReDoc: `http://127.0.0.1:8000/redoc`

---

## API Endpoint Overview (`/api/v1`)

Read endpoints expose cache observability via the `X-Cache` response header (`HIT`, `MISS`, or `BYPASS`).

### Infrastructure
| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/health` | Checks PostgreSQL & Redis connectivity (`ok`, `degraded`, or `unhealthy`) |

### Courses (`/api/v1/courses`)
| Method | Path | Description | Cache Behavior |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/courses` | List active courses (`offset`, `limit`, `exam_category`, `is_published`) | Versioned cache (`HIT`/`MISS`/`BYPASS`) |
| `GET` | `/api/v1/courses/{course_id}` | Get active course (`?include_materials=true` optional) | Version-guarded item/detail cache |
| `GET` | `/api/v1/courses/{course_id}/materials` | List active materials belonging to a course | Versioned course-materials cache |
| `POST` | `/api/v1/courses` | Create a new course | Commits DB, bumps list version |
| `PATCH` | `/api/v1/courses/{course_id}` | Partially update an active course | Commits DB, invalidates course & lists |
| `DELETE` | `/api/v1/courses/{course_id}` | Soft-delete course (`retain_until` = `deleted_at + 7 years`) | Commits DB, invalidates course, child materials & lists |
| `POST` | `/api/v1/courses/{course_id}/restore` | Restore a soft-deleted course | Commits DB, invalidates course, child materials & lists |
| `GET` | `/api/v1/courses/archived` | List soft-deleted courses (admin/audit) | Bypasses active cache (`BYPASS`) |
| `GET` | `/api/v1/courses/archived/{course_id}` | Get a soft-deleted course by ID | Bypasses active cache (`BYPASS`) |

### Study Materials (`/api/v1/materials`)
| Method | Path | Description | Cache Behavior |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/materials` | List active materials (`offset`, `limit`, `course_id`, `subject`, `material_type`) | Versioned cache (`HIT`/`MISS`/`BYPASS`) |
| `GET` | `/api/v1/materials/{material_id}` | Get an active study material by ID | Version-guarded item cache |
| `POST` | `/api/v1/materials` | Create a study material under an active course | Commits DB, invalidates global & course material lists + course detail |
| `PATCH` | `/api/v1/materials/{material_id}` | Partially update an active material | Commits DB, invalidates item, global list & affected course caches |
| `DELETE` | `/api/v1/materials/{material_id}` | Soft-delete material (`retain_until` = `deleted_at + 7 years`) | Commits DB, invalidates item, global list & parent course caches |
| `POST` | `/api/v1/materials/{material_id}/restore` | Restore a soft-deleted material | Commits DB, invalidates item, global list & parent course caches |
| `GET` | `/api/v1/materials/archived` | List soft-deleted materials (`course_id` filter optional) | Bypasses active cache (`BYPASS`) |
| `GET` | `/api/v1/materials/archived/{material_id}` | Get a soft-deleted material by ID | Bypasses active cache (`BYPASS`) |

---

## Example API Requests

```powershell
# 1. Create a Course
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/courses" `
  -ContentType "application/json" `
  -Body '{"code":"JEE-2027-ADV","title":"JEE Advanced Physics","exam_category":"JEE","instructor_name":"Prof. A. Verma","fee_inr":"14999.00"}'

# 2. Fetch twice to observe X-Cache: MISS then HIT
Invoke-WebRequest -Uri "http://127.0.0.1:8000/api/v1/courses/1" | Select-Object StatusCode, @{N='X-Cache';E={$_.Headers['X-Cache']}}

# 3. Soft delete & restore
Invoke-RestMethod -Method Delete -Uri "http://127.0.0.1:8000/api/v1/courses/1"
Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/v1/courses/archived/1"
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/courses/1/restore"
```

---

## Running Quality Checks & Automated Tests

The test suite (`27` tests across `7` modules) verifies ORM relationships, 7-year retention and PostgreSQL triggers, cache hit/miss, cross-entity invalidation, concurrent race protection, Redis outage fallback, HTTP validation, and seeder idempotency:

```powershell
ruff check app tests alembic scripts
ruff format --check app tests alembic scripts
pytest -v
```

---

## Data Seeding & k6 Performance Benchmarks

### 1. Install `k6` and Seed Data
```powershell
winget install k6 --source winget
k6 version

# Idempotently seed 1,000 courses and 10,000 study materials
python scripts/seed_data.py
```

### 2. Run Before/After Comparison
Keep PostgreSQL, Redis, seeded data, `--workers 1`, and `k6` scripts identical; change only `CACHE_ENABLED` in `.env` and restart `uvicorn`:

```powershell
# Uncached baseline (CACHE_ENABLED=false)
uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
k6 run --summary-export=benchmarks/results/read_heavy_uncached.json benchmarks/k6_read_heavy.js
k6 run --summary-export=benchmarks/results/mixed_uncached.json benchmarks/k6_mixed_workload.js

# Restart uvicorn with CACHE_ENABLED=true after flushing Redis (FLUSHDB)
k6 run --summary-export=benchmarks/results/read_heavy_cached.json benchmarks/k6_read_heavy.js
k6 run --summary-export=benchmarks/results/mixed_cached.json benchmarks/k6_mixed_workload.js
```

### 3. Measured Benchmark Results

All four runs completed with **0.00% HTTP errors** against `1,005` active courses and `10,000` active study materials (see [docs/benchmark-report.md](docs/benchmark-report.md) for full percentiles and analysis):

| Workload | Metric | `CACHE_ENABLED=false` | `CACHE_ENABLED=true` | Improvement |
| :--- | :--- | :--- | :--- | :--- |
| **Read-Heavy** (`k6_read_heavy.js`) | Steady Avg / p50 / p95 / p99 | 50.50 / 27.18 / 138.81 / 402.99 ms | 6.65 / 4.52 / 19.14 / 39.61 ms | **-86.83%** avg / **-90.17%** p99 |
| **Read-Heavy** (`k6_read_heavy.js`) | Throughput & Hit Ratio | 149.92 req/s (BYPASS) | 254.57 req/s (**98.54%** HIT) | **+69.81% (1.70x)** |
| **Mixed 85/15** (`k6_mixed_workload.js`) | Steady Read Avg / p50 / p95 / p99 | 67.32 / 53.81 / 173.66 / 425.21 ms | 10.32 / 8.44 / 24.58 / 41.53 ms | **-84.67%** avg / **-90.23%** p99 |
| **Mixed 85/15** (`k6_mixed_workload.js`) | Throughput & Hit Ratio | 98.55 req/s (BYPASS) | 181.07 req/s (**59.89%** HIT) | **+83.73% (1.84x)** |
