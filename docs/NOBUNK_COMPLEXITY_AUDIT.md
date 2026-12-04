# NoBunk V2 — Codebase & Complexity Audit

> **Audit only. No code was deleted, refactored, modified, committed or pushed.**
> Generated: 2026-12-04. Local repo at `6c008ef` == `origin/main` (clean, in sync).
> Method: static reference tracing (`grep` for imports/callers), route-to-frontend call mapping,
> migration + RLS review, dependency import checks. Dynamic imports: none in this repo
> (no `import()`, no `require()` tricks — verified by grep). Runtime usage traced via
> `lib/api.ts` (sole fetch boundary) and `useCachedQuery` keys.

Tracked files: **166** · `.git` ≈ 24 MB · worktree ≈ 299 MB (mostly `frontend/node_modules/`, ignored).
No tracked file > 200 KB. Largest tracked blobs in history are < 110 KB (markdown/SQL).

Legend: **KEEP** = keep as-is · **SIMPLIFY** = refactor without behaviour change ·
**REMOVE** = dead code safe to delete · **INVESTIGATE** = needs a runtime/product decision first.

---

## 1. Frontend (`frontend/src/`)

### 1.1 Unused React components — design system (high confidence)

| File | Finding | Evidence | Recommendation | Perf / maintenance | Risk of removal |
|---|---|---|---|---|---|
| `frontend/src/components/design/Button.tsx` | Exported `Button` never imported | `grep -rn "design/" frontend/src` → zero hits; `grep -rn "<Button\|from.*design/Button" frontend/src` → only its own definition | **REMOVE** (or move to `docs/archive/` if you want a pattern reference) | Tiny bundle saving (~0.5 KB); removes 1 untested abstraction | **None** — no callers, no tests reference it |
| `frontend/src/components/design/Card.tsx` | Exported `Card` never imported | Same as above | **REMOVE** | Same | **None** |
| `frontend/src/components/design/Badge.tsx` | Exported `Badge` never imported | Same; pages use inline `nb-card-static` divs + `cn()` directly | **REMOVE** | Same | **None** |
| `frontend/src/components/design/StatBox.tsx` | Exported `StatBox` never imported | Same | **REMOVE** | Same | **None** |

All four are a parallel design system to the `nb-card-static` / `nb-pressable` CSS classes
actually used in `Dashboard.tsx`, `History.tsx`, `Profile.tsx`. Deleting them does not change UI.
Do **not** mistake them for a live component library — they have zero consumers and zero tests.

### 1.2 Unused / unreachable API client functions (`frontend/src/lib/api.ts`)

`lib/api.ts` (328 lines) is the sole fetch boundary — good centralisation, KEEP the pattern.
But it exports wrappers nothing calls in production code:

| Function | Backend route | Evidence | Recommendation | Impact | Risk |
|---|---|---|---|---|---|
| `fetchTodaySchedule()` (`api.ts:171`) | `GET /api/timetable/today` | 0 references outside `api.ts` (Dashboard/History use `fetchTodayForecast` instead) | **REMOVE** or **INVESTIGATE** (keep only if a future "raw schedule" view is planned) | Removes 1 dead code path + 1 untested mapping | Low — backend route itself is still used indirectly via forecast; only the TS wrapper is dead |
| `fetchTodayRecords()` (`api.ts:209`) | `GET /api/attendance/records/today` | 0 references outside `api.ts` | **REMOVE** | Same | Low |
| `fetchUserProfile()` (`api.ts:319`) | `GET /api/users/me` | 0 references — `Profile.tsx` reads `useAuth().user` (bootstrap cache), never calls this | **REMOVE** | Eliminates confusion between two profile sources (auth context vs direct fetch) | Low — verify no branch plans a profile-edit feature first |
| `fetchUpcoming(semesterId)` (`api.ts:299`) | `GET /api/upcoming/{semester_id}` | Only references are its definition + test mocks; Dashboard uses `fetchUpcomingForecast()` instead | **REMOVE** (keep backend route decision separate, §2.1) | Removes legacy upcoming path | Low |
| `ScheduledCountsResponse` / `TodayScheduleResponse` types | — | Consumed only by the dead wrappers above (+ `Onboarding.tsx` uses `fetchScheduledCounts`, which is live) | **REMOVE** alongside wrappers | Type hygiene | None |

Live and correctly used — **KEEP**: `fetchDashboard`, `fetchTodayForecast`, `fetchSemesterForecast`,
`fetchUpcomingForecast`, `fetchWeekTimetable`, `recordAttendance`, `deleteAttendance`,
`setCohort`, `fetchScheduledCounts`, `patchUser`, `setBaselines`.

