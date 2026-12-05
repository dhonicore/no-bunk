# Performance and load-test results

All numbers below are **local, non-production measurements** on a single
Linux host. They are evidence for code-level decisions, not a production
capacity guarantee. Production has Render/Vercel/Supabase network hops and a
different instance size.

## Environment

| Component | Value |
|---|---|
| API | FastAPI + uvicorn, 1 worker, Python 3.14 |
| Database | PostgreSQL 17 container |
| PostgREST | 12.2.12 container |
| Auth | Local ES256 JWKS proxy |
| Load generator | `backend/scripts/load_harness.py` (httpx async) |
| Load data | 100 users, 3 baselines each, 3 records each |
| EXPLAIN data | 100 users, 18,000 attendance records |

## Before/after: connection reuse and client caching

The starting commit (`33740d6`) created a new Supabase client (and therefore a
new HTTP connection pool) for every authenticated request. The current code
shares one process-wide `httpx` pool and caches user-scoped clients by token
hash (bounded LRU, 5-minute TTL).

`GET /api/home`, 200 requests per level:

| Concurrency | Before p95 | After p95 | Before CPU | After CPU | Before RSS | After RSS |
|---:|---:|---:|---:|---:|---:|---:|
| 10 | 254.6 ms | 238.6 ms | 132.9% | 40.0% | 233 MB | 94 MB |
| 25 | 621.2 ms | 529.4 ms | 134.8% | 53.2% | 319 MB | 98 MB |
| 50 | 1227.4 ms | 1250.2 ms | 134.5% | 56.4% | 440 MB | 100 MB |
| 100 | 2423.8 ms | 2235.7 ms | 128.9% | 53.3% | 542 MB | 104 MB |

Throughput was roughly unchanged (45–51 req/s) because the bottleneck is
downstream (single PostgREST/Postgres host and the shared 8-worker DB pool),
not connection setup. The material win is resource use: **~2.4–3.3× lower API
CPU and ~2.5–5.2× lower RSS** at the same load.

## Thread-pool experiment (rejected)

Raising the shared DB pool from 8 to 32 workers was measured and rejected:

| Concurrency | 8 workers p95 | 32 workers p95 | 8 workers rps | 32 workers rps |
|---:|---:|---:|---:|---:|
| 50 | 1250 ms | 1894 ms | 48.0 | 39.8 |
| 100 | 2236 ms | 2979 ms | 47.3 | 39.4 |

The pool is not the bottleneck; more concurrency increases downstream
contention. It remains at 8.

## Capacity at 100 concurrent users

- 200 requests, 0 errors (0% error rate).
- Throughput ~47 req/s; p50 1.86 s, p95 2.24 s, p99 2.39 s.
- API CPU ~53%, RSS ~104 MB.
- Database connections ~13; ~184 transactions/s.
- No 5xx, no timeouts, no attendance correctness failures.

This is adequate for the product's single-department scale. No Redis,
Kubernetes, message queue, read replica or sharding is justified by these
measurements.

## `/api/semesters` — the reported 1.15 s sample

Local measurements (100 requests per level, 18k attendance rows present):

| Concurrency | p50 | p95 | p99 | Throughput |
|---:|---:|---:|---:|---:|
| 1 | 57.8 ms | 59.0 ms | 59.0 ms | 17.6 req/s |
| 10 | 64.0 ms | 79.0 ms | 83.0 ms | 145.7 req/s |
| 50 | 236.2 ms | 556.5 ms | 599.9 ms | 156.0 req/s |

The endpoint is a single indexed `semester_config` read. The 1.15 s production
sample was not reproduced locally; it is consistent with Render cold start /
network RTT rather than query complexity. No code change was made for it.

## Query plans

`EXPLAIN (ANALYZE, BUFFERS)` on 18,000 records:

| Query | Plan | Execution |
|---|---|---|
| all records for one user | bitmap index scan `idx_attendance_records_user_subject` | 0.087 ms |
| one user + one date | bitmap index scan on the 013 unique key | 0.044 ms |
| one user + one subject | bitmap index scan `idx_attendance_records_user_subject` | 0.019 ms |
| baselines for one user | bitmap index scan on the unique key | 0.014 ms |

No new index was added: every hot path already uses an index and executes in
well under a millisecond. Adding an index without a demonstrated plan
regression would be cargo-culting.

## Query-count changes

- `GET /api/home`: 3 user/semester queries (baselines + records + phases) plus
  the cached 6-read semester context. Unchanged.
- Baseline save: was 1 records query per subject + 1 existence SELECT + N
  per-row UPDATEs; now 1 records query for all subjects + 1 upsert + 1
  onboarded update.
- Bulk attendance: was N per-row UPDATEs + 1 INSERT; now 1 idempotent upsert.
- Attendance single write: unchanged (1 lookup + 1 insert/update), with the
  baseline-overlap check.

## Correctness under concurrency

Real PostgreSQL/PostgREST integration tests (not mocks):

- 10 concurrent marks of the same key → exactly 1 row, conducted +1 (not +10).
- 3 duplicate requests → 1 row, no double count.
- Repeated bulk payload → `created=0`, `updated=2`, totals unchanged.
- Present → Absent → Undo → reload verified against the API and DB.
- Cross-user isolation and direct-PostgREST rule enforcement verified.

## Caveats

- Local HTTP (no TLS), same host for API/PostgREST/Postgres; production
  network latency will be higher.
- Single uvicorn worker; Render may run a different worker/replica count.
- The load generator and API share the host CPU, so CPU percentages are
  indicative, not isolated.
- Re-run `load_harness.py` against a staging deployment before making capacity
  claims about production.
