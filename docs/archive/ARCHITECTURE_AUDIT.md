> **HISTORICAL — SUPERSEDED.** Point-in-time snapshot of commit `de60e46` (2026-09-19).
> Paths, line numbers, test counts and behaviour below are stale; some statements are
> contradicted by current code. Do not use as a source of truth. The current overview is
> `README.md`; the authoritative detail is the code under `backend/` and `frontend/`.

# NoBunk V2 - Architecture Audit

> Date: 2026-09-19 | Branch: main (de60e46) | Scope: Full codebase (10 tables, 13 route modules)

---

## 1. System Establishment

### 1.1 Tech Stack
- Backend: Python 3.x, FastAPI, Supabase Python SDK, PyJWT (ES256/HS256)
- Frontend: React 19, Vite 8, TailwindCSS 4, React Router 7, Vitest + Testing Library
- Database: Supabase-hosted Postgres with RLS (production via migration 005)
- Auth: Supabase Auth (Google OAuth), JWT verification (ES256 JWKS or HS256 fallback)
- Deploy: Backend on Render, Frontend on Vercel

Evidence: VERIFIED IN CODE - backend/app/main.py:1-10, frontend/package.json

### 1.2 Entry Points
- Backend: backend/app/main.py:22 - create_app() registers 13 routers + health endpoint
- Frontend: React SPA with AuthProvider wrapping the entire app

Evidence: VERIFIED IN CODE - backend/app/main.py:22-63

### 1.3 Dev Seed Data
- Semester: 3rd Semester ISE 2026-27 (2026-09-08 to 2026-12-31)
- Subjects: 11 (DSA, DSA Lab, DDCO, Java, Java Lab, OS, Math, PM Lab, TYL L3, TYL-TT, TYL-SS)
- Test User: b0000000-0000-0000-0000-000000000001 (Section A, Batch A2)
- Lab Rotation: A1/PM, A2/DSA, A3/Java (Mon); A1/DSA, A2/Java, A3/PM (Tue); A1/Java, A2/PM, A3/DSA (Thu)

Evidence: VERIFIED BY TEST - tests/test_semester_engine.py:46-140

---

## 2. Database Ownership

### 2.1 Tables (10 total, migration 001)

| Table | RLS Policy | Scope |
|-------|-----------|-------|
| semester_config | shared_all_semester_config | Public/shared |
| users | users_select_own / _insert_own / _update_own | Per-user (auth.uid() = id) |
| subjects | shared_all_subjects | Public/shared |
| attendance_baselines | baselines_select_own / _insert / _update / _delete | Per-user (auth.uid() = user_id) |
| attendance_records | records_select_own / _insert / _update / _delete | Per-user (auth.uid() = user_id) |
| phases | shared_all_phases | Public/shared |
| timetable_entries | shared_all_timetable | Public/shared |
| timetable_overrides | shared_all_overrides | Public/shared |
| events | shared_all_events | Public/shared |
| holidays | shared_all_holidays | Public/shared |

Evidence: VERIFIED IN CODE - migrations/005_rls_production.sql:41-104

### 2.2 RLS Enforcement Path

    Frontend -> API (Bearer token) -> FastAPI get_user_db() -> Supabase PostgREST (RLS) -> Postgres

- get_user_db() at database.py:65 creates per-request Supabase client with user JWT forwarded
- Shared tables use get_db() at database.py:46 (anon key, no user context)

Evidence: VERIFIED IN CODE - database.py:65-95

### 2.3 User Provisioning
- Single provisioning point: ensure_user_exists() at users.py:164 - called by every user-scoped route
- First login creates row with defaults (section=A, batch=A2, target=85, onboarded=False)
- Email conflict: Postgres unique constraint (code 23505) returns 409 Conflict
- Same-email adoption: _adopt_visible_row() at users.py:72 merges stale identities (children re-pointed, stale row deleted)

Evidence: VERIFIED IN CODE - users.py:164-235, users.py:72-154

### 2.4 Date/Time Semantics
- All dates stored as DATE in Postgres, normalized to datetime.date via _to_date() at semester.py:78
- _date.today() for current date (server timezone = Render UTC)
- No timezone-aware datetimes in the engine; all comparisons are date-only