### 1.3 Duplicate logic / unnecessary abstractions

| Location | Finding | Evidence | Recommendation |
|---|---|---|---|
| `frontend/src/components/dashboard/UpcomingSchedule.tsx:8` local `formatDay(iso)` | Shadows/duplicates `prettyDay`/`formatDate` in `lib/utils.ts`. Same `toLocaleDateString` logic in two places | `Header.tsx:1` imports `formatDate, formatDay` from utils; `UpcomingSchedule.tsx` redefines its own | **SIMPLIFY** — delete local helper, import `prettyDay` from `lib/utils` |
| `frontend/src/lib/utils.ts` — `formatDate` + `formatDay` + `prettyDay` + `isValidISODate` | Three date-formatting helpers + one validator; only `prettyDay`/`isValidISODate` carry load (History). `formatDate/formatDay` used once each in `Header.tsx` | Usage grep §1.4 | **KEEP** (small, tested via `interaction.test.tsx`) but do not add a fourth formatter |
| `frontend/src/lib/sound.ts` (138 lines) | `useSoundEnabled` + `playConfirm` + `primeAudio` + `vibrateTick` — full WebAudio+haptics subsystem for a 90 ms tick | Used in `Dashboard.tsx:16`, `History.tsx:11`, `Profile.tsx` toggle. Opt-in, defaults OFF, never the sole confirmation (visual state always present) | **KEEP** — correctly isolated, never throws, no assets. Product question only (see §5): if analytics show <5% opt-in, consider removing the toggle UI, not the module |
| `frontend/src/lib/theme.tsx` | `ThemeProvider` + `system/light/dark` + `localStorage` + inline `index.html` bootstrap script | Used in `App.tsx:18`, `Profile.tsx`. CSP hash in `vercel.json` pinned to the inline script | **KEEP** — do not mistake for dead code; theme switching is client-only by design (zero API calls, zero cache resets) |
| `frontend/src/lib/useCachedQuery.ts` | Identity-scoped cache + dedupe + retry + generation guards (~200 lines) | Used by Dashboard (5 keys), History (2 keys), Timetable (1 key); `setCacheIdentity`/`clearAllCachedQueries` wired in `lib/auth.tsx:12` | **KEEP** — this is a security control (cross-user cache isolation), not complexity. Do not simplify away the identity epoch |
| `frontend/src/lib/useDocumentTitle.ts` (8 lines) | Trivial wrapper | Used in 4 pages + dedicated `documentTitle.test.tsx` | **KEEP** — negligible cost, improves a11y/UX |

### 1.4 State, effects, context, re-renders

| Location | Finding | Recommendation |
|---|---|---|
| `App.tsx` — `ThemeProvider > AuthProvider > Routes` | Two context providers, both necessary (theme is device-local, auth is session). No redundant nesting | **KEEP** |
| `Dashboard.tsx:91-105` — 5 concurrent `useCachedQuery` (`dashboard`, `today-forecast`, `semester-forecast`, `upcoming-forecast`, `history-day:yesterday`) | 5 requests on first paint; each has independent loading/error state. Cache (`STALE_MS=5min`) + `inflight` dedupe mitigate repeats, but History page re-fetches `semester-forecast` under the same key (good — shared) while Timetable fires a separate `week-timetable` key covering overlapping data | **SIMPLIFY** (opportunistic): the `yesterday` query exists only to detect "pending undo" state — consider deriving it from `today-forecast.history` if the backend ever includes it, saving 1 request per dashboard mount. No correctness issue today |
| `Dashboard.tsx:175,202,235` — optimistic target state + watchdog timer + 3× `useEffect` for confirm/revert | Justified: PATCH target then wait for dashboard refetch to confirm; watchdog reverts on timeout. Well-commented | **KEEP** — edge-case handling, not dead code |
| `lib/utils.ts:useTodayISO` — midnight timer per mounted hook | Two mounts (Dashboard + History) schedule two independent midnight timers | **SIMPLIFY** (micro): share a singleton or accept duplication (cost: one extra timer). Low priority |
| `Profile.tsx:14` — `useState` for `loggingOut` only; no effects | Minimal, correct | **KEEP** |
| `Onboarding.tsx` — sequential `setCohort` → `fetchScheduledCounts` → `setBaselines` | Required ordering (cohort must persist before counts agree). Enforced server-side too | **KEEP** |

