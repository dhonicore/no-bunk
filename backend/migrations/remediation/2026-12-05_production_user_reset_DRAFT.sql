-- NoBunk — PRODUCTION USER DATA RESET (DRAFT — DO NOT RUN WITHOUT OPERATOR CONFIRMATION)
-- Date: 2026-12-05
--
-- Purpose: clean production reset for fresh-user testing from scratch.
-- Deletes ALL user-owned data, preserves ALL shared academic data + schema/RLS.
--
--   DELETE (FK-safe order):
--     1. baseline_as_of_review  (FK -> attendance_baselines, users, subjects)
--     2. attendance_records     (FK -> users, subjects)
--     3. attendance_baselines   (FK -> users, subjects)
--     4. users                  (FK -> semester_config SET NULL; parent of 1-3)
--     5. auth.users             (Supabase Auth identities — via Auth Admin API ONLY, not SQL)
--
--   PRESERVE (never touched by this script):
--     semester_config, subjects, phases, timetable_entries, timetable_overrides,
--     events, holidays, schema_capabilities, remediation.* archives,
--     database schema, RLS policies/grants, triggers, constraints, functions.
--
-- Preconditions (ALL required before apply):
--   1. Fresh encrypted recoverable backup (pg_dump custom format + openssl AES-256-CBC
--      artifact, or confirmed Supabase PITR/scheduled backup with retention through
--      the full migration/verification window). Verify by restoring into an isolated
--      PostgreSQL service and comparing counts + full-row hashes
--      (see .github/workflows/production-migrate.yml + compare_database_snapshots.py).
--   2. Fresh read-only preflight: production_migration_preflight.py --json,
--      production_boundary_audit.py (after 014), production_migration_state.py.
--      Record exact counts below; the 2026-12-05 reference counts
--      (users=11, baselines=109, records=114) are STALE and must not be used
--      as the authorization basis.
--   3. Explicit operator confirmation (final human approval in this session).
--   4. Maintenance window + DB-level write freeze (production_write_freeze.py --freeze)
--      so no direct PostgREST writes land mid-reset. The operator boolean alone
--      does not block PostgREST.
--   5. SUPABASE_DB_URL + service-role/Auth-admin credentials available to the
--      operator only; never committed.
--
-- REFUSED BY DEFAULT: this transaction aborts unless the caller opts in with:
--   SET nobunk.allow_user_reset = 'I_DESTROY_USER_DATA';
-- Auth identities are NOT deleted by this SQL — see step 5 below.
--
-- Verification after apply (operator):
--   - users / baselines / records counts = 0; baseline_as_of_review = 0 new rows
--     (table remains, empty unless legacy review rows were archived elsewhere).
--   - No orphaned rows: records/baselines referencing missing users/subjects = 0.
--   - Shared counts unchanged vs pre-reset snapshot (subjects, timetable_entries,
--     overrides, events, holidays, phases, semester_config).
--   - check_schema_readiness.py + verify_rls_policies.py pass (014 optional until applied).
--   - /api/ready reports database ok; then apply 013/014 per MIGRATION_013_RUNBOOK.

BEGIN;

DO $$
BEGIN
    IF current_setting('nobunk.allow_user_reset', true) IS DISTINCT FROM 'I_DESTROY_USER_DATA' THEN
        RAISE EXCEPTION
            'REFUSED: production user reset deletes all NoBunk user data. '
            'Set nobunk.allow_user_reset = ''I_DESTROY_USER_DATA'' only with a verified backup and explicit operator approval.';
    END IF;
END $$;

SET LOCAL lock_timeout = '10s';
SET LOCAL statement_timeout = '60s';