Evidence: VERIFIED IN CODE - semester.py:78-83, forecast.py:85,189

---

## 3. Attendance Engine Math

### 3.1 Engine Location
- File: backend/app/services/attendance.py (669 lines)
- Design: Pure functions - no DB access, no side effects, no AI
- Bridge: backend/app/services/semester.py fetches DB rows and delegates to engine

Evidence: VERIFIED IN CODE - attendance.py:1-23

### 3.2 Core Math Functions

| Function | Line | Formula |
|----------|------|---------|
| percentage() | 32 | attended/total*100, 0.0 when total=0 |
| status() | 39 | safe if >= target+10, borderline >= target, danger otherwise |
| safe_bunks() | 54 | floor((attended/target_frac) - total + 1e-9) |
| recovery_needed() | 80 | ceil((target_frac*total - attended)/(1-target_frac) - 1e-9) |
| subject_attendance() | 109 | Combines baseline + future; zero-data = safe not danger |
| overall_attendance() | 161 | sum(present)/sum(conducted) (never average of percentages) |
| resolve_target() | 189 | Phase target overrides user target; defaults to 85 |
| can_bunk_next() | 530 | P/(C+1) >= T using exact Fraction arithmetic |
| semester_forecast() | 578 | max_absences = floor(P+R - T*(C+R)), clamped [0,R] |
| overall_forecast() | 649 | Reuses semester_forecast on summed totals |

### 3.3 Exact Arithmetic Strategy
- Decision functions (can_bunk_next, semester_forecast) use fractions.Fraction for exact comparisons
- Display percentages use 1-decimal round(..., 1)
- Epsilon corrections (+/- 1e-9) in safe_bunks() and recovery_needed() prevent float off-by-one

Evidence: VERIFIED IN CODE - attendance.py:366-374, attendance.py:76,102

### 3.4 Schedule Engine

| Function | Line | Purpose |
|----------|------|---------|
| resolve_today_schedule() | 259 | Single-day: blackout > holiday > override > recurring |
| generate_schedule_range() | 447 | Full-semester schedule (THE source of truth for remaining_classes) |
| expand_event_blackouts() | 389 | Derive blackout date sets from events |
| effective_day_of_week() | 222 | Apply overrides to day-of-week |
| count_sessions_by_subject() | 516 | Count sessions per subject from generated schedule |

Evidence: VERIFIED IN CODE - attendance.py:440-444 (THE single source of truth)

### 3.5 Blackout Categories
- BLACKOUT_CATEGORIES = {"iat", "exam", "exhibition"} - suppress classes
- NON_BLACKOUT_CATEGORIES = {"parents_meet", "general"} - informational only
- IAT events: inclusive range from row date to End date parsed from notes
- Exhibition/Exam: black out single date
- Orientation/parents_meet/general: never suppress classes

Evidence: VERIFIED IN CODE - attendance.py:383-386, attendance.py:389-437

---

## 4. Timetable/Calendar Engine

### 4.1 Recurring Schedule
- Table: timetable_entries (section, batch, day_of_week, subject_id, start_time, end_time, room, is_lab)
- Batch Isolation: lab entries batch-specific; theory entries shared (batch=NULL)
- 2-hour lab block = ONE attendance session (never two)

Evidence: VERIFIED IN CODE - attendance.py:276-278
Evidence: VERIFIED BY TEST - test_semester_engine.py:230-239

### 4.2 Override System
- Table: timetable_overrides (override_date, override_type, target_day_of_week)
- Types: replace_day, off, custom
- Priority: blackout > holiday > off > replace_day > recurring

Evidence: VERIFIED IN CODE - attendance.py:259-322

### 4.3 Date Resolution Flow

    target_date -> blackout -> holiday -> effective_day_of_week -> filter by section/batch/dow

Evidence: VERIFIED IN CODE - attendance.py:300-362

### 4.4 Lab Batch Resolution
Each batch gets a different lab on same time slot. Mon 08:00-10:00: A1=PM Lab, A2=DSA Lab, A3=Java Lab.

