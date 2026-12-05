# NoBunk

NoBunk is an attendance decision tool for CMRIT ISE students. It reads the semester timetable, holidays, overrides and events, combines them with each student's own attendance data, and answers one practical question: *can I skip the next class and still stay above my attendance target?*

## The problem

Attendance percentages alone do not tell a student what to do next. NoBunk turns the timetable into a forecast: how many classes are left, how many can be missed, how many must be attended to recover, and whether today's next class is safe to skip. Attendance already completed before tracking started is entered once as a per-subject baseline with a coverage cutoff, so past classes are not silently counted twice.

## Student flow

1. Sign in with Google through Supabase Auth (PKCE). A first login provisions a user row from the verified JWT claims.
2. Onboarding stores the student's section and batch (validated against the semester timetable), then collects baseline attendance per subject. The cohort is stored before any counts are calculated, so scheduled counts and baselines always agree.
3. The dashboard shows per-subject and overall attendance, today's classes with can-bunk verdicts, and the upcoming schedule. Attendance can be marked present/absent and undone.
4. The timetable page shows the week with holidays, overrides and blackout days resolved. History lists recorded days; Profile holds the attendance target and appearance setting (system/light/dark).

## Implemented features

- Per-subject baselines with a schedule-derived coverage cutoff and validation against the user's semester.
- Exact-arithmetic decisions (`fractions.Fraction`) for can-bunk, safe-bunks and recovery; display percentages use one decimal and never determine danger status.
- Semester forecast (remaining classes, maximum absences) and per-day upcoming schedule.
- Weekly and daily timetable resolution with holiday, override and event-blackout precedence; batch-specific labs count as one session.
- Attendance records with bulk write, deletion/undo, and per-subject history.
- Two distinct targets: an active phase floor sets safe/borderline/danger status; the stored personal target drives planning.
- Client-side query cache scoped to the verified user identity, with deduplication and retry.

Known limitation: two same-day sessions of the same subject collapse into one `(user, subject, date)` record. This is tracked in the code and intentionally out of scope for the baseline work.

## Stack

| Layer | Technology |
|---|---|
| API | Python 3.14, FastAPI, Pydantic v2, supabase-py, PyJWT (ES256/JWKS), optional Redis for shared rate limits |
| Database | Supabase Postgres with row-level security |
| Web | React 19, TypeScript, Vite 8, Tailwind CSS 4, React Router 7, Vitest + Testing Library, Oxlint |
| Hosting | Backend on Render, frontend on Vercel |
| CI | GitHub Actions (`.github/workflows/security.yml`) — secret scan, backend tests, migration check, RLS preflight, frontend test/lint/build |

## Architecture

```
frontend/src (React SPA)
  lib/api.ts        -> authenticated HTTP client, typed mapping
  lib/auth.tsx      -> Supabase auth events, profile bootstrap
  lib/useCachedQuery.ts -> identity-scoped cache, dedupe, retry, generations
        | Bearer token
        v
backend/app
  core/     config, auth (JWT), database (per-request Supabase client),
            http_security (headers), ratelimit, time
  models/   Pydantic request/response schemas
  routes/   13 API routers, thin orchestration
  services/ semester.py (DB context + cache), attendance.py (pure math),
            target.py, baseline_backfill.py
        | forwarded user JWT
        v
Supabase Postgres + PostgREST + RLS
```

The attendance engine is pure: no DB access, no side effects. Routes fetch data and shape responses; all threshold decisions live in the engine. User-owned tables are readable/writable only by their owner via RLS; shared config tables are SELECT-only for public roles.

## Local development

```bash
# Backend (Python 3.14)
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # fill in local values
uvicorn app.main:app --reload   # http://localhost:8000

# Frontend (Node 22)
cd frontend
npm ci
cp .env.example .env            # fill in local values
npm run dev                     # http://localhost:5173, proxies /api to :8000
```

The dev server binds to loopback by default; `VITE_DEV_HOST` / `VITE_DEV_ALLOWED_HOSTS` opt in to LAN exposure.

CI and local verification use Python 3.14. `backend/.python-version` is pinned to 3.14 to match CI; set the Render service's Python version to 3.14 as well.

## Configuration

Copy the two `.env.example` files to `.env` (both are gitignored). Never commit real values.

| Backend | Purpose |
|---|---|
| `SUPABASE_URL`, `SUPABASE_KEY` | Project URL and publishable/anon key |
| `CORS_ORIGINS` | Exact allowed frontend origins; wildcards are rejected |
| `ENVIRONMENT` | `production` (default) disables interactive docs |
| `TRUST_PROXY_HEADERS`, `ENFORCE_HTTPS`, `ALLOWED_HOSTS` | Proxy and host handling |
| `RATE_LIMIT_*`, `RATE_LIMIT_REDIS_URL` | Per-minute limits and optional shared Redis backend |
| `SUPABASE_SERVICE_ROLE_KEY` | Maintenance scripts only, never the running API |

| Frontend | Purpose |
|---|---|
| `VITE_SUPABASE_URL`, `VITE_SUPABASE_ANON_KEY` | Public Supabase client config |
| `VITE_API_BASE` | Backend origin in production; empty locally |
| `VITE_DEV_HOST`, `VITE_DEV_ALLOWED_HOSTS` | Optional LAN dev exposure |

Full production/environment checklists are in `backend/docs/DEPLOYMENT_CONFIG.md`.

## Tests and checks

