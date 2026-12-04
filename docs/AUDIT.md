# NoBunk — Merged Audit Action List

> **Read this first.** This is the single prioritized action table, merged from
> `NOBUNK_ARCHITECTURE.md`, `NOBUNK_COMPLEXITY_AUDIT.md`,
> `NOBUNK_PERFORMANCE_AUDIT.md`, `NOBUNK_REPOSITORY_AUDIT.md`, and
> `NOBUNK_USER_FLOW.md` (kept in full under `docs/` for evidence).
>
> **Measurement caveat (applies to every number below): all performance figures
> are LAB-ONLY and UNAUTHENTICATED** — `curl` timing, Playwright/Chromium lab
> page loads (throttled CPU/network), and local microbenchmarks. No authenticated
> flow (dashboard, record/undo, forecast) has been measured against production;
> those rows were UNVERIFIED until the seeded-user Playwright suite runs in CI.
> Re-run every timing loop after the e2e account exists.
>
> Only action items are listed here. Background/KEEP findings stay in the source
> audits and are not repeated.

## P0 — correctness (done)

| # | Item | Status | Evidence |
|---|---|---|---|
| 1 | `GET /api/timetable/semester/{id}` 500 in prod (embedded `subjects(name)` join / PostgREST schema cache) | **Done** — two plain reads + Python-side merge, `.limit()` bounded | `backend/app/routes/timetable.py:18`, `tests/test_p0_fixes.py` |
| 2 | Prod JS hash differed from local build; no deploy marker | **Done** — authenticated `GET /api/version` + frontend `BUILD_SHA` build constant; `/api/health` stays minimal | `backend/app/main.py`, `backend/app/build_info.py`, `frontend/src/buildInfo.ts` |
| 3 | `UserPatch` silently coerced invalid target to 85 | **Done** — raises 422 (`{75,80,85}` only) | `backend/app/models/user.py`, `tests/test_p0_fixes.py` |
| 4 | Same-day double sessions share one mark | **Done (schema)** — migration `013` adds `session_index`; record key is now `(user, subject, date, session_index)`; code reads/writes it backward-compatibly (default 0 = aggregate). Per-slot UI marking remains future work. **Back up `attendance_records` before applying 013.** | `backend/migrations/013_record_session_index.sql`, `backend/app/models/attendance.py`, `backend/app/routes/attendance.py` |

## P1 — latency (done, except deploy + region which are manual)

| # | Item | Status | Evidence |
|---|---|---|---|
| 5 | Redeploy + verify SHA/timetable-200 | **Manual** — push `main`, wait for Render (401 on `/api/home` proves liveness), then build Vercel | `README.md` deployment section |
| 6 | Region check Render vs Supabase | **Manual** — compare dashboard regions; closest-region move beats all code fixes; re-run timing loops after | — |
| 7 | Collapse dashboard fan-out 4–5→1 | **Done** — `GET /api/home` (`{dashboard, today, semester, upcoming, pending_yesterday}`), 3 DB queries; old endpoints kept | `backend/app/routes/home.py`, `tests/test_p1_backend.py` |
| 8 | `dashboard._fetch_phase` duplicated `resolve_targets` | **Done** — deleted; 1 phases query per load (was 2) | `backend/app/routes/dashboard.py`, `tests/test_p1_backend.py` |
| 9 | N+1s in `attendance.py` (baseline save, overlap check, per-row UPDATE) | **Done** — existence + overlap checks batched via `in_`; per-row UPDATEs kept (different values per row) | `backend/app/routes/attendance.py`, `tests/test_p1_backend.py` |
| 10 | `expand_event_blackouts` in day loops | **Done (was already hoisted)** — one call per context load in `semester.py`; loops reuse `ctx.blackout_dates`; regression test locks it | `backend/app/services/semester.py:477`, `tests/test_p1_backend.py` |
| 11 | Render free-tier sleep | **Doc only** — cron ping `/api/health` every 10 min or paid tier | — |
| 12 | Slow reads (`holidays` 1.49s, `upcoming` 1.32s vs `semesters` 0.58s) | **Mitigated** — all shared-table reads now `.limit()`-bounded; run `EXPLAIN` if still slow after region fix | `backend/app/routes/*.py` |

## P1 — frontend (done)