Evidence: VERIFIED BY TEST - test_semester_engine.py:381-402

---

## 5. End-to-End Workflows

### 5.1 First-Time User Login
1. User signs in via Google OAuth -> Supabase Auth
2. AuthProvider (auth.tsx:89) fires onAuthStateChange(INITIAL_SESSION)
3. fetchProfileWithToken() (auth.tsx:53) calls GET /api/users/me
4. Backend ensure_user_exists() (users.py:164) creates user row (onboarded=False, semester_id=latest)
5. Frontend receives profile, sets status=authenticated
6. ProtectedRoute checks user.onboarded -> false -> redirects to /onboarding
7. Onboarding collects section/batch/baselines -> patchUser({onboarded: true})
8. User lands on /dashboard

Evidence: VERIFIED IN CODE - auth.tsx:89-207, users.py:164-235
Evidence: VERIFIED BY TEST - onboardedRedirect.test.tsx:63-106

### 5.2 Attendance Recording
1. TodayForecastResponse shows classes with can_bunk_today verdicts
2. User taps Present/Absent -> handleRecord() (Dashboard.tsx:133)
3. Calls POST /api/attendance/record with {subject_id, date, status}
4. Backend validates: user, subject, scheduled for section/batch, not holiday/off
5. Upserts attendance_records by (user_id, subject_id, date)
6. Frontend invalidates caches, refetches dashboard + today

Evidence: VERIFIED IN CODE - Dashboard.tsx:133-151, attendance.py:246-303

### 5.3 Dashboard Data Flow
1. GET /api/dashboard -> dashboard.py:18
2. ensure_user_exists() -> provisioning
3. load_semester_context() -> cached SemesterContext (entries, holidays, overrides, events, subjects)
4. Fetch phase + baselines + records in parallel (3 threads)
5. Per subject: subject_attendance(baseline + future) via engine
6. overall_attendance(subjects) -> sum of ratios
7. Returns: overall stats + per-subject stats + phase info

Evidence: VERIFIED IN CODE - dashboard.py:18-162

### 5.4 Forecast Data Flow

GET /api/forecast/today (forecast.py:167):
  resolve_today_schedule() -> load_attendance_totals_and_today_status() -> can_bunk_next() per class

GET /api/forecast/semester (forecast.py:61):
  remaining_counts() -> semester_forecast() per subject -> overall_forecast()

Evidence: VERIFIED IN CODE - forecast.py:61-322

### 5.5 Upcoming Schedule (Batched)
1. GET /api/forecast/upcoming?days=7 -> forecast.py:257
2. Loads semester context ONCE, resolves each day from same context
3. Returns array of daily forecasts (replaces N x /api/forecast/today?target_date=X)

Evidence: VERIFIED IN CODE - forecast.py:257-322

---

## 6. API Contracts

### 6.1 Route Groups (13 routers)

| Router | Prefix | Auth Required | Uses get_user_db |
|--------|--------|---------------|------------------|
| users | /api/users | Yes | Yes |
| subjects | /api/subjects | No | No (uses get_db) |
| attendance | /api/attendance | Yes | Yes |
| dashboard | /api/dashboard | Yes | Yes |
| forecast | /api/forecast | Yes | Yes |
| semesters | /api/semesters | No | No |
| phases | /api/phases | No | No |
| timetable | /api/timetable | Mixed | Mixed |
| overrides | /api/overrides | No | No |
| events | /api/events | No | No |
| holidays | /api/holidays | No | No |
| onboarding | /api/onboarding | Yes | Yes |
| upcoming | /api/upcoming | No | No |

### 6.2 Key Endpoints

| Method | Path | Purpose |
|--------|------|---------|
| GET | /api/dashboard | Per-subject + overall attendance stats |
| GET | /api/forecast/today | Today's classes with can-bunk verdicts |
| GET | /api/forecast/semester | Full-semester forecast per subject + overall |
| GET | /api/forecast/upcoming | Batched N-day upcoming schedule |
| GET | /api/timetable/week | Weekly timetable (recurring, batch-resolved) |
| GET | /api/timetable/today | Single-day resolved schedule |
| POST | /api/attendance/record | Mark attendance (upserts by user+subject+date) |
| POST | /api/attendance/baseline | Set baseline (validates <= scheduled count) |
| GET | /api/users/me | Get user profile (provisions on first call) |
| PATCH | /api/users/me | Update user settings |
| GET | /api/onboarding/scheduled-counts | Per-subject scheduled class count |

