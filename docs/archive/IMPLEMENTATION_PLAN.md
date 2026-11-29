> **HISTORICAL — SUPERSEDED.** Planning snapshot of commit `de60e46` (2026-09-19).
> Items described here were subsequently implemented or changed; line numbers and
> proposals no longer describe the current tree. Do not act on it. The current overview
> is `README.md`; the authoritative detail is the code under `backend/` and `frontend/`.

# NoBunk V2 — First Implementation Plan

**Generated:** 2026-09-19  
**Branch:** `main` @ `de60e46`  
**Status:** Read-only plan — no files modified.

---

## Item 1: SECURITY — Unauthenticated Admin Mutation Routes

### Verified Current Behavior

**All 6 shared-data mutation route files use `get_db()` (anon key) with zero auth:**

| Route file | Mutation endpoints | Auth dep | `get_db()` |
|---|---|---|---|
| `backend/app/routes/overrides.py:9-20` | `POST /api/overrides` | **none** | yes (line 11) |
| `backend/app/routes/overrides.py:36-41` | `DELETE /api/overrides/{id}` | **none** | yes (line 38) |
| `backend/app/routes/events.py:9-20` | `POST /api/events` | **none** | yes (line 11) |
| `backend/app/routes/events.py:36-41` | `DELETE /api/events/{id}` | **none** | yes (line 38) |
| `backend/app/routes/holidays.py:9-18` | `POST /api/holidays` | **none** | yes (line 11) |
| `backend/app/routes/holidays.py:34-39` | `DELETE /api/holidays/{id}` | **none** | yes (line 37) |
| `backend/app/routes/subjects.py:8-17` | `POST /api/subjects` | **none** | yes (line 10) |
| `backend/app/routes/subjects.py:33-37` | `DELETE /api/subjects/{id}` | **none** | yes (line 35) |
| `backend/app/routes/semesters.py:8-16` | `POST /api/semesters` | **none** | yes (line 10) |
| `backend/app/routes/phases.py:8-18` | `POST /api/phases` | **none** | yes (line 10) |
| `backend/app/routes/phases.py:34-48` | `PATCH /api/phases/{id}` | **none** | yes (line 36) |
| `backend/app/routes/phases.py:51-55` | `DELETE /api/phases/{id}` | **none** | yes (line 53) |
| `backend/app/routes/timetable.py:18-33` | `POST /api/timetable` | **none** | yes (line 20) |
| `backend/app/routes/timetable.py:36-55` | `POST /api/timetable/bulk` | **none** | yes (line 38) |
| `backend/app/routes/timetable.py:70-75` | `DELETE /api/timetable/{id}` | **none** | yes (line 72) |

**Frontend never calls any of these.** Grep of `frontend/src/lib/api.ts` returns zero hits for `/api/overrides`, `/api/events`, `/api/holidays`, `/api/subjects`, `/api/semesters`, `/api/phases`. The only mutation the frontend calls is `POST /api/attendance/record`, `POST /api/attendance/baseline`, and `PATCH /api/users/me` — all of which are properly auth-gated.

**RLS policies offer no defense.** Migration `005_rls_production.sql:85-104` grants `FOR ALL USING (true) WITH CHECK (true)` on all 7 shared tables. The anon key has full write access. This is by design (commented "Full access for both anon and authenticated roles" at line 83) because the shared tables were meant to be readable by all users. But the backend routes using `get_db()` bypass `auth.uid()` entirely — any HTTP client (browser, curl, script) can write to these tables without authentication.

**Intended authorization model** (inferred from `get_db()` docstring at `database.py:46-52`): shared tables use anon key because "row-level user isolation is not required." The docstring explicitly lists the exact tables now exposed. This was an intentional trade-off for read simplicity that forgot the mutation routes.

### Proposed Minimal Change

**Option A (recommended): Route-level auth gate for mutations only.**

