# Benchmark Report — EdTech Caching Layer Overhaul

> **Execution Status:** **Completed.** All four `k6` benchmark runs were executed against the live FastAPI + PostgreSQL 16 + Redis 7 stack, with raw JSON summaries saved in `benchmarks/results/`. All figures below come directly from those measured outputs.

---

## 1. Test Environment & Dataset

- **Backend:** Python 3.12, FastAPI, Uvicorn (`--workers 1` for controlled local comparison)
- **Database:** PostgreSQL 16 (`docker-compose.yml` port `5433:5432`)
- **Cache:** Redis 7 (`docker-compose.yml` port `6379:6379`, `maxmemory 256mb`, `allkeys-lru`)
- **Seeded Dataset (`scripts/seed_data.py`):**
  - **Seeded benchmark courses:** `1,000` across 6 competitive exam categories (`JEE-MAIN`, `JEE-ADV`, `NEET-UG`, `UPSC-CSE`, `GATE-CS`, `CAT-MBA`)
  - **Seeded benchmark study materials:** `10,000` (`10` per course across `pdf`, `video`, `notes`, `quiz`)
  - **Active DB totals during benchmark runs:** `1,005` active courses (including 5 prior multi-session test rows) and `10,000` active study materials
  - **Sampled IDs in `k6` `setup()`:** Top `100` active course IDs and top `100` active material IDs (`80%` of requests skewed to the hottest `20%` of sampled IDs)

---

## 2. Workloads & Load Profiles

Both `k6` scripts use identical `summaryTrendStats` (`avg`, `min`, `med`, `p(90)`, `p(95)`, `p(99)`, `max`), a `50 ms` per-iteration think time (`sleep(0.05)`), and two sequential scenarios totaling **80 seconds** of traffic (`15s` warm-up + `65s` steady-state ramp/hold/ramp-down):

1. **`benchmarks/k6_read_heavy.js` (100% Reads)**
   - **Warm-up period:** `5` VUs for `15s` (excluded from `steady_http_req_duration` and cache counters)
   - **Steady-state period (starts at `15s`):** ramp `0 → 20` VUs (`10s`), hold `20` VUs (`45s`), ramp `20 → 0` VUs (`10s`)
   - **Request mix (skewed 80/20 toward hot items):**
     - `25%` `GET /api/v1/courses/{id}`
     - `20%` `GET /api/v1/courses/{id}?include_materials=true`
     - `20%` `GET /api/v1/courses?offset=0&limit=20&exam_category=...`
     - `15%` `GET /api/v1/courses/{id}/materials?offset=0&limit=20`
     - `12%` `GET /api/v1/materials/{id}`
     - `8%` `GET /api/v1/materials?offset=0&limit=20&course_id={id}`

2. **`benchmarks/k6_mixed_workload.js` (85% Reads / 15% Non-Destructive Writes)**
   - **Warm-up period:** `5` VUs for `15s` (excluded from `steady_read_duration`, `steady_write_duration`, and cache counters)
   - **Steady-state period (starts at `15s`):** ramp `0 → 15` VUs (`10s`), hold `15` VUs (`45s`), ramp `15 → 0` VUs (`10s`)
   - **Request mix:**
     - `85%` Reads across course items, course details, course lists, course material lists, and material items
     - `8%` `PATCH /api/v1/courses/{id}` (invalidates course item, course detail, and course list caches)
     - `7%` `PATCH /api/v1/materials/{id}` (invalidates material item, global list, course material list, and parent course detail caches)

---

## 3. Repeatable Before/After Comparison Procedure

To keep the comparison valid, **only `CACHE_ENABLED`** (`false` vs. `true`) changed between Run A and Run B. PostgreSQL/Redis containers, the seeded dataset, Uvicorn worker count (`--workers 1`), and `k6` script flags remained identical.

> **Important:** `app/core/config.py` caches `Settings` at application startup (`@lru_cache`). Uvicorn must be stopped and restarted after changing `CACHE_ENABLED` in `.env`.

### Phase A — Uncached Baseline (`CACHE_ENABLED=false`)
1. Set `CACHE_ENABLED=false` in `.env` and start Uvicorn (`--workers 1`).
2. Confirm `"cache_enabled": false` at `http://127.0.0.1:8000/health`.
3. Execute:
   ```powershell
   k6 run --summary-export=benchmarks/results/read_heavy_uncached.json benchmarks/k6_read_heavy.js
   k6 run --summary-export=benchmarks/results/mixed_uncached.json benchmarks/k6_mixed_workload.js
   ```