### 6.3 Attendance Recording Validation
POST /api/attendance/record validates in order:
1. User exists (provisions if needed)
2. Subject exists in user's semester
3. Date has a scheduled class for user's section/batch (via timetable engine)
4. Date is not a holiday or off-day

Evidence: VERIFIED IN CODE - attendance.py:246-303

### 6.4 Baseline Validation
POST /api/attendance/baseline validates conducted <= scheduled_count per subject (uses generate_schedule_range via past_counts).

Evidence: VERIFIED IN CODE - attendance.py:167-226

---

## 7. Frontend State & Caching

### 7.1 Auth State
- AuthProvider (auth.tsx:89) manages auth via React context
- onAuthStateChange(INITIAL_SESSION) fires once on load
- profileFetched ref prevents duplicate /api/users/me calls
- signingOut ref prevents auth state changes during logout
- ConflictError (409) surfaces AccountIssue screen, never silently drops into onboarding

Evidence: VERIFIED IN CODE - auth.tsx:89-213
Evidence: VERIFIED BY TEST - accountConflict.test.tsx:65-111

### 7.2 API Cache (useCachedQuery)
- Module-level Map<string, CacheEntry> with 30s TTL (STALE_MS = 30_000)
- Request deduplication via inflight Map (same key = same Promise)
- invalidateCache(key) deletes entry for immediate refetch
- Dashboard invalidates: dashboard, today-forecast, semester-forecast, upcoming-forecast

Evidence: VERIFIED IN CODE - useCachedQuery.ts:1-101

### 7.3 API Client
- apiFetch() at api.ts:37 adds Authorization header from getAccessToken()
- API_BASE: empty string in dev (Vite proxy), https://nobunk-v2.onrender.com in prod
- Backend->Frontend type mapping in mapSubjectSubject() (api.ts:62-74)

Evidence: VERIFIED IN CODE - api.ts:26-52, api.ts:62-74

### 7.4 Target Change Flow
1. User taps 75/80/85% button -> handleTargetChange() (Dashboard.tsx:109)
2. Sets pendingTarget for optimistic UI
3. Calls patchUser({attendance_target: target})
4. Updates AuthProvider user state
5. Invalidates all 4 cache keys + refetches all queries
6. useEffect clears pendingTarget once dash.target matches

Evidence: VERIFIED IN CODE - Dashboard.tsx:92-131

---

## 8. Date/Time Semantics

### 8.1 Backend
- All dates are date-only (Postgres DATE, Python datetime.date)
- _date.today() uses server timezone (Render = UTC)
- No timezone conversions anywhere in the engine
- IAT date ranges: start = row date, end = parsed from notes "End date: YYYY-MM-DD"

Evidence: VERIFIED IN CODE - attendance.py:298-303, semester.py:78-83

### 8.2 Frontend
- Dates passed as ISO strings (YYYY-MM-DD)
- No Date objects constructed in the frontend (all backend-computed)

Evidence: VERIFIED IN CODE - api.ts, types/index.ts

---

## 9. Deployment

### 9.1 Backend (Render)
- Render auto-injects RENDER_GIT_COMMIT for health endpoint (main.py:57)
- CORS configured via settings.cors_origin_list (main.py:31-37)
- Single Render instance (semester.py:39 comment: safe default for a single Render instance)

Evidence: VERIFIED IN CODE - main.py:57, semester.py:39

### 9.2 Frontend (Vercel)
- vercel.json present for SPA rewrite rules
- API_BASE set to backend Render URL in prod, empty string in dev

Evidence: VERIFIED IN CODE - api.ts:26

---

## 10. Test Coverage

### 10.1 Backend Tests (11 files)