1. Create a `require_admin` dependency in `backend/app/core/auth.py` that:
   - Verifies the JWT (calls `get_current_user_id`)
   - Checks a `role` or `is_admin` field on the user row (requires DB lookup via `get_user_db`)
   - Returns 403 if not admin
2. Add `Depends(require_admin)` to every POST/PATCH/DELETE endpoint in the 6 route files above
3. **Do not change RLS** — shared-table read policies stay permissive (all users need to read subjects, timetable, etc.)

**Option B (simpler, if no admin role is needed yet): Remove the mutation routes entirely** since the frontend never calls them. They appear to be scaffolding for a future admin panel that doesn't exist. This is the safest immediate fix.

**Database changes required for Option A:**
- Add `role TEXT DEFAULT 'student'` column to `users` table (migration 006)
- Update `ensure_user_exists` in `routes/users.py` to set `role` on provisioning
- Frontend admin UI (future work)

**Database changes required for Option B:** None.

### Tests Required

**Before the change:**
- Write a test that `POST /api/holidays` returns 200 with anon key (current broken behavior) — establishes baseline
- Write a test that `POST /api/overrides` returns 200 with no auth — establishes baseline

**After the change (Option A):**
- `POST /api/holidays` without auth → 401
- `POST /api/holidays` with student-role JWT → 403
- `POST /api/holidays` with admin-role JWT → 200
- Same pattern for overrides, events, subjects, semesters, phases, timetable
- Existing `test_unauthenticated_rejected_on_all_scoped_routes` (`test_rls.py:696`) must be extended with the 6+ new unauth'd endpoints

**After the change (Option B):**
- `POST /api/holidays` → 404 (route removed)
- Confirm frontend still works (no broken imports in `main.py`)

### Risks & Dependencies

- **Option A risk:** If no admin role exists in the DB, every mutation call fails. Must create the migration and provision existing admin users before deploying.
- **Option B risk:** If any external tool (cron, migration script) uses these endpoints, it breaks. But evidence shows nothing calls them.
- **Open question:** Is there a plan for an admin panel? If yes, Option A is forward-compatible. If no, Option B eliminates dead code.
- **Dependency:** Either option requires a new migration file (`006_add_user_role.sql` for A, nothing for B).

---

## Item 2: WEEKLY TIMETABLE — Holidays & Overrides Ignored

### Verified Current Behavior

**`backend/app/routes/timetable.py:188-197`:**
```python
day_classes = resolve_today_schedule(
    target_date=monday + _timedelta(days=dow),
    base_day_of_week=dow,
    entries=ctx.entries,
    holidays=[],       # ← HARDCODED EMPTY
    overrides=[],      # ← HARDCODED EMPTY
    section=use_section,
    batch=use_batch,
    subject_map=ctx.subject_map,
)
```

**Lines 192-193 explicitly pass empty lists**, ignoring `ctx.holidays` and `ctx.overrides` that are already loaded at line 180. The `blackout_dates` kwarg is also omitted (defaults to `None` in `resolve_today_schedule` at `attendance.py:268`).

**Compare with the correct `/today` endpoint at `timetable.py:123-133`**, which passes `ctx.holidays`, `ctx.overrides`, and `ctx.blackout_dates`.

**Impact:**
- Holiday dates (e.g., Gandhi Jayanti 2026-10-02) show classes on the weekly timetable when they should show "No attendance classes"
- Override dates (e.g., Tue running Saturday timetable) show the wrong day's classes
- Blackout weeks (IAT, exhibition) show normal classes instead of being empty
- The `WeekTimetableResponse` type (`types/index.ts:172-193`) has no fields for `is_holiday`, `is_override`, or `effective_day`, so the frontend can't show these states even if the backend returned them

**Frontend usage:** `Timetable.tsx:7` fetches weekly data via `useCachedQuery("week-timetable", ...)`. It renders the days in order — it does not check or display holiday/override status. The `UpcomingSchedule` component (used on Dashboard) correctly displays overrides/holidays via the forecast API, but the Timetable page does not.

