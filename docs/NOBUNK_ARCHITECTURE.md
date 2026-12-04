# NoBunk V2 — System Architecture & Data Flow Audit

> Source of truth: repository code as of Dec 2026. Every claim below cites the file and function that implements it. Nothing is inferred from docs alone.

> **Dec 2026 production verification (read-only audit):** the architecture above was re-checked against the live deployments (`https://nobunk.vercel.app`, `https://nobunk-v2.onrender.com`). Edge serving, the SPA rewrite, the `Bearer`-JWT → per-request-Supabase-client → RLS chain, and the 60 s `SemesterContext` cache all behave as described. One live defect was found: `GET /api/timetable/semester/{id}` returns HTTP 500 (see `NOBUNK_PERFORMANCE_AUDIT.md` §2.3). Warmed median API latency is 0.3–0.6 s per call, dominated by Render → Supabase round trips, not engine math (µs-scale). Full measurements: `NOBUNK_PERFORMANCE_AUDIT.md`.

**What NoBunk is, in one sentence:** a timetable-aware attendance calculator for CMRIT ISE students that answers *"can I skip the next class and stay above my target?"* It does not track attendance with raw percentages alone — it combines the semester timetable (recurring entries + holidays + overrides + exam blackouts) with each student's own baseline + daily marks, and computes exact skip/recovery budgets.

**Scope note:** this build is hardcoded for one college/department (single semester, sections A/A1–A3, Asia/Kolkata timezone, targets 75/80/85). See §6 for what is implemented vs. assumed.

---

## 1. System Architecture

### 1.1 Components

| Layer | Technology | Lives in | Purpose |
|---|---|---|---|
| Web app (SPA) | React 19 + TypeScript + Vite 8 + Tailwind 4 + React Router 7 | `frontend/src/` | All screens, caching, optimistic UI. **Zero attendance math** — comment in `frontend/src/lib/api.ts:1-6` states "No attendance math in TypeScript — the backend owns all calculations." |
| API | Python 3.14, FastAPI, Pydantic v2, supabase-py, PyJWT (ES256/JWKS), optional Redis | `backend/app/` | Auth check, fetch rows, delegate math to pure engine, shape responses |
| Database + auth | Supabase Postgres + PostgREST + Row-Level Security (RLS); Supabase Auth (Google OAuth, PKCE) | Supabase project (migrations in `backend/migrations/`) | Stores all rows; enforces per-user isolation via RLS; issues JWTs |
| Deployment | Backend on Render, frontend on Vercel | No in-repo render config; `frontend/vercel.json`, `frontend/vite.config.ts` | Render runs `uvicorn app.main:app`; Vercel serves SPA + SPA rewrite + security headers |
| CI | GitHub Actions | `.github/workflows/security.yml` | Secret scan, backend tests, migration check, RLS preflight, frontend test/lint/build |

Major dependencies and why they exist:

- Backend (`backend/requirements.txt`): `fastapi` + `starlette` + `uvicorn` (HTTP server), `pydantic` + `pydantic-settings` (request validation in `backend/app/models/`, env config in `backend/app/core/config.py`), `supabase` + `httpx` (DB client; `httpx` also used for JWKS fetch timeouts and parallel fan-out in `backend/app/services/semester.py`), `PyJWT` + `cryptography` (ES256 signature verification in `backend/app/core/auth.py`), `redis` (optional shared rate-limit backend in `backend/app/core/ratelimit.py`).
- Frontend (`frontend/package.json`): `react-router-dom` (route table in `frontend/src/App.tsx`), `@supabase/supabase-js` (OAuth + session in `frontend/src/lib/supabase.ts`, `frontend/src/lib/auth.tsx`), `lucide-react` (icons), `@fontsource/*` (fonts), Tailwind + Vite plugin (styling/build), `vitest` + Testing Library + `jsdom` (tests), `oxlint` (lint).

### 1.2 How components talk to each other

