import http from "k6/http";
import { check, sleep } from "k6";
import exec from "k6/execution";
import { Counter, Trend } from "k6/metrics";

const BASE_URL = __ENV.BASE_URL || "http://127.0.0.1:8000";
const STEADY_VUS = Number(__ENV.VUS || 15);
const WARMUP_VUS = Number(__ENV.WARMUP_VUS || 5);
const WARMUP_DURATION = __ENV.WARMUP_DURATION || "15s";
const STEADY_DURATION = __ENV.STEADY_DURATION || "45s";

const steadyReadLatency = new Trend("steady_read_duration", true);
const steadyWriteLatency = new Trend("steady_write_duration", true);
const cacheHits = new Counter("cache_hits");
const cacheMisses = new Counter("cache_misses");
const cacheBypasses = new Counter("cache_bypasses");

const EXAM_CATEGORIES = ["JEE-MAIN", "JEE-ADV", "NEET-UG", "UPSC-CSE", "GATE-CS", "CAT-MBA"];

export const options = {
  summaryTrendStats: ["avg", "min", "med", "p(90)", "p(95)", "p(99)", "max"],
  scenarios: {
    warmup: {
      executor: "constant-vus",
      vus: WARMUP_VUS,
      duration: WARMUP_DURATION,
      exec: "mixedWorkload",
      tags: { phase: "warmup" },
    },
    steady_state: {
      executor: "ramping-vus",
      startTime: WARMUP_DURATION,
      stages: [
        { duration: "10s", target: STEADY_VUS },
        { duration: STEADY_DURATION, target: STEADY_VUS },
        { duration: "10s", target: 0 },
      ],
      exec: "mixedWorkload",
      tags: { phase: "steady" },
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.01"],
    http_req_duration: ["p(95)<2500"],
    checks: ["rate>0.99"],
  },
};

function recordReadMetrics(res) {
  const headerVal = res.headers["X-Cache"] || res.headers["x-cache"] || "";
  if (exec.scenario.name !== "steady_state") {
    return;
  }
  steadyReadLatency.add(res.timings.duration);
  if (headerVal === "HIT") {
    cacheHits.add(1);
  } else if (headerVal === "MISS") {
    cacheMisses.add(1);
  } else if (headerVal === "BYPASS") {
    cacheBypasses.add(1);
  }
}

function pickSkewedId(ids) {
  const hotPoolSize = Math.max(1, Math.floor(ids.length * 0.2));
  if (Math.random() < 0.8) {
    return ids[Math.floor(Math.random() * hotPoolSize)];
  }
  return ids[Math.floor(Math.random() * ids.length)];
}

export function setup() {
  const coursesRes = http.get(`${BASE_URL}/api/v1/courses?offset=0&limit=100`);
  if (coursesRes.status !== 200) {
    throw new Error(`Setup failed fetching courses: status=${coursesRes.status}`);
  }
  const courseIds = (coursesRes.json().items || []).map((c) => c.id);
  if (courseIds.length === 0) {
    throw new Error("No active courses found. Run `python scripts/seed_data.py` before benchmarking.");
  }

  const materialsRes = http.get(`${BASE_URL}/api/v1/materials?offset=0&limit=100`);
  if (materialsRes.status !== 200) {
    throw new Error(`Setup failed fetching materials: status=${materialsRes.status}`);
  }
  const materialIds = (materialsRes.json().items || []).map((m) => m.id);
  if (materialIds.length === 0) {
    throw new Error(
      "No active study materials found. Run `python scripts/seed_data.py` before benchmarking."
    );
  }

  return { courseIds, materialIds };
}

export function mixedWorkload(data) {
  const courseId = pickSkewedId(data.courseIds);
  const materialId = pickSkewedId(data.materialIds);
  const category = EXAM_CATEGORIES[Math.floor(Math.random() * EXAM_CATEGORIES.length)];
  const roll = Math.random();

  if (roll < 0.85) {
    // 85% reads across item, detail, course-materials, and list endpoints
    let res;
    if (roll < 0.25) {
      res = http.get(`${BASE_URL}/api/v1/courses/${courseId}`);
    } else if (roll < 0.45) {
      res = http.get(`${BASE_URL}/api/v1/courses/${courseId}?include_materials=true`);
    } else if (roll < 0.60) {
      res = http.get(`${BASE_URL}/api/v1/courses?offset=0&limit=20&exam_category=${category}`);
    } else if (roll < 0.75) {
      res = http.get(`${BASE_URL}/api/v1/courses/${courseId}/materials?offset=0&limit=20`);
    } else {
      res = http.get(`${BASE_URL}/api/v1/materials/${materialId}`);
    }

    check(res, {
      "read status is 200": (r) => r.status === 200,
      "X-Cache header present": (r) => Boolean(r.headers["X-Cache"] || r.headers["x-cache"]),
    });
    recordReadMetrics(res);
  } else if (roll < 0.93) {
    // ~8% non-destructive Course PATCH updates (triggers course & list invalidation)
    const updatedFee = (5000 + Math.floor(Math.random() * 15000)).toFixed(2);
    const res = http.patch(
      `${BASE_URL}/api/v1/courses/${courseId}`,
      JSON.stringify({
        fee_inr: updatedFee,
        description: `Benchmark updated fee=${updatedFee}`,
      }),
      { headers: { "Content-Type": "application/json" } }
    );
    check(res, {
      "course update status is 200": (r) => r.status === 200,
    });
    if (exec.scenario.name === "steady_state") {
      steadyWriteLatency.add(res.timings.duration);
    }
  } else {
    // ~7% non-destructive StudyMaterial PATCH updates (triggers cross-entity invalidation)
    const orderIdx = 1 + Math.floor(Math.random() * 20);
    const res = http.patch(
      `${BASE_URL}/api/v1/materials/${materialId}`,
      JSON.stringify({
        order_index: orderIdx,
        topic: `Benchmark Unit ${orderIdx}`,
      }),
      { headers: { "Content-Type": "application/json" } }
    );
    check(res, {
      "material update status is 200": (r) => r.status === 200,
    });
    if (exec.scenario.name === "steady_state") {
      steadyWriteLatency.add(res.timings.duration);
    }
  }

  sleep(0.05);
}