### 1.5 Redundant API requests / over-fetching

- **Dashboard fan-out (5 requests)** is the largest frontend fetch cost. All five are `GET`s behind
  `useCachedQuery` (5-min stale + inflight dedupe), so tab-switching does not refetch. **KEEP** the
  cache; **SIMPLIFY** only by the `yesterday` derivation above if desired.
- `fetchUpcomingForecast(7)` returns 7 days in **one** request — this already replaced an N+1
  (`7× fetchTodayForecast`). The comment at `api.ts:303` documents it. **KEEP**; do not regress.
- No polling, no interval refetch, no duplicate `fetchDashboard` on every keystroke. Verified.
- `Onboarding.tsx:176` calls `fetchScheduledCounts` once per mount — correct.

### 1.6 Unused CSS / dependencies / icons / fonts

| Item | Evidence | Recommendation |
|---|---|---|
| `@fontsource/geist-sans` + `@fontsource/inter` (8 `@import`s, `index.css:2-9`) | Both loaded; `--font-display: "Geist Sans", "Inter"...` (`index.css:78`), `--font-body: "Inter"...`. Dual-family is a design choice, not dead code — both resolve via `@theme inline` vars | **KEEP**, or **INVESTIGATE** dropping Geist Sans if you want ~40 KB less font payload. Measure first; cosmetic only |
| `lucide-react ^1.45.0` | Icons used across Dashboard/History/BottomNav | **KEEP** |
| `react-router-dom ^7.18.3` | 7 routes in `App.tsx`, all reachable | **KEEP** |
| `index.css` (325 lines, dual dark/light palettes) | All `--nb-*` vars consumed via `@theme inline`; no orphaned selectors found by inspection | **KEEP** |
| Animations/transitions (`animate-pulse` in Profile, `transition-transform` knob, BottomNav) | Minimal, functional (loading + toggle affordance) | **KEEP** — no gratuitous animation to remove |

### 1.7 Unnecessary UI elements / navigation

See Product & UX (§5). Code-level: no dead routes (`/` → `/login`, `/login`, `/onboarding`,
`/dashboard`, `/timetable`, `/history`, `/profile`, `/account-issue`, `*` → `/login` — all reachable
via `BottomNav` or guards). `AuthSpinner`, `GuestRoute`, `OnboardingRoute`, `ProtectedRoute`,
`AppLayout` are all live. **KEEP all routes.**

---

## 2. Backend (`backend/app/`)

25 endpoints total. `attendance.py` engine is pure (no DB) — exemplary separation, **KEEP**.

### 2.1 Endpoints with no frontend caller (INVESTIGATE, do not delete blindly)

The SPA (`frontend/src`) only calls: `/api/dashboard`, `/api/forecast/*` (3),
`/api/timetable/week`, `/api/attendance/record` (POST/DELETE), `/api/attendance/baseline` (POST),
`/api/attendance/records/today` (via dead wrapper only), `/api/onboarding/*` (2), `/api/users/me` (PATCH via `patchUser`; GET via auth bootstrap, not `fetchUserProfile`).

| Endpoint | File | Evidence of (non-)use | Recommendation |
|---|---|---|---|
| `GET /api/semesters`, `GET /api/semesters/{id}` | `routes/semesters.py:7,19` | Zero `api/semesters` references in `frontend/src` | **INVESTIGATE** — likely debug/admin or future multi-semester UI. Unauthenticated (`get_db()`). If kept, add auth or document as public config. Do NOT expose further without auth review |
| `GET /api/subjects/semester/{id}` | `routes/subjects.py:7` | Zero frontend refs | **INVESTIGATE** — same as above |
| `GET /api/phases/semester/{id}` | `routes/phases.py:7` | Zero frontend refs | **INVESTIGATE** |
| `GET /api/events/semester/{id}` | `routes/events.py:7` | Zero frontend refs | **INVESTIGATE** |
| `GET /api/holidays/semester/{id}` | `routes/holidays.py:7` | Zero frontend refs | **INVESTIGATE** |
| `GET /api/overrides/semester/{id}` | `routes/overrides.py:7` | Zero frontend refs | **INVESTIGATE** |
| `GET /api/timetable/semester/{id}` | `routes/timetable.py:18` | Zero frontend refs (SPA uses `/today` indirectly via forecast + `/week`) | **INVESTIGATE** |
| `GET /api/upcoming/{semester_id}` | `routes/upcoming.py:9` | Only caller was dead `fetchUpcoming` wrapper | **INVESTIGATE** — superseded by `GET /api/forecast/upcoming?days=` (batched, authed). Strongest removal candidate of the group, but confirm no external consumer first |
| `GET /api/attendance/baseline` | `routes/attendance.py:325` | No frontend caller (onboarding POSTs baselines, never GETs them) | **INVESTIGATE** — useful for a future "edit baseline" screen; harmless to keep |
| `GET /api/attendance/records?subject_id?` | `routes/attendance.py:620` | No frontend caller (History uses `records/today` + forecast) | **INVESTIGATE** |
| `POST /api/attendance/record/bulk` | `routes/attendance.py:451` | No frontend caller; `config.py:94` lists it as "expensive" (20/min). Tests cover it | **KEEP** — bulk path is a legitimate perf optimisation for future multi-mark UI; rate-limited correctly |