```
Browser (React SPA, Vercel)
  │  1. Google OAuth (PKCE) via @supabase/supabase-js
  ▼
Supabase Auth ──issues ES256 JWT──▶ SPA stores session in memory (frontend/src/lib/auth.tsx)
  │  2. SPA calls API with `Authorization: Bearer <JWT>`
  ▼
FastAPI (Render, backend/app/main.py)
  │  3. Verify JWT via JWKS (backend/app/core/auth.py)
  │  4. Build per-request Supabase client forwarding that SAME JWT (backend/app/core/database.py:get_user_db)
  ▼
Supabase PostgREST + Postgres + RLS
  │  5. RLS evaluates auth.uid() = row owner → returns only own rows
  ▼
FastAPI pure engine (backend/app/services/attendance.py) computes → JSON → SPA renders + caches
```

Key detail: there are **two Supabase clients** in `backend/app/core/database.py`:

- `get_db()` — singleton with the anon/publishable key. Used only for shared read-only tables (`GET /api/timetable/semester/{id}` in `backend/app/routes/timetable.py:18-32` is the one unauthenticated route).
- `get_user_db()` — new client per request carrying the user's JWT in the `Authorization` header. Used by every user-scoped route. This is what makes RLS work: PostgREST sees the user's identity, so `auth.uid()` in policies equals the JWT `sub`.

Frontend ↔ backend contract: `frontend/src/lib/api.ts:apiFetch()` attaches the token from `getAccessToken()` (`frontend/src/lib/auth.tsx:50-54`), never reads error bodies (maps HTTP status to generic copy, `api.ts:31-49`), and maps backend snake_case to camelCase (`api.ts:mapSubjectSubject`).

Dev vs prod wiring: locally Vite proxies `/api → localhost:8000` (`frontend/vite.config.ts:55-60`); in production `VITE_API_BASE=https://nobunk-v2.onrender.com` (`frontend/src/lib/api.ts:26`). CORS allowlist is exact origins, wildcards rejected (`backend/app/core/config.py:56-81`).

### 1.3 Architecture diagram

```mermaid
flowchart TB
    U[Student browser] -->|Google OAuth PKCE| SA[Supabase Auth]
    SA -->|ES256 JWT| SPA[React SPA<br/>frontend/src<br/>Vercel]
    SPA -->|Bearer JWT<br/>fetch dashboard/forecast/attendance| API[FastAPI<br/>backend/app/main.py<br/>Render]
    API -->|verify ES256 via JWKS| JWKS[Supabase JWKS<br/>/auth/v1/.well-known/jwks.json]
    API -->|forward same JWT<br/>per-request client| PG[(Supabase Postgres + RLS)]
    API -->|pure math, no DB| ENG[attendance engine<br/>services/attendance.py<br/>Fractions only]
    PG -->|rows: baselines records users| API
    API -->|JSON verdicts| SPA
    SPA -->|5-min identity-scoped cache| CACHE[useCachedQuery<br/>lib/useCachedQuery.ts]
```

---

## 2. Data Flow

### 2.1 Trace: tapping "Present" on a dashboard card