4. Stop Uvicorn (`Ctrl+C`).

### Phase B — Cached Run (`CACHE_ENABLED=true`)
1. Flush Redis (`FLUSHDB`) so the warm-up phase starts cleanly.
2. Set `CACHE_ENABLED=true` in `.env` and restart Uvicorn (`--workers 1`).
3. Confirm `"cache_enabled": true` at `http://127.0.0.1:8000/health`.
4. Execute the identical `k6` commands:
   ```powershell
   k6 run --summary-export=benchmarks/results/read_heavy_cached.json benchmarks/k6_read_heavy.js
   k6 run --summary-export=benchmarks/results/mixed_cached.json benchmarks/k6_mixed_workload.js
   ```

---

## 4. Measured Results Comparison

Raw outputs:
- [read_heavy_uncached.json](../benchmarks/results/read_heavy_uncached.json)
- [read_heavy_cached.json](../benchmarks/results/read_heavy_cached.json)
- [mixed_uncached.json](../benchmarks/results/mixed_uncached.json)
- [mixed_cached.json](../benchmarks/results/mixed_cached.json)

### A. Read-Heavy Workload (`benchmarks/k6_read_heavy.js`)

| Metric | `CACHE_ENABLED=false` | `CACHE_ENABLED=true` | Change |
| :--- | :--- | :--- | :--- |
| **Virtual Users / Duration** | 5 VUs (15s warmup) + 20 VUs (65s ramp/steady) | 5 VUs (15s warmup) + 20 VUs (65s ramp/steady) | Identical profile |
| **Total HTTP Requests (`http_reqs.count`)** | 12,008 | 20,404 | **+69.92%** |
| **Throughput (`http_reqs.rate`)** | 149.92 req/s | 254.57 req/s | **+69.81% (1.70x)** |
| **HTTP Failure Rate (`http_req_failed`)** | 0.00% (0 / 12,008) | 0.00% (0 / 20,404) | No errors in either run |
| **Steady Average Latency (`steady_http_req_duration.avg`)** | 50.50 ms | 6.65 ms | **-86.83%** |
| **Steady Median / p50 Latency (`med`)** | 27.18 ms | 4.52 ms | **-83.36%** |
| **Steady p95 Latency (`p(95)`)** | 138.81 ms | 19.14 ms | **-86.21%** |
| **Steady p99 Latency (`p(99)`)** | 402.99 ms | 39.61 ms | **-90.17%** |
| **Steady Max Latency (`max`)** | 978.07 ms | 70.01 ms | **-92.84%** |
| **Overall Latency (`http_req_duration` avg / med / p95 / p99)** | 46.52 / 25.41 / 130.46 / 392.76 ms | 6.78 / 4.59 / 19.67 / 40.13 ms | **-85.42% avg / -89.78% p99** |
| **Steady Cache `HIT` / `MISS` / `BYPASS`** | 0 / 0 / 10,798 | 18,864 / 279 / 0 | — |
| **Steady Cache Hit Ratio (`HIT / (HIT + MISS)`)** | N/A (caching disabled) | **98.54%** | — |

### B. Mixed Workload (`benchmarks/k6_mixed_workload.js`)

| Metric | `CACHE_ENABLED=false` | `CACHE_ENABLED=true` | Change |
| :--- | :--- | :--- | :--- |
| **Virtual Users / Duration** | 5 VUs (15s warmup) + 15 VUs (65s ramp/steady) | 5 VUs (15s warmup) + 15 VUs (65s ramp/steady) | Identical profile |
| **Total HTTP Requests (`http_reqs.count`)** | 7,894 | 14,512 | **+83.84%** |
| **Throughput (`http_reqs.rate`)** | 98.55 req/s | 181.07 req/s | **+83.73% (1.84x)** |
| **HTTP Failure Rate (`http_req_failed`)** | 0.00% (0 / 7,894) | 0.00% (0 / 14,512) | No errors in either run |
| **Steady Read Avg Latency (`steady_read_duration.avg`)** | 67.32 ms | 10.32 ms | **-84.67%** |
| **Steady Read Median / p50 Latency (`med`)** | 53.81 ms | 8.44 ms | **-84.31%** |
| **Steady Read p95 Latency (`p(95)`)** | 173.66 ms | 24.58 ms | **-85.84%** |
| **Steady Read p99 Latency (`p(99)`)** | 425.21 ms | 41.53 ms | **-90.23%** |
| **Steady Write Avg Latency (`steady_write_duration.avg`)** | 81.80 ms | 18.10 ms | **-77.88%** |
| **Steady Write p50 / p95 / p99 Latency** | 67.51 / 220.12 / 436.28 ms | 15.82 / 36.55 / 53.84 ms | **-76.57% / -83.40% / -87.66%** |
| **Overall Latency (`http_req_duration` avg / med / p95 / p99)** | 62.14 / 51.73 / 152.16 / 418.07 ms | 11.43 / 10.00 / 25.71 / 44.06 ms | **-81.61% avg / -89.46% p99** |
| **Steady Cache `HIT` / `MISS` / `BYPASS`** | 0 / 0 / 5,752 | 6,748 / 4,519 / 0 | — |
| **Steady Cache Hit Ratio (`HIT / (HIT + MISS)`)** | N/A (caching disabled) | **59.89%** | — |