These are **not** dead-code proof — they are unauthenticated read-only config endpoints that may
serve debugging, scripts, or future features. Action is **INVESTIGATE** (confirm with product),
never silent deletion. If retained, consider (a) documenting them in `backend/README.md`,
(b) adding pagination (currently unbounded `select *`), (c) deciding auth posture explicitly.

### 2.2 Duplicate business logic

| Location | Finding | Recommendation |
|---|---|---|
| `services/attendance.py:223 resolve_target()` vs `services/target.py:30 resolve_targets()` | Same name stem, different signatures. `attendance.resolve_target` has **zero callers** in `app/`; all routes use `target.resolve_targets` / `resolve_floor_and_goal` | **REMOVE** `attendance.resolve_target` (or rename to avoid collision). Risk: none — verify with `grep resolve_target backend/app` (only definition + no call) before deleting; tests do not import it |
| `services/attendance.py:39 status()` (rounded %) vs `:55 status_from_fraction()` (exact `Fraction`) | `subject_attendance:172` uses only the exact variant; rounded variant is dead in prod path | **REMOVE** `status()` or mark `_private`. Risk: low — check tests import it first (`grep "from.*attendance import" backend/tests`) |
| `services/target.py:69 _resolve_target` + `:55 resolve_floor_and_goal` vs `:30 resolve_targets` | Three wrappers for floor-vs-goal; `dashboard.py:129` calls `resolve_floor_and_goal` then **discards `goal`** (deliberate: `planning_target=user_target`). Extra indirection + wasted return | **SIMPLIFY** — collapse to `resolve_targets` everywhere (as `forecast.py:63` already does). Risk: low, behaviour-preserving |
| `routes/dashboard.py:50-66 _fetch_phase` vs `services/target.py:12 _fetch_active_phase_by_date` | Identical phase-by-date query → **dashboard issues 2 phase queries** where 1 suffices (`forecast.py` proves the pattern) | **SIMPLIFY** — delete `_fetch_phase`, reuse `resolve_targets` return. Saves 1 Supabase round-trip per dashboard load. Risk: low |
| `routes/attendance.py:30 _validate_user` | One-line `return ensure_user_exists(...)` at 4 call sites (`:221,370,459,582`) | **SIMPLIFY** — inline. Trivial |
| `routes/attendance.py:40 _parse_iso_date` ≡ `services/semester.py:154 _safe_date` + `:146 _to_date` | Three date parsers | **SIMPLIFY** — canonicalise on `semester._safe_date`. Risk: low, keep strict validation |
| `core/time.py:13 LOCAL_TZ` vs `services/semester.py:86 _LOCAL_TZ` | Duplicate `ZoneInfo("Asia/Kolkata")` | **SIMPLIFY** — import from `core.time`. Risk: none |
| `models/user.py:54-58 _validate_target` silently coerces invalid `attendance_target` → 85 | Masks client errors; `Field(ge=0,le=100)` + `VALID_TARGETS={75,80,85}` disagree | **SIMPLIFY** — reject invalid targets with 422 instead of coercing, or document coercion explicitly. Risk: medium — changes API contract; needs frontend + test update |

### 2.3 Dead Pydantic models (defined, never instantiated)

`models/__init__.py:1-56` re-exports everything, but these have zero `ModelName(` constructions
in `app/` (routes return whitelisted dicts instead — correct for column-projection security):