| Test File | Type | What it Tests |
|-----------|------|---------------|
| test_semester_engine.py | Unit + API | Engine math, schedule resolution, overrides, blackouts, lab batches, API contracts (661 lines) |
| test_dashboard.py | Unit + Live | Engine offline tests + live Supabase dashboard test (224 lines) |
| test_attendance_record.py | Unit | Attendance recording logic |
| test_phases_and_timetable.py | Unit | Phase + timetable logic |
| test_health.py | Unit | Health endpoint |
| test_onboarding.py | Unit | Onboarding flow |
| test_auth.py | Unit | JWT auth verification |
| test_user_provisioning.py | Unit | User provisioning edge cases |
| test_rls.py | Unit | RLS policy tests |
| test_rls_policies.py | Unit | RLS policy tests |
| test_can_bunk.py | Unit | can_bunk_next function |

Evidence: VERIFIED IN CODE - tests/ directory

### 10.2 Frontend Tests (4 files)

| Test File | What it Tests |
|-----------|---------------|
| canBunk.test.tsx | Backend-driven canBunk verdict rendering (171 lines) |
| accountConflict.test.tsx | 409 conflict -> AccountIssue screen (112 lines) |
| onboardedRedirect.test.tsx | onboarded routing regression (106 lines) |
| timetable.test.tsx | Weekly timetable + upcoming schedule rendering (206 lines) |

Evidence: VERIFIED IN CODE - frontend/src/__tests__/ directory

### 10.3 Test Strategy
- Backend: Offline unit tests (no DB) + in-memory fake DB for API contract tests
- Frontend: Vitest + React Testing Library with mocked Supabase and API
- No integration/E2E tests found

---

## 11. Known Bugs & Issues

### 11.1 Dashboard overallPercentage display
- frontend Dashboard.tsx:209 uses dash.overallPercentage but the backend returns overall_percentage
- api.ts mapSubjectSubject() maps correctly, but fetchDashboard() returns overallPercentage
- This is handled by the mapping layer in api.ts:114-134 so it works at runtime

Evidence: INFERRED FROM CODE - api.ts:114-134, Dashboard.tsx:209

### 11.2 Orientation not in BLACKOUT_CATEGORIES
- Orientation event (2026-09-18) is NOT in BLACKOUT_CATEGORIES
- Commit de60e46 explicitly removed orientation from blackout categories
- Orientation is informational only (displayed in Upcoming, does not suppress classes)

Evidence: VERIFIED IN CODE - attendance.py:383, test_semester_engine.py:354-359

### 11.3 Attendance recording double-fetch
- attendance.py:65-161 _validate_scheduled() fetches holidays, overrides, and timetable entries independently
- These are also loaded by load_semester_context() in the calling route
- Not a bug, but redundant DB queries on the recording path

Evidence: VERIFIED IN CODE - attendance.py:65-161, attendance.py:14-15

### 11.4 Batch=None filter in resolve_today_schedule
- attendance.py:337-343: when batch=None is requested, batch-specific entries are skipped
- When batch is provided, both batch=NULL (theory) and batch-matching entries are included
- This is correct behavior but could confuse readers

Evidence: VERIFIED IN CODE - attendance.py:336-343

---

## 12. Architecture Summary

### Single Source of Truth
The attendance engine (attendance.py) is THE authoritative source for:
- Which sessions exist on which dates (generate_schedule_range)
- How many sessions remain per subject (remaining_counts)
- Whether a student can bunk next class (can_bunk_next)
- How many bunks are left in the semester (semester_forecast)

### Data Flow
    DB (baselines + records) -> semester.py (fetch + normalize) -> attendance.py (pure math) -> routes (shape response) -> Frontend (display)

### Key Invariants
1. Overall attendance = sum(present)/sum(conducted) NEVER average of percentages
2. 2-hour lab = 1 attendance session (never 2)
3. Zero-data (0/0) = safe (never danger, never NaN)
4. All threshold decisions use exact Fraction arithmetic
5. Remaining classes come from generate_schedule_range (never weekday approximations)
6. Every user-scoped route calls ensure_user_exists() for provisioning
7. Backend owns all math; frontend is pure display