---

## 5. Analysis, Trade-Offs & Limitations

1. **Read Latency & Tail-Latency Reduction:**
   - In the read-heavy workload, serving **98.54%** of steady-state reads from Redis reduced average latency by **86.83%** (`50.50 ms → 6.65 ms`) and cut p99 tail latency by **90.17%** (`402.99 ms → 39.61 ms`).
   - Even with 15% concurrent writes in the mixed workload, steady-state read latency improved by **84.67%** on average (`67.32 ms → 10.32 ms`) and **90.23%** at p99 (`425.21 ms → 41.53 ms`).

2. **Why the Mixed Workload Has a Lower Cache Hit Ratio (`59.89%` vs. `98.54%`):**
   - In `k6_mixed_workload.js`, roughly **15%** of all requests mutate data (`8%` `PATCH /api/v1/courses/{id}` and `7%` `PATCH /api/v1/materials/{id}`), targeting the same skewed 80/20 hot-ID pool as the reads.
   - Each course `PATCH` deletes `course:{id}` and `course:{id}:detail` and bumps `courses:list:ver` and `course:{id}:materials:ver`, invalidating all active course-list permutations and that course's detail/material caches.
   - Each material `PATCH` performs cross-entity invalidation—deleting `material:{id}` and `course:{course_id}:detail` while bumping `material:{id}:ver`, `materials:list:ver`, and `course:{course_id}:materials:ver`.
   - As a result, `4,519` out of `11,267` steady-state mixed reads were cache misses (`59.89%` hit ratio) that re-queried PostgreSQL and re-warmed Redis. This lower hit ratio is expected and intentional: correctness and zero stale reads are prioritized over preserving stale cache entries across mutations.

3. **Why Throughput Scaled by `1.70x`–`1.84x` Despite `~85%` Latency Drops:**
   - Both scripts include a fixed `50 ms` per-iteration pause (`sleep(0.05)`). In the read-heavy cached run, median iteration duration was `55.33 ms` (`~50 ms` sleep + `~4.5 ms` request), meaning throughput was capped by client think time rather than server CPU saturation.
   - In the uncached runs, PostgreSQL query execution and connection-pool contention pushed average iteration durations up to `98.34 ms` (read-heavy) and `114.70 ms` (mixed), limiting throughput to `149.92 req/s` and `98.55 req/s`.

4. **Observed Write-Latency Improvement Under Mixed Load (`81.80 ms → 18.10 ms`):**
   - Although `PATCH` requests perform slightly more work when caching is enabled (PostgreSQL commit + atomic Redis Lua invalidation), average steady-state write latency dropped by **77.88%** (`81.80 ms → 18.10 ms`).
   - This is explained by database offloading: because Redis absorbed `59.89%` of steady-state reads, PostgreSQL experienced far less concurrent read/connection-pool contention (`DB_POOL_SIZE=10`) during the cached run, allowing `PATCH` transactions to commit faster.

5. **Environment Limitations:**
   - All components (Uvicorn `--workers 1`, PostgreSQL 16, Redis 7, and `k6`) ran on a single local Windows machine sharing CPU and memory, so absolute latency numbers reflect local single-node overhead rather than multi-node production networking.
   - Both runs achieved `0.00%` HTTP failures (`checks` pass rate `100%`), confirming no dropped requests or threshold breaches skewed the measurements.