`User`, `UserCreate` (`models/user.py:10,23`); `AttendanceBaseline`, `AttendanceRecord`,
`SubjectAttendanceStats`, `OverallAttendanceStats` (`models/attendance.py:12,41,69,85`);
`PhaseCreate`, `PhasePatch` (`models/phase.py:16,24`); `SemesterConfigCreate`
(`models/semester.py:14`); `TimetableEntryBulk` (`models/timetable.py:31`); `EventCreate`
(`models/event.py:15`); `HolidayCreate` (`models/holiday.py:12`); `Subject`, `SubjectCreate`
(`models/subject.py:10`); `TimetableOverrideCreate` (`models/override.py:25`).

- **Recommendation: INVESTIGATE then REMOVE in one pass.** They mislead readers into thinking
  write-APIs exist for phases/semesters/timetable/events/holidays/subjects (none do — all those
  routers are GET-only). Keep the request models that back live writes (`AttendanceBaselineBulk`,
  `AttendanceRecordCreate`, `CohortUpdate`, `UserPatch`, `Phase`/`SemesterConfig` read shapes).
- Risk: low — pure deletions, no runtime effect. Check `backend/tests` imports first.

### 2.4 Middleware / dependencies

| Item | Verdict |
|---|---|
| `RateLimitMiddleware` + `SecurityHeadersApp` + `CORSMiddleware` | **KEEP** — all live. Ordering comment (`main.py:57-59`, CORS wraps throttler so 429s carry CORS headers) is correct. `SECURITY_HEADERS` duplication between `ratelimit.py:31-39` and `http_security.py:13-18` (former adds unconditional HSTS) — **SIMPLIFY** to one constant, but do not remove either layer (ASGI headers cover 413s that bypass middleware) |
| `HTTPSRedirectMiddleware` (`main.py:67`) + `TrustedHostMiddleware` (`main.py:70`) | Dead by default (`enforce_https=False`, `allowed_hosts=""`). **KEEP** — these are production hardening switches, not dead code. Historical migrations / edge-case guards fall in the same category |
| `ratelimit.py:169` lazy `from app.core.auth import get_current_user_id` per request | **SIMPLIFY** to top-level import (no cycle: `auth.py` never imports `ratelimit`). Micro-perf only |
| `requirements.txt` — `fastapi`, `starlette`, `uvicorn`, `pydantic`, `supabase`, `httpx`, `PyJWT`, `cryptography` | All imported. **KEEP** |
| `redis==7.4.1` | Only used by `RedisBackend` (lazy import); absent URL → in-memory fallback with a startup warning (`main.py:32-44`). **KEEP** — required for multi-worker correctness; the warning is the honest control |
| `config.py:19-22` `google_client_id/secret`, `gemini_api_key`; `config.py:15-18` `supabase_service_role_key` | Zero reads in `app/` (service-role key correctly used only by `scripts/backfill_baseline_as_of.py:70`). `GEMINI_API_KEY` placeholder in `.env.example:38` has no consumer | **REMOVE** `gemini_*`/`google_*` from `Settings` + `.env.example` unless an AI roadmap item claims them within one quarter. **KEEP** `service_role_key` field (documents "never read by the app itself"). Risk: low |
| `models/user.py:42-43 UserPatch.onboarded` accepted then discarded (`routes/users.py:159`) | **SIMPLIFY** — drop the field or document compat explicitly; it invites client confusion |

### 2.5 Redundant queries / over-fetching (highest backend value)

| Location | Finding | Recommendation |
|---|---|---|
| `routes/attendance.py:298-304` — `SELECT id ... eq(user,subject)` **inside** `for b in baselines` | N queries per baseline save; records fetch (`:267-273`) is correctly hoisted outside its loop — apply the same batching here | **SIMPLIFY** — single `in_(subject_id)` fetch. Saves N-1 round-trips on every onboarding save. Risk: low |
| `routes/attendance.py:501-506` — `_check_baseline_overlap` per new `(subject,date)` key, each doing `SELECT as_of_date,created_at` (`:164-170`) | Up-to-N queries; no `in_(subject_id)` batching unlike records fetch (`:483-489`) | **SIMPLIFY** — batch. Risk: low |
| `routes/attendance.py:549-552` — per-row `UPDATE ... eq(id)` loop | N round-trips; inserts correctly single-batched (`:555`) | **SIMPLIFY** — batch/upsert where PostgREST allows. Risk: medium (verify atomicity) |
| `routes/dashboard.py:114-120`, `forecast.py:68,210`, `semester.py:460-469,538-542,615-620` — 4–7 Supabase round-trips per dashboard/forecast via shared `ThreadPoolExecutor(8)` | Pool prevents thread explosion (good), but per-request fan-out remains | **KEEP** pool; **INVESTIGATE** collapsing baselines+records into fewer projections or a view. Risk: medium — measure p95 first |
| `resolve_today_schedule:341-352` rebuilds blackout `set` per call; `timetable/week:144` + `forecast/upcoming:295` call it 7×/14× | Rebuilt set per day | **SIMPLIFY** — hoist `expand_event_blackouts` out of the loop. Micro-win, trivially safe |
| `database.py:97 get_user_db` — `create_client(...)` per request | New PostgREST client per call (JWKS already cached) | **KEEP** unless profiling shows otherwise — per-request client is what carries the user's JWT for RLS; pooling auth'd clients is a correctness hazard |
| `_read` retries once on `httpx.RequestError` only (`semester.py:417-431`); PostgREST `APIError` (429/5xx) not retried | Asymmetric resilience | **INVESTIGATE** — align retry policy deliberately; do not add blind retries to non-idempotent writes |