-- ── 0. Pre-delete snapshot (operator: record these before authorizing) ──
-- Run these SELECTs first in a read-only session and attach the output to the
-- approval. They are included here as documentation; they do not write.
--
-- SELECT 'users' AS tbl, count(*) FROM public.users
-- UNION ALL SELECT 'attendance_baselines', count(*) FROM public.attendance_baselines
-- UNION ALL SELECT 'attendance_records', count(*) FROM public.attendance_records
-- UNION ALL SELECT 'baseline_as_of_review', count(*) FROM public.baseline_as_of_review
-- UNION ALL SELECT 'semester_config', count(*) FROM public.semester_config
-- UNION ALL SELECT 'subjects', count(*) FROM public.subjects
-- UNION ALL SELECT 'timetable_entries', count(*) FROM public.timetable_entries
-- UNION ALL SELECT 'timetable_overrides', count(*) FROM public.timetable_overrides
-- UNION ALL SELECT 'events', count(*) FROM public.events
-- UNION ALL SELECT 'holidays', count(*) FROM public.holidays
-- UNION ALL SELECT 'phases', count(*) FROM public.phases;
--
-- Reference (2026-12-05 preflight, STALE — re-measure before apply):
--   users=11, baselines=109, records=114, timetable_entries=33,
--   overrides=7, events=6, holidays=17, phases=6.

-- ── 1. Review queue first (child of baselines/users) ──
-- 008 is optional in production: skip when the table was never created.
DO $$ BEGIN
    IF to_regclass('public.baseline_as_of_review') IS NOT NULL THEN
        DELETE FROM public.baseline_as_of_review;
    END IF;
END $$;

-- ── 2. Attendance records (child of users + subjects) ──
DELETE FROM public.attendance_records;

-- ── 3. Baselines (child of users + subjects) ──
DELETE FROM public.attendance_baselines;

-- ── 4. User profiles (parent; semester FK is ON DELETE SET NULL so semesters survive) ──
DELETE FROM public.users;

-- ── 5. Auth identities: NOT deleted here ──
-- Supabase Auth lives in auth.users / auth.identities, outside public.
-- Delete each user via the Auth Admin API with the service-role key:
--
--   supabase auth admin delete-user <auth-user-uuid>   (for every id from step 0)
--
-- or POST /auth/v1/admin/users/{id} with apikey=service-role + Bearer=service-role.
-- Verify: auth.users count for the project = 0 (or only the operator's disposable
-- test account, created AFTER the reset). Never DELETE from auth.* via SQL.

-- ── 6. Post-delete verification (fails the transaction on any violation) ──
DO $$
DECLARE
    v_users integer;
    v_baselines integer;
    v_records integer;
    v_review integer;
    v_orph_records integer;
    v_orph_baselines integer;
BEGIN
    SELECT count(*) INTO v_users FROM public.users;
    SELECT count(*) INTO v_baselines FROM public.attendance_baselines;
    SELECT count(*) INTO v_records FROM public.attendance_records;
    IF to_regclass('public.baseline_as_of_review') IS NOT NULL THEN
        SELECT count(*) INTO v_review FROM public.baseline_as_of_review;
    ELSE
        v_review := 0;
    END IF;

    IF v_users <> 0 OR v_baselines <> 0 OR v_records <> 0 THEN
        RAISE EXCEPTION 'user reset verification failed: users=%, baselines=%, records=% (expected all 0)',
            v_users, v_baselines, v_records;
    END IF;

    -- Orphan checks (should be 0; FKs with CASCADE normally prevent these).
    SELECT count(*) INTO v_orph_records
    FROM public.attendance_records r
    LEFT JOIN public.users u ON u.id = r.user_id
    WHERE u.id IS NULL;

    SELECT count(*) INTO v_orph_baselines
    FROM public.attendance_baselines b
    LEFT JOIN public.users u ON u.id = b.user_id
    WHERE u.id IS NULL;

    IF v_orph_records <> 0 OR v_orph_baselines <> 0 THEN
        RAISE EXCEPTION 'orphaned user rows remain: records=%, baselines=%',
            v_orph_records, v_orph_baselines;
    END IF;

    -- Shared tables must be untouched (at least one row each in production).
    IF NOT EXISTS (SELECT 1 FROM public.semester_config) THEN
        RAISE EXCEPTION 'shared data guard failed: semester_config is empty';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.subjects) THEN
        RAISE EXCEPTION 'shared data guard failed: subjects is empty';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.timetable_entries) THEN
        RAISE EXCEPTION 'shared data guard failed: timetable_entries is empty';
    END IF;

    RAISE NOTICE 'user reset verified: users/baselines/records empty, no orphans, shared tables intact (review rows cleared: %)', v_review;
END $$;

COMMIT;