Backend tests need `pip install -r backend/requirements-dev.txt` (runtime dependencies plus pytest). Frontend tests use local placeholder Supabase values and never contact a real project.

```bash
cd backend && python3 -m pytest -q
cd backend && python3 scripts/check_migrations.py
cd backend && python3 scripts/scan_secrets.py
cd backend && SUPABASE_DB_URL=... python3 scripts/verify_rls_policies.py
cd backend && python3 scripts/run_integration_tests.py --db-url ... --reset-db
cd frontend && npm test -- --run
cd frontend && npm run lint
cd frontend && npm run build
```

The integration suite starts a disposable PostgreSQL/PostgREST environment
and exercises authenticated flows, RLS and concurrency. See
`backend/docs/TESTING.md`. The post-deployment smoke test is
`backend/scripts/smoke_check.py` (read-only unless `--allow-write` on a
disposable account).

## Deployment

- Backend: Render runs the FastAPI app; deployment environment variables are configured on the platform (there is no in-repo render config).
- Frontend: Vercel builds the SPA; `frontend/vercel.json` provides the SPA rewrite and security headers. Its CSP pins an exact hash of the inline theme script — recompute the hash if that script changes.
- Database: migrations are applied manually in the Supabase SQL editor in numeric order through `014_database_boundary_rules.sql` (back up `attendance_records` first). Migrations `000`, `002`, `003` and `004` are quarantined dev/destructive scripts and refuse to run without an explicit opt-in. Final live RLS state must be checked with `verify_rls_policies.py`; passing tests do not prove the deployed database is safe.
- Database-boundary rules: `014` adds triggers/constraints that enforce the attendance/baseline/cohort rules for direct PostgREST clients. It is pre-013 compatible and can be applied while 013 is pending. Until it is applied, `/api/ready` reports `degraded` and direct PostgREST writes are not fully constrained; the FastAPI path still validates every write. See `backend/docs/MIGRATION_013_RUNBOOK.md`.
- Schema readiness: `GET /api/health` is liveness only; `GET /api/ready` checks database reachability and required schema. It returns 200 `ready` when 013 is applied, 200 `degraded` on the supported pre-013 aggregate path, and 503 when a required object is missing. CI applies the full migration chain to an isolated PostgreSQL 17 service and runs `check_schema_readiness.py --require-013` plus `verify_rls_policies.py`. See `backend/docs/MIGRATION_013_RUNBOOK.md`.
- Schema drift safety: the API detects a missing `attendance_records.session_index` (013 not applied) and keeps the aggregate Present/Absent path working on the legacy `(user, subject, date)` key, logging a warning. Per-slot writes fail closed with 503 until 013 is applied. This is a compatibility bridge, not a substitute for applying the migration.
- Deploy the backend before the frontend: onboarding in the web app depends on `/api/onboarding/cohort` and server-side cohort storage.

## Operations

- Every response carries `X-Request-ID`; the API logs one structured JSON line
  per request with method, path, status and duration. Query strings, headers,
  tokens and student data are never logged.
- `GET /api/health` is liveness; `GET /api/ready` is database/schema readiness.
- Sentry is opt-in (`SENTRY_DSN`, `VITE_SENTRY_DSN`) with PII and auth-header
  scrubbing.
- Backup/restore, alerting and failed-attendance investigation procedures are
  in `backend/docs/OPERATIONS_RUNBOOK.md`. Production backup/alerting state is
  explicitly unverified there.
- Local load-test evidence and before/after measurements are in
  `backend/docs/PERFORMANCE_RESULTS.md` (non-production; see caveats).

## Security and privacy
- Access tokens are accepted only as ES256 JWTs verified against Supabase's JWKS. There is no HS256/shared-secret path; failed verification returns 401 with no internal detail.
- Provisioning uses verified claims only. A same-email row under a different identity returns 409 and is never adopted by application code.
- Each user-scoped request uses a Supabase client carrying that user's JWT, so RLS enforces row isolation. Shared tables are SELECT-only; TRUNCATE is revoked; RLS is forced on user tables; database triggers prevent cross-semester rows and client-side semester changes.
- API responses use explicit column projections; `GET /api/users/me` returns only the fields the web app consumes.
- The frontend uses PKCE, identity-scoped cache resets, generic error messages, and no raw HTML sinks. Production CSP, HSTS, referrer and content-type headers are set in `vercel.json`.
- No credentials are tracked. `scan_secrets.py` checks working tree, staged changes, gitignored secret files and full history. Rotation is a manual procedure documented in `backend/docs/CREDENTIAL_ROTATION.md`.

More detail: `backend/README.md`, `frontend/README.md`, `backend/docs/`, `frontend/docs/`. Files in `docs/archive/` are historical snapshots, not current guidance.

## Audit reports

- `docs/AUDIT.md` — merged, prioritized action list (start here).
- `docs/NOBUNK_ARCHITECTURE.md`, `docs/NOBUNK_USER_FLOW.md` — system design and screen flows.
- `docs/NOBUNK_PERFORMANCE_AUDIT.md`, `docs/NOBUNK_COMPLEXITY_AUDIT.md`, `docs/NOBUNK_REPOSITORY_AUDIT.md` — full lab-only evidence (unauthenticated measurements; see `docs/AUDIT.md` for caveats).

Scope: built for a single college department (one semester, sections A/A1–A3, Asia/Kolkata timezone, targets 75/80/85).