---

## 3. Database (Supabase Postgres · raw SQL in `backend/migrations/`)

No ORM / Prisma / Drizzle / Alembic. Manifest + guards in `scripts/check_migrations.py:29-50`.
Authoritative end-state: `012_hardening.sql`. Applied manually in numeric order through `012`.

### 3.1 Tables / columns / indexes / functions — verdicts

| Object | Verdict | Notes |
|---|---|---|
| All 10 base tables (`semester_config`, `users`, `subjects`, `attendance_baselines`, `attendance_records`, `phases`, `timetable_entries`, `timetable_overrides`, `events`, `holidays`) | **KEEP** | All read by `SemesterContext` or user flows |
| `attendance_baselines.as_of_date` (`006`) | **KEEP** | Coverage-cutoff core; NULL-compat branches in `_check_baseline_overlap` are historical-migration handling, not dead code |
| `attendance_records.session_count` (`010`, bounded 1–4 in `012:43-49`) | **KEEP** | Batch-lab counting; bound is a data-integrity control |
| `timetable_overrides.subject_id` + `cancel_subject` enum (`007`) | **KEEP** | Powers single-subject cancellation |
| `baseline_as_of_review` (`008`) | **INVESTIGATE** — write-only queue. Only writer: `scripts/backfill_baseline_as_of.py`; zero reads in `routes/*`/`services/*`; `verify_rls_policies.py:67,111` treats absence as acceptable; `inspect_live_rls.sql:101-105` flags it "likely absent" | If backfill is complete, **ARCHIVE** the table (keep migration, stop writing) or document retention. Do not drop the migration — history must stay replayable |
| `subjects.code` | **INVESTIGATE** — never set by any seed (`002:39-51`, `003`, `000:241-255`); projected in `routes/subjects.py:12` but never consumed by engine (`semester.py:457` reads `id,name,is_lab`) or frontend | Removal candidate, but column drops require a new migration + RLS re-verify. Low value; defer unless schema-cleanup sprint |
| `phases.is_active` | **INVESTIGATE** — written, never read. Scheduling uses date-range lookup; `dashboard.py:51` comment: "Fetch phase by date (not is_active flag)". Seeds set exactly one TRUE | Same as above: harmless, deprecate explicitly before removing |
| `attendance_status='cancelled'` enum value | **INVESTIGATE** — write path accepts only present/absent; stored `cancelled` rows would be invisible to totals. Confirm zero rows prod-wide before touching the enum | Never drop enum values casually — needs `SELECT DISTINCT status` on live DB first |
| Indexes (`001:109-111,153`) | **KEEP**; **INVESTIGATE** adding `attendance_records(user_id, date)` composite if History-range scans ever slow (current per-day point lookups are fine) | Measure with `EXPLAIN` before adding |
| Functions `assert_subject_matches_user_semester`, `prevent_client_semester_change` + 3 triggers (`012:54-139`) | **KEEP** — cross-semester + immutable-semester guards. `SECURITY DEFINER` + revoked PUBLIC is correct | Never declare security triggers "overengineered" |
| `FORCE RLS` on user tables + SELECT-only shared tables + TRUNCATE revoke (`012:30-35,222-226`) | **KEEP** | Core data-isolation posture |

### 3.2 Migrations — legacy handling (do not mistake for dead code)