### Proposed Minimal Change

**Backend fix (smallest safe change):**
1. In `timetable.py:188-197`, pass `ctx.holidays`, `ctx.overrides`, and `ctx.blackout_dates` instead of empty lists
2. Add `is_holiday` and `is_override`/`effective_day` fields to each day in the response so the frontend can distinguish "no classes because Sunday" from "no classes because holiday"
3. The `WeekTimetableDay` type in `types/index.ts` needs corresponding fields added

**Frontend enhancement (follow-up):**
- In `Timetable.tsx`, display "Holiday" or "Override: Saturday timetable" labels for affected days (similar to how `UpcomingSchedule` renders them)

### Tests Required

**Before the change:**
- Backend integration test: `GET /api/timetable/week` with a holiday in the current week returns classes for the holiday day (regression baseline)
- Backend integration test: `GET /api/timetable/week` with an override returns the wrong day's classes (regression baseline)

**After the change:**
- Backend test: Holiday date in the current week returns empty classes for that day + `is_holiday: true`
- Backend test: Override date returns the replaced day's classes + `is_override: true`
- Backend test: Blackout date returns empty classes
- Backend test: Normal weekday returns regular classes (no regression)
- Frontend test: `Timetable.tsx` renders "Holiday" label when `is_holiday` is true
- Regression: existing `timetable.test.tsx` tests still pass (they mock the API response, so they won't break from backend changes)

### Risks & Dependencies

- **Risk:** The `UpcomingSchedule` component on the Dashboard already shows overrides/holidays correctly (it uses the forecast API, not the weekly timetable). The weekly timetable fix might create visual inconsistency if the two views show different holiday states. However, since the Timetable page currently shows no holiday info at all, any addition is an improvement.
- **Dependency:** Frontend type changes (`WeekTimetableDay`) must be deployed together with the backend response changes.
- **Open question:** Should the weekly view show the *current week* (Mon–Sun based on today) or a *representative week* (Mon–Sat based on the timetable template)? Currently it shows the current week. If the semester hasn't started yet, it returns an empty week.

---

## Item 3: ATTENDANCE TESTS — Missing Coverage

### Verified Current Test Infrastructure

**Test runner:** `python -m pytest tests/` (no `conftest.py` found; no `pytest.ini`; tests use plain functions, not classes).  
**Existing test files (12 total):**

| File | Type | Coverage |
|---|---|---|
| `test_semester_engine.py` (661 lines) | Offline | Engine math + schedule generation (comprehensive) |
| `test_attendance_record.py` (455 lines) | Offline + Live | Engine math for recording; live API with mocked auth |
| `test_dashboard.py` | Offline | Dashboard aggregation math |
| `test_can_bunk.py` | Offline | Bunk verdict math |
| `test_rls.py` (904 lines) | Unit | Two-user isolation with mock Supabase client |
| `test_rls_policies.py` (122 lines) | Static | Migration SQL structure validation |
| `test_auth.py` | Unit | JWT verification |
| `test_user_provisioning.py` | Unit | `ensure_user_exists` logic |
| `test_onboarding.py` | Live | Scheduled counts API |
| `test_phases_and_timetable.py` | Live | Phase + timetable API |
| `test_health.py` | Live | Health endpoint |

**Test gap analysis:**

| Scenario | Existing coverage | Gap |
|---|---|---|
| `_validate_scheduled` — holiday rejection | Live test `test_holiday_rejected` (line 256) | Only tests one hardcoded date; no offline unit test |
| `_validate_scheduled` — off-day rejection | None | **No test at all** |
| `_validate_scheduled` — override day resolution | None | **No test at all** |
| `_validate_scheduled` — subject not in timetable | Live test `test_unscheduled_class_rejected` (line 276) | Only one scenario |
| Upsert behavior | Live test `test_upsert_existing_record` (line 205) | Tests live API only; no offline mock |
| Baseline limits | Live test `test_baseline_live_conducted_exceeds_scheduled_rejected` (line 379) | Tests live API only |
| Bulk record validation | None | **No test at all** |
| `_adopt_visible_row` | None (only tested via `test_user_provisioning.py` integration) | **No isolated unit test** |
| Cache invalidation correctness | None | **No test at all** |

### Proposed Tests

**Priority 1 — `_validate_scheduled` unit tests (offline, mock DB):**

Create `backend/tests/test_validate_scheduled.py`:
1. `test_validate_scheduled_holiday_rejected` — date in holidays list → 400
2. `test_validate_scheduled_off_day_rejected` — `effective_day_of_week` returns None → 400
3. `test_validate_scheduled_override_day_accepted` — override changes effective dow, subject matches new dow → pass
4. `test_validate_scheduled_override_day_wrong_subject_rejected` — override changes dow, subject not in new dow → 400
5. `test_validate_scheduled_theory_entry_matches_all_batches` — batch=None entry matches any user batch
6. `test_validate_scheduled_lab_entry_matches_only_own_batch` — batch="A1" entry doesn't match user batch "A2"
7. `test_validate_scheduled_no_subject_entry_rejected` — subject exists but not in timetable for this dow → 400

**Priority 2 — Bulk record tests:**

Add to `backend/tests/test_attendance_record.py`:
8. `test_bulk_record_validates_each_record` — mix of valid and invalid → first valid succeeds, invalid raises 400
9. `test_bulk_record_upserts_existing` — bulk with duplicate (same user, subject, date) → updated not created
10. `test_bulk_record_empty_list` — empty records → 200 with created=0, updated=0

**Priority 3 — Cache invalidation tests:**

Add to `backend/tests/test_semester_engine.py` or new file:
11. `test_invalidate_semester_cache_specific` — after invalidating one semester_id, next load hits DB
12. `test_invalidate_semester_cache_all` — `invalidate_semester_cache()` (no arg) clears everything

### Risks & Dependencies

- **Risk:** `_validate_scheduled` is tightly coupled to DB queries. Unit testing it requires either mocking the Supabase client (like `test_rls.py` does) or extracting the query logic into a testable function. The mock approach is consistent with existing patterns.
- **Dependency:** Must understand the exact shape of `holidays` and `overrides` rows as they come from DB (verified: holidays have `date` field as ISO string; overrides have `override_date`, `override_type`, `target_day_of_week`).
- **Open question:** Should `_validate_scheduled` be refactored first (Item 4) before writing tests, or should tests be written against the current implementation to lock in behavior?

---

## Item 4: VALIDATION REFACTOR — Redundant DB Queries in `_validate_scheduled`

### Verified Current Behavior

**`_validate_scheduled` at `routes/attendance.py:65-161` makes 4 separate DB queries:**

1. **Line 76:** `SELECT date FROM holidays WHERE semester_id = ?` — fetches holidays
2. **Line 87-93:** `SELECT override_date, override_type, target_day_of_week FROM timetable_overrides WHERE semester_id = ?` — fetches overrides
3. **Line 107-115:** `SELECT id FROM timetable_entries WHERE semester_id = ? AND section = ? AND day_of_week = ? AND subject_id = ?` — first timetable query (fetches `id` only, unused)
4. **Line 129-136:** `SELECT batch, subject_id FROM timetable_entries WHERE semester_id = ? AND section = ? AND day_of_week = ?` — second timetable query (fetches batch+subject_id for filtering)

**Dead code at lines 119-125:**
```python
entries = result.data or []
matched = False
for e in entries:
    # We need the batch field to filter — re-fetch with batch
    pass  # ← THIS LOOP DOES NOTHING
```

The first timetable query (lines 107-115) fetches entries with `subject_id` filter but the result is only used to set `entries` which is then iterated over doing nothing. The second query (lines 129-136) re-fetches without the `subject_id` filter to get `batch` info. Both queries could be replaced by a single query.

**Callers of `_validate_scheduled`:**
1. `mark_record` at `attendance.py:276` — single record
2. `mark_records_bulk` at `attendance.py:326` — inside loop, called once per record

**SemesterContext availability:**
- `mark_record` already calls `_validate_user` which returns the user row (has `semester_id`), but does NOT call `load_semester_context`
- `mark_records_bulk` same — user row available, no context loaded
- Both callers already have `semester_id`, `section`, and `batch` from the user row

**Can SemesterContext be reused?** Yes. The context is cached (60s TTL) and contains `holidays`, `overrides`, `entries`, and `subjects`. However, `_validate_scheduled` needs to check timetable entries filtered by `section`, `day_of_week`, and `subject_id` — the context already has all entries, and the filtering can be done in-memory.

### Proposed Minimal Change

1. **Extract the query logic into a single function** that takes a SemesterContext (or its components) and validates in-memory:
   ```python
   def _validate_scheduled_ctx(ctx: SemesterContext, section, batch, subject_id, target_date):
       # Check holidays (from ctx.holidays)
       # Check overrides → effective_dow (from ctx.overrides)
       # Filter entries by section, effective_dow, subject_id, batch
   ```
2. **Delete the dead code** at lines 119-125
3. **Delete the first redundant timetable query** at lines 107-117
4. **In `mark_record` and `mark_records_bulk`**, load `SemesterContext` once and pass it to the validation function
5. **For `mark_records_bulk`**, load context once before the loop (not per-record)

**Preserving semantics:**
- Holiday check: `is_holiday(target_date, ctx.holidays)` — identical to current
- Override check: `effective_day_of_week(target_date, dow, ctx.overrides)` — identical
- Entry filtering: iterate `ctx.entries` in-memory instead of DB query — same logic, no DB latency
- Batch filtering: theory entries (batch=None) match all; lab entries match exactly — same as current lines 140-155

### Tests Required

**Before the change:**
- Capture current behavior as tests (Item 3 priority 1 tests)
- Run all existing tests to establish green baseline

**After the change:**
- All Item 3 tests pass (behavior preserved)
- Existing `test_attendance_record.py` live tests pass
- New test: `_validate_scheduled_ctx` works with a mock `SemesterContext`
- New test: bulk record with 10 records makes 0 DB calls for validation (only context load + record upserts)

### Risks & Dependencies

- **Risk:** The in-memory filtering changes the query pattern. Currently, the DB filters by `section`, `day_of_week`, and `subject_id` in SQL. After refactoring, all entries for the semester are loaded into memory and filtered in Python. For a semester with ~100 timetable entries, this is negligible. For a semester with 10,000+ entries (hypothetical), it could matter.
- **Risk:** If `ctx.entries` is stale (cache TTL = 60s), a recently added timetable entry might not be visible. But the current DB queries have the same staleness issue since they don't bypass the cache.
- **Dependency:** Must be deployed together with Item 3 tests to avoid regressions.
- **Open question:** Should the `_count_scheduled_classes` helper at `attendance.py:27-45` also be refactored to use the context? It already does (`ctx.past_counts`), so no change needed there.

---

## Item 5: BULK PERFORMANCE — O(N×7) DB Queries

### Verified Current Behavior

**`mark_records_bulk` at `routes/attendance.py:306-350` query sequence per record:**

For each record `r` in `payload.records`:
1. `_validate_subject(db, r.subject_id, semester_id)` — 1 DB query (lines 325)
2. `_validate_scheduled(db, semester_id, section, batch, r.subject_id, r.date)` — 4 DB queries (lines 326, from Item 4 analysis):
   - `SELECT date FROM holidays` (line 76)
   - `SELECT override_date, ... FROM timetable_overrides` (line 87)
   - `SELECT id FROM timetable_entries ...` (line 107)
   - `SELECT batch, subject_id FROM timetable_entries ...` (line 129)
3. `SELECT id FROM attendance_records WHERE user_id = ? AND subject_id = ? AND date = ?` — 1 DB query for upsert check (line 328-335)
4. `UPDATE attendance_records ...` OR `INSERT INTO attendance_records ...` — 1 DB query (line 337-348)

**Total per record: 7 queries** (1 + 4 + 1 + 1)  
**For 11 subjects (typical daily load): 77 queries**

**Additionally, `_validate_user` at line 314** makes 1 query to fetch the user row — but this is once for the entire bulk operation, not per-record.

### Proposed Minimal Change

**Phase 1 (with Item 4 refactor): Load context once, validate in-memory.**

After the refactor in Item 4, the per-record cost drops to:
1. `_validate_subject` — 1 query (can be cached)
2. `_validate_scheduled_ctx` — 0 queries (in-memory)
3. Upsert check — 1 query
4. Upsert write — 1 query

**Total per record: 3 queries** → 33 queries for 11 subjects (57% reduction)

**Phase 2 (future optimization): Batch the upsert check.**

The Supabase Python client does not natively support `SELECT ... WHERE (user_id, subject_id, date) IN (...)`. Options:
1. **Single query with OR filters:** `SELECT id, user_id, subject_id, date FROM attendance_records WHERE user_id = ? AND (subject_id, date) IN (...)` — PostgREST doesn't support IN on tuples
2. **Fetch all records for this user+semester date range, then match in Python:** One query to get all existing records, then loop to match
3. **Use raw SQL via `db.rpc()` or `db.execute()`** — Supabase supports this but breaks the PostgREST abstraction

**Recommended Phase 2 approach:** Option 2. Before the loop, run:
```python
existing = db.table("attendance_records")
    .select("id, subject_id, date")
    .eq("user_id", user_id)
    .in_("date", [r.date.isoformat() for r in payload.records])
    .execute()
```
Then build a lookup dict `{(subject_id, date): id}` and use it in the loop. This reduces per-record cost to:
1. `_validate_subject` — 1 query (or cached)
2. `_validate_scheduled_ctx` — 0 queries
3. **Bulk existing check — 1 query for all records**
4. Upsert writes — N queries (one per record, unavoidable with PostgREST)

**Total: 1 (user) + 1 (context) + 1 (subjects) + 1 (bulk existing) + N (writes) = 4 + N queries**

For 11 subjects: **15 queries** (80% reduction from 77).

### Tests Required

**Before the change:**
- Existing `test_bulk_record_validates_each_record` (from Item 3) establishes baseline behavior

**After the change:**
- Same validation behavior (holiday rejection, off-day rejection, subject validation)
- Upsert behavior preserved: second call updates existing record, not creates duplicate
- Error handling: if record #3 of 10 fails validation, records #1-2 are already written (current behavior) — confirm this is intentional or decide on transactional behavior
- Performance test (optional): time bulk record with 11 records, assert < 2s on local

### Risks & Dependencies

- **Risk:** The bulk existing-check query (Phase 2) might return records outside the date range if the records span many dates. The IN filter on dates handles this correctly.
- **Risk:** Error handling semantics change if we batch. Currently, a failure on record #5 leaves records #1-4 written. This is the existing behavior and should be preserved (or explicitly changed with a migration note).
- **Dependency:** Phase 2 requires the Supabase client to support `.in_()` on the `date` column. Verified: the Python supabase client supports `.in_(column, values)`.
- **Open question:** Should the bulk endpoint support a `strict` mode that rolls back all writes if any validation fails? This would require a DB transaction, which Supabase doesn't expose through the Python client (it uses PostgREST, not direct SQL).

---

## Sequenced Implementation Checklist

### Phase 1: Security (do first — highest risk)

| # | Task | Files | Risk |
|---|---|---|---|
| 1.1 | Decide Option A vs B (admin role vs route removal) | — | Decision required from maintainer |
| 1.2a | **If Option B:** Remove unused mutation routes from `main.py` and delete/blank the 6 route files | `main.py`, `overrides.py`, `events.py`, `holidays.py`, `subjects.py`, `semesters.py`, `phases.py`, `timetable.py` (POST/DELETE/bulk) | Low — frontend doesn't use them |
| 1.2b | **If Option A:** Create migration `006_add_user_role.sql`, add `require_admin` dependency, gate mutation routes | New migration, `auth.py`, 6 route files | Medium — requires DB migration + admin provisioning |
| 1.3 | Extend `test_rls.py` to verify unauth'd → 401 on all mutation endpoints | `test_rls.py` | Low |
| 1.4 | Run full test suite | — | — |

### Phase 2: Correctness Fixes

| # | Task | Files | Risk |
|---|---|---|---|
| 2.1 | Fix weekly timetable: pass `ctx.holidays`, `ctx.overrides`, `ctx.blackout_dates` | `timetable.py:188-197` | Low — one-line fix |
| 2.2 | Add `is_holiday`, `is_override`, `effective_day` to weekly response | `timetable.py`, `types/index.ts` | Low — additive change |
| 2.3 | Write backend tests for weekly timetable with holidays/overrides/blackouts | New test file or `test_phases_and_timetable.py` | Low |
| 2.4 | Write frontend test for holiday label in Timetable page | `timetable.test.tsx` | Low |
| 2.5 | Run full test suite | — | — |

### Phase 3: Validation Refactor + Tests

| # | Task | Files | Risk |
|---|---|---|---|
| 3.1 | Write `_validate_scheduled` unit tests against current implementation (lock in behavior) | New `test_validate_scheduled.py` | Low |
| 3.2 | Delete dead code at `attendance.py:119-125` | `attendance.py` | Low |
| 3.3 | Refactor `_validate_scheduled` to accept SemesterContext, filter in-memory | `attendance.py` | Medium — behavior change boundary |
| 3.4 | Update `mark_record` and `mark_records_bulk` to load context once | `attendance.py` | Medium |
| 3.5 | Write tests for `_validate_scheduled_ctx` with mock SemesterContext | `test_validate_scheduled.py` | Low |
| 3.6 | Run full test suite | — | — |

### Phase 4: Bulk Performance

| # | Task | Files | Risk |
|---|---|---|---|
| 4.1 | Add bulk existing-record fetch before the loop in `mark_records_bulk` | `attendance.py` | Medium — changes query pattern |
| 4.2 | Update upsert logic to use in-memory lookup | `attendance.py` | Low |
| 4.3 | Write performance/correctness test for bulk with 11 records | `test_attendance_record.py` | Low |
| 4.4 | Verify error semantics: partial writes on validation failure | `test_attendance_record.py` | Low |
| 4.5 | Run full test suite | — | — |

### Execution Order

```
Phase 1 → Phase 2 → Phase 3 → Phase 4
```

Each phase is independently deployable. Phase 1 should be done first because it addresses a security vulnerability. Phases 2-4 can be done in any order, but the sequence above minimizes merge conflicts (Phase 3 refactors code that Phase 4 optimizes).

### Unresolved Questions for Maintainer

1. **Admin model:** Is there an existing admin concept? Should we add a `role` column, or use a hardcoded list of admin user IDs, or remove the routes entirely?
2. **Weekly timetable semantics:** Should the weekly view always show the current week, or allow querying a specific week? (Currently hardcoded to current week.)
3. **Bulk write atomicity:** Is partial-write-on-failure acceptable, or should the bulk endpoint be all-or-nothing?
4. **Admin panel timeline:** If an admin panel is planned soon, Option A (auth gate) is better. If not, Option B (route removal) is cleaner.