| # | Item | Status | Evidence |
|---|---|---|---|
| 13 | Route-split authenticated pages (FCP 1356ms throttled) | **Done** — lazy `Dashboard/History/Timetable/Profile/Onboarding` + `<Suspense>`; split chunks in `dist/` | `frontend/src/App.tsx` |
| 14 | Immutable caching for hashed assets | **Done** — `/assets/(.*)` → `max-age=31536000, immutable`; rewrite excludes `/assets/` + `/api/` so stale chunks 404 (with `vite:preloadError` reload) | `frontend/vercel.json`, `frontend/src/main.tsx` |
| 15 | Login pending/disabled + inline error | **Done** | `frontend/src/pages/Login.tsx` |
| 16 | Timetable Retry button | **Done** — error card calls `refetch()` | `frontend/src/pages/Timetable.tsx` |
| 17 | Onboarding cohort-change refetch | **Kept as-is** — scheduled counts derive from the stored cohort server-side; no stale client cache after Back→Continue | `frontend/src/pages/Onboarding.tsx`, `/api/onboarding/scheduled-counts` |
| 18 | `lucide-react ^1.45.0` anomalous version | **Verified** — resolves via npm registry; no build/test breakage | `frontend/package.json` |

## P1 — observability (scaffolded; measurement pending CI)

| # | Item | Status | Evidence |
|---|---|---|---|
| 19 | Seeded Supabase test user + Playwright e2e | **Scaffolded** — `seed_e2e_user.py` (ref-guarded, service key never in CI), `playwright.config.ts`, `e2e/home.spec.ts`. **Not yet run in CI — authenticated numbers still UNVERIFIED.** | `backend/scripts/seed_e2e_user.py`, `frontend/e2e/` |
| 20 | Sentry both sides (free tier) | **Wired, opt-in** — backend `SENTRY_DSN`, frontend `VITE_SENTRY_DSN` (+ `npm i @sentry/react`); off by default | `backend/app/main.py`, `frontend/src/lib/sentry.ts` |
| 21 | `Server-Timing` DB-time header | **Done** — `total;dur=ms` on all responses (dominated by Supabase RTT) | `backend/app/core/http_security.py` |

## P2 — attack surface + dead code (done this pass)

| # | Item | Status | Evidence |
|---|---|---|---|
| 22 | 8 unauthenticated `select *` endpoints | **Bounded** — every shared-table read now `.limit()`ed (100–2000 by table). No frontend callers except `fetchUpcoming`; routes kept for compat. Next step after stable days: delete or auth-gate them. | `backend/app/routes/*.py` |
| 23 | Dead frontend (`design/*`, `AuthSpinner`, 4 api fns, `Event`/`UserProfile` types, `UpcomingResponse`) | **Deleted** | `git status`, `frontend/src/lib/api.ts`, `frontend/src/types/index.ts` |
| 24 | Dead CSS (`.animate-in-delay-4`; bare `.nb-card`, `.nb-badge-safe/danger` lived in deleted `design/`) | **Deleted** | `frontend/src/index.css` |
| 25 | 15 dead Pydantic models + `attendance.status()`/`resolve_target()` | **Deleted** (write-models for read-only tables, unused response models/stats, pure helpers superseded by `target.resolve_targets`); `__init__.py` pruned to live models | `backend/app/models/*`, `backend/app/services/attendance.py` |
| 26 | `gemini_*`/`google_*` settings + `.env.example` | **Deleted** (unused; auth is ES256/JWKS, math is local) | `backend/app/core/config.py`, `backend/.env.example` |
| 27 | Duplicate `LOCAL_TZ`, date parsers, `SECURITY_HEADERS` | **Unified** — `LOCAL_TZ` from `core.time`; `_parse_iso_date` delegates to `semester._safe_date`; one `SECURITY_HEADERS` in `http_security.py` | `backend/app/services/semester.py`, `backend/app/routes/attendance.py`, `backend/app/core/` |
| 28 | Per-process rate limit + semester cache | **Doc + code** — `RATE_LIMIT_REDIS_URL` required for multi-worker (fail-closed); `/api/home` added to expensive limits; cache stays 60s single-instance TTL | `backend/app/core/config.py`, `backend/app/services/semester.py` |

## P2 — repo hygiene (done)

| # | Item | Status |
|---|---|---|
| 29 | Audits at repo root, unlinked | **Done** — moved to `docs/NOBUNK_*.md`, linked from `README.md`, root copies removed |
| 30 | Stale remote branch `dhonicore-patch-1` | **Done** — deleted from origin |
| 31 | `.python-version` 3.12.10 vs docs/CI 3.14 | **Done** — pinned to 3.14; Render service must also be set to 3.14 |
| 32 | README last line | **Done** — reworded to a scope note |

## Post-deploy sequence (manual, in order)

1. Apply migration `013` (backup first), deploy backend, verify `/api/version` SHA + timetable 200 + `window.__NOBUNK_SHA__`.
2. Region check + fix; re-run timing loops for `/api/health`, `/api/semesters`, `/api/home`.
3. Run e2e vs deployed app; record authenticated numbers (replaces UNVERIFIED rows).
4. After stable days: delete old dashboard/forecast wrappers + unauthenticated `select *` routes.