| File | Verdict |
|---|---|
| `000_full_reset.sql` (destructive, quarantined, requires `nobunk.allow_full_reset='I_DESTROY_DATA'`) | **KEEP** quarantined. Stale snapshot (pre-`006/010/007`, zero-policy RLS) by design — it is a disposable-dev reset, never a prod path |
| `002_dev_seed.sql`, `003_timetable_seed.sql` (require `nobunk.allow_dev_seed='yes'`, `.invalid` fixture domain) | **KEEP** quarantined — dev-only fixtures |
| `004_rls_policies.sql` (permissive `dev_all_*`, requires `nobunk.allow_dev_migration='yes'`) | **KEEP** quarantined — recovery documented in header (`011` then `009` + verifier). `011` exists because `009` does not drop user-table dev policies (`011:1-9`); `012:148-161` re-drops idempotently |
| `005` → `012` | **KEEP** — production chain. `012` is authoritative; never squash/rewrite applied migrations |

---

## 4. Repository (root)

| Item | Verdict |
|---|---|
| `docs/archive/ARCHITECTURE_AUDIT.md`, `IMPLEMENTATION_PLAN.md` | **KEEP** (already archived). Headers correctly mark them SUPERSEDED at `de60e46` — obsolete for decisions (pre-date `005/009/011/012` fixes). Do not act on them; do not delete history |
| `NOBUNK_ARCHITECTURE.md` (27 KB) + `NOBUNK_USER_FLOW.md` (17 KB) — **untracked** (`??` in `git status`) | **INVESTIGATE** — duplicate/extended source-of-truth vs `README.md`. Either `git add` + link from README or move under `docs/` and de-dupe. Current state risks drift |
| `backend/.gitignore` + `frontend/.gitignore` vs root `.gitignore` | **SIMPLIFY** (cosmetic) — redundant but harmless; root already covers `.env*`, `node_modules`, `dist`, venv. Leave unless touching gitignore anyway |
| `backend/.python-version` = `3.12.10` vs CI/README claim 3.14 | **INVESTIGATE** — README explains the pin ("until Render's runtime is confirmed", `README.md:80`). Either confirm Render + bump pin, or correct docs. No build break today (CI uses `setup-python 3.14`) |
| `frontend/package-lock.json` | **KEEP** — reproducible CI (`npm ci`) |
| `backend/requirements.txt` pins + `requirements-dev.txt` (`pytest`, `psycopg[binary]`) | **KEEP** — `psycopg` used only by `verify_rls_policies.py` + tests, correctly dev-scoped |
| `.github/workflows/security.yml` (sole workflow: secret-scan, backend-tests+migration-check, main-only RLS preflight, frontend test/lint/build) | **KEEP** — no stale workflows. RLS preflight correctly gated to `main` + `production-database` environment so PRs never receive the DSN |

---

## 5. Product & UX — simplification opportunities (advisory, needs product sign-off)

All **INVESTIGATE** — none are code bugs.

| Observation | Rationale | Suggested direction |
|---|---|---|
| Sound & haptics toggle (`Profile`) | Opt-in, defaults OFF; every action already has visual confirmation. Genuine value only if users enable it | Check opt-in analytics; if <5%, remove the toggle UI (keep `sound.ts` or delete both). Saves one Profile section + one support explanation |
| Appearance System/Light/Dark (`Profile`) | Well-built (client-only, zero refetch), but Light theme doubles visual QA for a college utility | Keep if users asked for it; otherwise default Dark + System only. Do not remove `theme.tsx` without also updating `index.html` bootstrap + `vercel.json` CSP hash |
| Separate `/timetable` week page vs Dashboard `UpcomingSchedule` (7-day) | Overlap: both show "what's next". Week page adds holidays/overrides/blackout detail | Keep both only if students use week-planning; otherwise fold blackout titles into Dashboard upcoming rows and drop a nav tab (saves 1 click + 1 request per session) |
| `/history` date-picker + per-day forecast refetch | Powerful but heavy for "did I attend?". Most students need "this week so far" | Consider a 7-day strip with inline present/absent dots, keeping the picker as advanced. Saves N navigation steps |
| Onboarding 3-step (cohort → counts → baselines) | Ordering is load-bearing (counts depend on stored cohort) | Keep order; reduce perceived steps with a single progress shell (already partially present) rather than fewer screens |
| `AccountIssue` page (409 same-email-different-identity) | Edge-case handling, rarely seen | **KEEP** — this is a security-UX control (never auto-adopt foreign rows), not complexity |
| Target model: phase floor (eligibility) + personal goal (planning) | Two numbers confuse first-time users ("why am I danger at 84 when my target is 75?") | Keep engine; simplify copy: label them "College floor" vs "My goal" everywhere (Dashboard already does partially via `phaseName`) |
| `deleteAttendance` (undo) | High value (mis-taps), idempotent + safe retries | **KEEP** and keep it one-tap |