1. **Tap.** `TodayClassCard` → `Dashboard.handleRecord()` (`frontend/src/components/dashboard/Dashboard.tsx:297-348`) sets optimistic local state immediately (`setLocalRecords`), shows "Saving…", disables that card's buttons.
2. **HTTP.** `recordAttendance(subjectId, date, "present")` → `POST /api/attendance/record {subject_id, date, status}` with `Authorization: Bearer <JWT>` (`frontend/src/lib/api.ts:216-230`).
3. **Middleware.** `RateLimitMiddleware` → CORS → `get_current_user_id` verifies the JWT (see §2.2) → `get_user_db` builds a user-scoped Supabase client.
4. **Route validation** (`backend/app/routes/attendance.py:343-448 `mark_record`): provision user (`ensure_user_exists`), load cached `SemesterContext`, `_validate_subject_from_ctx`, `_validate_scheduled_from_ctx` (rejects future dates, out-of-semester dates, holidays, off-days, unscheduled subjects — all from the **same engine** that produces forecasts, so a class the engine says doesn't exist can never be recorded), `_check_baseline_overlap` (rejects dates already covered by the baseline), then upsert on `(user_id, subject_id, date)` with `session_count` = number of sessions that day (1 normally, 2 for Friday double-Java).
5. **DB write.** Insert/update goes through PostgREST; RLS `records_insert_own` / `records_update_own` (`migrations/012_hardening.sql:174-177`) requires `auth.uid() = user_id`; trigger `trg_records_subject_semester` rejects cross-semester subjects.
6. **Response + refresh.** API returns the row; frontend plays confirm tick, invalidates `dashboard`, `today-forecast`, `semester-forecast`, `upcoming-forecast`, `user-profile` caches and refetches all four (`Dashboard.tsx:318-326`). On failure it deletes the optimistic key (revert to server state) and shows "Couldn't save attendance. Try again."

Undo is symmetric: `handleUndo` → `DELETE /api/attendance/record?subject_id=&date=` → `delete_record` (`attendance.py:560-617`), idempotent (`deleted: false` when nothing existed so retries are safe).

### 2.2 Authentication, JWT validation, RLS

- **Login (frontend):** `Login.tsx` → `auth.login()` → `supabase.auth.signInWithOAuth({provider:"google"})` (`frontend/src/lib/auth.tsx:195-201`). PKCE flow; redirect back to app origin.
- **Bootstrap:** `AuthProvider` subscribes to `onAuthStateChange` (`auth.tsx:111-190`). On session it stores `currentAccessToken` in a module variable, calls `setCacheIdentity(userId)` (scopes the query cache to that identity), then `GET /api/users/me` via `fetchProfileWithToken`. 404 → placeholder profile (first login); 409 → `ConflictError` → `/account-issue` screen. 401 → unauthenticated.
- **JWT validation (backend, `backend/app/core/auth.py`):**
  - `get_current_user_id()` extracts `Bearer` token, reuses already-verified `request.state.auth_claims` when present (rate-limit middleware verifies first), else calls `_decode_token()`.
  - `_decode_token()` pins algorithm to **ES256 only** (`_ALLOWED_ALG="ES256"`), requires `kid`, fetches the matching public key from `{SUPABASE_URL}/auth/v1/.well-known/jwks.json` with 5s timeout and key cache, then `jwt.decode` with `issuer={SUPABASE_URL}/auth/v1`, `audience="authenticated"`, 10s clock-skew leeway, requiring `sub`+`exp`. **No HS256/shared-secret path exists** — a token with any other `alg` is rejected. All failures → 401 with generic detail; real cause is logged server-side.
- **RLS (database):** authoritative state is `backend/migrations/012_hardening.sql` (re-asserts everything):
  - User tables (`users`, `attendance_records`, `attendance_baselines`): `SELECT/INSERT/UPDATE/DELETE ... USING/WITH CHECK (auth.uid() = id / user_id)`. `FORCE ROW LEVEL SECURITY` so even the table owner can't bypass; `REVOKE TRUNCATE ... FROM anon, authenticated` (TRUNCATE ignores RLS); client `semester_id` changes blocked by trigger `prevent_client_semester_change`; cross-semester subject rows blocked by `assert_subject_matches_user_semester` (covers direct PostgREST writes that skip API validation).
  - Shared tables (`semester_config`, `subjects`, `phases`, `timetable_entries`, `timetable_overrides`, `events`, `holidays`): `SELECT ... TO anon, authenticated USING (true)`, plus `REVOKE INSERT/UPDATE/DELETE` — read-only from the public key. Writes happen only via SQL editor / service role.
- **Provisioning:** `ensure_user_exists()` (`backend/app/routes/users.py:79-136`) is called by every user-scoped route: SELECT own row → if missing, INSERT `(_provision_defaults`: email from verified claims, name from metadata, section A / batch A2, target 85, `semester_id` = latest semester). Same-email-different-id INSERT hits `users_email_key` unique violation → 409 (never adopted; manual merge runbook in `backend/docs/MANUAL_merge_stale_user.md`).

### 2.3 Attendance calculations, forecasting, skip recommendations

All math lives in one pure module: `backend/app/services/attendance.py` (module docstring: "No AI, no side effects, no database access"). Routes fetch rows and call it; the frontend performs no math. Display percentages are 1-decimal; **all decisions use exact `Fraction` arithmetic** (`target_fraction()`, `attendance.py:428-430`).

Primitives (per subject, `present P`, `conducted C`, target `T`):

| Function | Formula | Meaning |
|---|---|---|
| `percentage(P,C)` (`:32`) | `round(P/C*100,1)`, 0.0 when C=0 | Display only |
| `status_from_fraction` (`:55`) | exact `P/C ≥ T+10 → safe`, `≥ T → borderline`, else `danger`; C=0 → safe | Eligibility (uses phase floor, never display rounding) |
| `safe_bunks` (`:67`) | `floor(P/(T/100) − C)` (+1e-9 epsilon) | "How many more can I miss and stay ≥ T" |
| `recovery_needed` (`:93`) | `ceil((T/100·C − P)/(1 − T/100))`, 0 when already ≥ T (exact compare) | "How many in a row must I attend" |
| `subject_attendance` (`:125`) | totals = baseline + post-cutoff records; status from floor target, `can_bunk`/`needs` from planning target | Single-subject rollup |
| `overall_attendance` (`:195`) | `ΣP/ΣC` (**not** average of percentages); `total_bunks_left = Σ can_bunk`; `danger_count` = # danger subjects | Header numbers |
| `can_bunk_next` (`:586`) | after-skip fraction `P/(C+1)` vs T, exact | "Can I bunk the NEXT class?" + reason string |
| `semester_forecast` (`:634`) | R = remaining sessions; `best=(P+R)/(C+R)`, `worst=P/(C+R)`, `max_future_absences=floor(P+R−T(C+R))` clamped `[0,R]`, `required=ceil(T(C+R)−P)` floored at 0, `attainable = required ≤ R` | "How much buffer do I have left?" |

Two-target system (the most misunderstood part — implemented in `backend/app/services/target.py:30-52 `resolve_targets` + call sites in `dashboard.py:129-131`, `forecast.py:63-65`):

- `status_target` (floor) = active phase's `target_pct` when today falls in a phase row, else the user's target. Drives **eligibility only**: `status`, `danger_count`, hero color.
- `planning_target` (goal) = the user's stored `attendance_target` (default 85). Drives **planning numbers**: `can_bunk`, `needs`, `max_future_absences`, bunk verdicts.
- Frontend shows both when they differ: `"{Phase} requires {floor}% · Your goal: {goal}%"` (`Dashboard.tsx:526-530`).

Schedule engine (the single source of truth for "which sessions exist"): `resolve_today_schedule()` (`attendance.py:300-419`) with priority **blackout → holiday → off-override → replace_day → recurring entries → cancel_subject filter**, plus section/batch filtering (batch `None` rows apply to all; requesting `batch=None` skips batch-specific rows). `generate_schedule_range()` (`:503-569`) iterates every date in `[start,end]` through that resolver — every `remaining_classes`, `past_counts`, `scheduled-counts`, and next-class lookup derives from it, never from weekday×count approximations. Labs = one row = one session (`session_count` weight handles the one UI-row → N-sessions case). Blackouts derive from `events` in exactly one place: `expand_event_blackouts()` (`:445-493`) — categories `iat` (range via `End date:` in notes), `exam`, `exhibition` suppress classes; `orientation`/`parents_meet`/`general` never do.

Composition invariant (both sides obey it): **a record counts toward totals only when `record.date > baseline.as_of_date` for its own subject** (`semester.py:164-227 `baseline_cutoffs` + `count_records_after_cutoffs`; totals assembled in `compose_totals`). The cutoff is per-subject; subjects without baselines count all records; cancelled records never count; `session_count` weights multi-session days. The write path enforces the mirror rule (`_check_baseline_overlap`, `attendance.py:139-208`).

### 2.4 Where business logic lives — and why

- `services/attendance.py` — **decisions** (thresholds, verdicts, schedule resolution). Pure → unit-testable without a DB, deterministic, no float-noise verdict flips.
- `services/semester.py` — **bridge** (fetch + normalize + cache + compose totals). `SemesterContext` dataclass + `load_semester_context()` (TTL 60s process cache, thundering-herd guard, 5 parallel reads over a shared 8-worker pool). Routes must use it instead of hand-rolled loops.
- `services/target.py` — **target resolution** (phase floor vs user goal, single-query `resolve_targets`).
- `routes/*.py` — **thin orchestration**: auth → provision → load context → validate → call engine → shape JSON. No formulas.
- `frontend` — **presentation + cache + optimism only**. Joins forecast verdicts with subject names (`joinTodayClasses`), groups multi-session days into one markable row (`History.tsx:50-72 groupSessions`), never recomputes percentages.

---

## 3. API Endpoints and responsibilities

All routes registered in `backend/app/main.py:72-84`. Auth = `get_current_user_id` + `get_user_db` unless noted.

| Method + path | Handler | Responsibility |
|---|---|---|
| `GET /api/health` | `main.py:86-90` | Liveness; deliberately minimal body |
| `GET /api/users/me` | `routes/users.py:139-146` | Provision-on-first-login; return whitelisted profile (`USER_COLUMNS`) |
| `PATCH /api/users/me` | `routes/users.py:149-181` | Update name/section/batch/target; **cannot** set `onboarded` (filtered) or `semester_id` (DB trigger blocks) |
| `POST /api/onboarding/cohort` | `routes/onboarding.py:16-85` | Validate section/batch against timetable entries, persist cohort **before** counts are calculated |
| `GET /api/onboarding/scheduled-counts` | `routes/onboarding.py:88-169` | Per-subject scheduled counts from semester start → baseline cutoff, for the **stored** cohort |
| `POST /api/attendance/baseline` | `routes/attendance.py:214-322` | Validate `conducted ≤ scheduled`, refuse cutoff moves that would orphan records, upsert baselines with `as_of_date` = last class day before today, set `onboarded=True` only on success |
| `GET /api/attendance/baseline` | `routes/attendance.py:325-337` | List own baselines |
| `POST /api/attendance/record` | `routes/attendance.py:343-448` | Validated upsert of one `(subject, date)` mark; computes `session_count` |
| `POST /api/attendance/record/bulk` | `routes/attendance.py:451-557` | Same validation per row, one batched write path (used by History backfill) |
| `DELETE /api/attendance/record` | `routes/attendance.py:560-617` | Idempotent undo; lighter validation (no schedule check so undo survives timetable edits) |
| `GET /api/attendance/records` | `routes/attendance.py:620-634` | Own records, optional subject filter |
| `GET /api/attendance/records/today` | `routes/attendance.py:637-658` | Own records for one date |
| `GET /api/dashboard` | `routes/dashboard.py:22-181` | Header + per-subject stats + phase; parallel phase/baselines/records fetch |
| `GET /api/forecast/semester` | `routes/forecast.py:37-156` | Per-subject + overall semester forecast + next class per subject |
| `GET /api/forecast/today` | `routes/forecast.py:159-253` | Today's classes with per-class bunk verdicts + recorded status |
| `GET /api/forecast/upcoming` | `routes/forecast.py:256-329` | Next N days (default 7, max 14) of resolved classes — batched, no per-day queries |
| `GET /api/timetable/today` | `routes/timetable.py:35-106` | Resolved schedule for a date (dashboard's schedule half) |
| `GET /api/timetable/week` | `routes/timetable.py:109-178` | Current Mon–Sun resolved week for own cohort |
| `GET /api/timetable/semester/{id}` | `routes/timetable.py:18-32` | Raw entries (public-key read; the only route using `get_db`) |
| `GET /api/subjects/semester/{id}` | `routes/subjects.py` | Subject list for a semester |
| `GET /api/semesters`, `GET /api/semesters/{id}` | `routes/semesters.py` | Semester config reads |
| `GET /api/phases/semester/{id}` | `routes/phases.py` | Phase rows |
| `GET /api/overrides/semester/{id}` | `routes/overrides.py` | Override rows |
| `GET /api/events/semester/{id}` | `routes/events.py` | Event rows |
| `GET /api/holidays/semester/{id}` | `routes/holidays.py` | Holiday rows |
| `GET /api/upcoming/{semester_id}` | `routes/upcoming.py` | Informational upcoming events list (display only) |

---

## 4. Database schema and relationships

Authoritative DDL: `backend/migrations/001_initial_schema.sql`; hardening in `006–012`. Diagram of tables that matter:

```mermaid
erDiagram
    semester_config ||--o{ subjects : has
    semester_config ||--o{ phases : has
    semester_config ||--o{ timetable_entries : has
    semester_config ||--o{ timetable_overrides : has
    semester_config ||--o{ events : has
    semester_config ||--o{ holidays : has
    semester_config ||--o{ users : enrolls
    users ||--o{ attendance_baselines : has
    users ||--o{ attendance_records : has
    subjects ||--o{ timetable_entries : scheduled_as
    subjects ||--o{ attendance_baselines : baseline_for
    subjects ||--o{ attendance_records : recorded_for
    subjects ||--o{ timetable_overrides : cancellable
```

| Table | Key columns | Relationships / constraints |
|---|---|---|
| `semester_config` | `id, name, start_date, end_date` | Root; every shared row carries `semester_id ON DELETE CASCADE` |
| `users` | `id (= auth.uid()), email UNIQUE, name, section, batch, attendance_target, onboarded, semester_id → semester_config` | One row per login identity; `semester_id` client-immutable (trigger) |
| `subjects` | `id, semester_id, name, code, is_lab` | `UNIQUE(semester_id, name)` |
| `attendance_baselines` | `user_id, subject_id, conducted, present, as_of_date` | `UNIQUE(user_id, subject_id)`; `present ≤ conducted`; per-subject coverage cutoff |
| `attendance_records` | `user_id, subject_id, date, status(present/absent/cancelled), session_count` | `UNIQUE(user_id, subject_id, date)`; `session_count BETWEEN 1 AND 4` (`012`); indexes on `(user)`, `(user, subject)`, `(date)` |
| `phases` | `semester_id, name, start_date, end_date, target_pct, is_active` | Date-range lookup (by date, not `is_active` flag) |
| `timetable_entries` | `semester_id, section, batch NULLABLE, day_of_week 0-6, subject_id, start/end_time, room, is_lab` | Recurring schedule; index on `(semester_id, section, day_of_week)` |
| `timetable_overrides` | `semester_id, override_date, override_type(replace_day/custom/off/cancel_subject), target_day_of_week, subject_id NULLABLE` | Per-date exceptions |
| `events` | `semester_id, title, date, category, notes` | `iat/exam/exhibition` → blackouts; others informational |
| `holidays` | `semester_id, date, name` | `UNIQUE(semester_id, date)`; full-day suppression |

Migration order that matters (`backend/README.md:18-39`): `001` schema → `005` production RLS → `006/007/008` baseline `as_of_date` (+ backfill script `services/baseline_backfill.py`) → `009` shared-tables read-only → `010` `session_count` column → `011` drop legacy permissive policies → `012` authoritative hardening (TRUNCATE revoke, FORCE RLS, session bounds, semester guards). `000/002/003/004` are quarantined dev/destructive scripts that refuse to run without explicit opt-in.

---

## 5. Engineering analysis

### 5.1 Security boundaries (what's strong)

- JWT is ES256/JWKS-only with issuer/audience/expiry checks; fail-closed 401s; no secret in the API process that could mint tokens (`core/auth.py`, `core/config.py` — `SUPABASE_SERVICE_ROLE_KEY` is declared but never read by the app).
- Every user row access is doubly scoped: API query filter `.eq("user_id", user_id)` **and** RLS `auth.uid() = user_id` (`core/database.py:67-97`, `012_hardening.sql:164-191`). Shared tables are SELECT-only + TRUNCATE-revoked.
- Secrets discipline: generic frontend error copy (`api.ts:31-49`), no raw HTML sinks, minimal health endpoint, CSP/HSTS/referrer headers (`vercel.json`, `core/http_security.py`), CORS origin allowlist with wildcard rejection, 64 KiB body cap (`config.py:49`), per-minute + per-user rate limits with Redis option (`core/ratelimit.py`, warning in `main.py:31-44` about single-process mode).
- Cross-identity safety: same-email conflict → 409, never auto-adopt (`users.py:24-37,119-125`); frontend identity-scoped cache + epoch reset on identity change (`useCachedQuery.ts:26-68,136-145`; `auth.tsx:119-136`).

### 5.2 Weaknesses, bottlenecks, unnecessary complexity

1. **Single-semester, single-college hardcoding.** `_latest_semester_id()` assigns every new user to the newest semester (`users.py:40-52`); defaults are section A / batch A2 (`users.py:60-69`); UI offers only Section A, batches A1–A3, targets 75/80/85 (`Onboarding.tsx:326-371`, `Dashboard.tsx:28`); timezone is fixed Asia/Kolkata (`core/time.py`). Fine for the stated scope ("just for my college and department"), but multi-semester or multi-college support requires schema + UI work, not just config.
2. **Known data-model limitation (documented, out of scope).** `UNIQUE(user_id, subject_id, date)` on `attendance_records` collapses two same-day sessions of one subject (e.g. Friday Java ×2) into one row. The code compensates with `session_count` weighting (`attendance.py:133-136`, `semester.py:218-226`) so totals stay right, but per-slot present/absent detail is lost. Fixing it needs a slot discriminator + schema change (noted as TODO in `attendance.py:360-367`).
3. **In-process semester cache is per-worker.** `SemesterContext` TTL cache (`semester.py:106-144`, 60s) + shared 8-thread pool avoids per-request query storms, but on multi-worker Render deployments each worker caches independently and thundering-herd protection is per-process. Acceptable at this scale; a shared cache (Redis) would be needed for heavy load.
4. **Dashboard + forecast overlap.** `GET /api/dashboard` and `GET /api/forecast/semester` both compute per-subject totals via `compose_totals` and both query baselines+records; the dashboard fires 4 parallel queries on load (dashboard, today, semester, upcoming forecasts — `Dashboard.tsx:91-94`). The batch `/forecast/upcoming` endpoint already fixed the earlier 7× per-day pattern (`forecast.py:256-275`); a single combined "home" response would remove the remaining duplication.
5. **RLS depends on deployment discipline.** `FORCE RLS` doesn't constrain `postgres`/`service_role` (noted in `backend/README.md:41`); the live DB must be verified with `scripts/verify_rls_policies.py` because "passing tests do not prove the deployed database is safe." Migration `004` (full-write dev policies) remains in the repo quarantined — re-running it after `012` silently re-exposes tables until `011`/`012` are re-applied.
6. **Minor: rate limiting defaults to in-memory** unless `RATE_LIMIT_REDIS_URL` is set; multi-replica deployments share nothing. The code logs this warning at startup rather than failing — correct for a small deploy, but easy to miss.

### 5.3 Planned / assumed vs. implemented

- **Implemented:** Google login + provisioning + 409 conflicts; cohort-validated onboarding with scheduled-count baselines; dashboard with dual-target hero; today schedule with per-class bunk verdicts; present/absent marking + idempotent undo; 30-day history backfill/editing; week timetable with holiday/override/blackout resolution; semester forecast (remaining, max absences, required, attainable, best/worst); upcoming 7-day strip; target switching (75/80/85) with optimistic UI; theme + sound settings; skeleton/empty/error states; CI security gates.
- **Assumed (product rules, not user input):** baseline covers attendance strictly before today (`baseline_as_of_date`, `semester.py:315-334`); labs count as one session; Sundays/no-entry days have no sessions; `conducted = 0` subjects render safe (never danger); attendance is continuous across phases (phases change only the target, `semester.py:268-276`).
- **Not implemented:** per-slot attendance detail (see §5.2.2); multi-semester history/transfers; push reminders; admin timetable editor UI (edits are SQL); offline queue (optimism reverts on failure rather than retrying in background).

---

## 6. File reference index (where to look first)

- Request lifecycle: `backend/app/main.py` → `backend/app/core/auth.py:get_current_user_id` → `backend/app/core/database.py:get_user_db` → `backend/app/routes/*.py` → `backend/app/services/semester.py:load_semester_context` → `backend/app/services/attendance.py` (engine) → Supabase.
- Math: `backend/app/services/attendance.py` (`safe_bunks:67`, `recovery_needed:93`, `subject_attendance:125`, `can_bunk_next:586`, `semester_forecast:634`, `resolve_today_schedule:300`, `generate_schedule_range:503`, `expand_event_blackouts:445`).
- Targets: `backend/app/services/target.py:30-52`.
- Frontend data: `frontend/src/lib/api.ts`, `frontend/src/lib/auth.tsx`, `frontend/src/lib/useCachedQuery.ts`, `frontend/src/components/dashboard/Dashboard.tsx`, `frontend/src/pages/{Onboarding,History,Timetable,Profile,Login}.tsx`.
- DB truth: `backend/migrations/001_initial_schema.sql`, `005_rls_production.sql`, `012_hardening.sql`.