---

### 1.8 Addendum — late frontend trace (2026-12-04 background sweep)

| File | Finding | Evidence | Recommendation |
|---|---|---|---|
| `frontend/src/components/auth/AuthSpinner.tsx` | Exported `AuthSpinner` has zero importers | `grep AuthSpinner frontend/` → definition only; `Protected/Guest/OnboardingRoute.tsx:8-14` + `AccountIssue.tsx:9-14` use inline `Loading...` divs instead | **REMOVE** file, or **SIMPLIFY** by reusing it in the three guards (likely why it exists — guards triplicate identical spinner markup) |
| `frontend/src/lib/useCachedQuery.ts:112 getCached` | Production-unused; only `__tests__/authBootstrapRetry.test.tsx`, `cacheIdentityScope.test.tsx` | No `src/` prod caller | **KEEP** as test helper or move into test utils; do not count as prod dead code |
| `frontend/src/types/index.ts:30 Event`, `:37 UserProfile` | Zero references (`UserProfileData` in `api.ts:311` is a separate interface; pages use `auth.tsx` `User` + local `Profile`) | **REMOVE** both types alongside dead `fetchUpcoming` (which is the sole consumer of `UpcomingResponse`/`UpcomingItem`) |
| `frontend/src/index.css:299` `.animate-in-delay-4` (+ `:307` reduced-motion) | Only delays 1–3 used (`TodayClassCard.tsx:50-52`) | **REMOVE** the `-delay-4` rule |
| `index.css` `.nb-card` bare, `.nb-badge-safe/.nb-badge-danger` | Referenced only from dead `components/design/{Card,Badge}.tsx`; live markup uses `nb-card-static/safe/danger/warn` + `nb-badge/nb-badge-warn` | **REMOVE** with the design folder |
| `lucide-react ^1.45.0` (`package.json:18`) | Version looks anomalous (upstream 0.5xx range in 2025–26); only 8 icons used (`Home,CalendarDays,History,User,ChevronRight,Check,Undo2`) — tree-shaken, no bloat | **INVESTIGATE** — verify `node_modules/lucide-react/package.json` resolves and `npm ci` floats correctly; pin exact if needed |
| Loading skeletons ×4 (`Dashboard.tsx:413,554`, `Timetable.tsx:49`, `History.tsx:428`, `UpcomingSchedule.tsx:54`) | Copy-paste `animate-pulse` blocks | **SIMPLIFY** (cosmetic) — single `<Skeleton>` component if touched; not worth a dedicated change |

## 6. Consolidated action list (prioritised)

**Safe now (no product decision):**
1. REMOVE `components/design/{Button,Card,Badge,StatBox}.tsx` + `components/auth/AuthSpinner.tsx` (or reuse it in the 3 guards) + dead `api.ts` wrappers
   (`fetchTodaySchedule`, `fetchTodayRecords`, `fetchUserProfile`, `fetchUpcoming`) + dead
   `attendance.resolve_target` / `status()` + dead types `Event`/`UserProfile` + dead CSS
   (`.animate-in-delay-4`, `.nb-card` bare, `.nb-badge-safe/danger`) after test-import check.
2. SIMPLIFY dashboard double phase query; batch baseline N+1s; hoist blackout-set; collapse
   `resolve_floor_and_goal` into `resolve_targets`; unify date parsers + `LOCAL_TZ`.
3. REMOVE `gemini_*`/`google_*` from `Settings` + `.env.example` (if no AI roadmap claim).

**Needs INVESTIGATE (one decision each):**
4. Unauthenticated read-only endpoints (§2.1) — document + paginate + set auth posture, or remove `upcoming/{semester_id}` if `forecast/upcoming` fully supersedes it.
5. Dead Pydantic models + `subjects.code` + `phases.is_active` + `cancelled` enum + `baseline_as_of_review` retention.
6. Untracked `NOBUNK_*.md` — track or relocate; `.python-version` 3.12 vs 3.14 docs.
7. Product list (§5) — sound opt-in, Light theme QA cost, timetable/history consolidation, target copy.

**Explicitly KEEP (do not file as tech debt):** RLS/FORCE policies, triggers, `scan_secrets.py`,
`verify_rls_policies.py`, `check_migrations.py`, quarantined `000/002/003/004`, rate limiter +
auth coupling, per-request user DB client, `useCachedQuery` identity epoch, `useTodayISO`,
optimistic-target watchdog, `AccountIssue` 409 path, `record/bulk` + `session_count` bounds.
