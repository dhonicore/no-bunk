-- NoBunk V2 — Production RLS Policies
-- Run against Supabase Dashboard → SQL Editor → Run
--
-- Replaces dev_all_* policies (004) with proper authorization:
--   - User-scoped tables: only the authenticated user can access their own rows
--   - Public/shared tables: read-only for anon and authenticated roles
--
-- How it works:
--   When the backend forwards a user's JWT to PostgREST, Supabase sets:
--     auth.uid()  = JWT sub claim (user UUID)
--     auth.role() = 'authenticated'
--   When using the anon key (public routes), Supabase sets:
--     auth.uid()  = NULL
--     auth.role() = 'anon'
--
-- Safe to re-run: the whole migration is one transaction, and every policy
-- is dropped with DROP POLICY IF EXISTS before it is created. A second run
-- therefore neither fails on an existing policy nor leaves a partial state.

BEGIN;

-- ══════════════════════════════════════════════════════════════
-- STEP 1: Drop all dev policies from 004
-- ══════════════════════════════════════════════════════════════

DO $$ BEGIN DROP POLICY IF EXISTS "dev_all_semester_config" ON semester_config; EXCEPTION WHEN undefined_object THEN NULL; END $$;
DO $$ BEGIN DROP POLICY IF EXISTS "dev_all_users" ON users; EXCEPTION WHEN undefined_object THEN NULL; END $$;
DO $$ BEGIN DROP POLICY IF EXISTS "dev_all_subjects" ON subjects; EXCEPTION WHEN undefined_object THEN NULL; END $$;
DO $$ BEGIN DROP POLICY IF EXISTS "dev_all_baselines" ON attendance_baselines; EXCEPTION WHEN undefined_object THEN NULL; END $$;
DO $$ BEGIN DROP POLICY IF EXISTS "dev_all_records" ON attendance_records; EXCEPTION WHEN undefined_object THEN NULL; END $$;
DO $$ BEGIN DROP POLICY IF EXISTS "dev_all_phases" ON phases; EXCEPTION WHEN undefined_object THEN NULL; END $$;
DO $$ BEGIN DROP POLICY IF EXISTS "dev_all_timetable" ON timetable_entries; EXCEPTION WHEN undefined_object THEN NULL; END $$;
DO $$ BEGIN DROP POLICY IF EXISTS "dev_all_overrides" ON timetable_overrides; EXCEPTION WHEN undefined_object THEN NULL; END $$;
DO $$ BEGIN DROP POLICY IF EXISTS "dev_all_events" ON events; EXCEPTION WHEN undefined_object THEN NULL; END $$;
DO $$ BEGIN DROP POLICY IF EXISTS "dev_all_holidays" ON holidays; EXCEPTION WHEN undefined_object THEN NULL; END $$;

-- ══════════════════════════════════════════════════════════════
-- STEP 2: USER-SCOPED TABLES
--   Users can only SELECT/INSERT/UPDATE/DELETE their own rows.
--   auth.uid() must equal the row's user-identifying column.
-- ══════════════════════════════════════════════════════════════

-- ── users ──────────────────────────────────────────────────
-- Row identifies the user via `id` column.
DROP POLICY IF EXISTS "users_select_own" ON users;
CREATE POLICY "users_select_own" ON users
    FOR SELECT USING (auth.uid() = id);

DROP POLICY IF EXISTS "users_insert_own" ON users;
CREATE POLICY "users_insert_own" ON users
    FOR INSERT WITH CHECK (auth.uid() = id);

DROP POLICY IF EXISTS "users_update_own" ON users;
CREATE POLICY "users_update_own" ON users
    FOR UPDATE USING (auth.uid() = id) WITH CHECK (auth.uid() = id);

-- ── attendance_records ─────────────────────────────────────
-- Row identifies the user via `user_id` column.
DROP POLICY IF EXISTS "records_select_own" ON attendance_records;
CREATE POLICY "records_select_own" ON attendance_records
    FOR SELECT USING (auth.uid() = user_id);

DROP POLICY IF EXISTS "records_insert_own" ON attendance_records;
CREATE POLICY "records_insert_own" ON attendance_records
    FOR INSERT WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS "records_update_own" ON attendance_records;
CREATE POLICY "records_update_own" ON attendance_records
    FOR UPDATE USING (auth.uid() = user_id) WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS "records_delete_own" ON attendance_records;
CREATE POLICY "records_delete_own" ON attendance_records
    FOR DELETE USING (auth.uid() = user_id);

-- ── attendance_baselines ───────────────────────────────────
-- Row identifies the user via `user_id` column.
DROP POLICY IF EXISTS "baselines_select_own" ON attendance_baselines;
CREATE POLICY "baselines_select_own" ON attendance_baselines
    FOR SELECT USING (auth.uid() = user_id);

DROP POLICY IF EXISTS "baselines_insert_own" ON attendance_baselines;
CREATE POLICY "baselines_insert_own" ON attendance_baselines
    FOR INSERT WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS "baselines_update_own" ON attendance_baselines;
CREATE POLICY "baselines_update_own" ON attendance_baselines
    FOR UPDATE USING (auth.uid() = user_id) WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS "baselines_delete_own" ON attendance_baselines;
CREATE POLICY "baselines_delete_own" ON attendance_baselines
    FOR DELETE USING (auth.uid() = user_id);

-- ══════════════════════════════════════════════════════════════
-- STEP 3: PUBLIC/SHARED TABLES
--   READ-ONLY for both anon and authenticated roles.
--   These tables contain shared data (subjects, timetable, etc.) that all
--   users need to read but no client may modify. They are intentionally
--   SELECT-only from the start — there is no window in which the public key
--   can rewrite every student's schedule or targets. 009 re-creates the same
--   read-only policies idempotently; 011 still removes any legacy policies
--   left behind by an accidental 004 run.
-- ══════════════════════════════════════════════════════════════

DROP POLICY IF EXISTS "shared_read_semester_config" ON semester_config;
CREATE POLICY "shared_read_semester_config" ON semester_config
    FOR SELECT TO anon, authenticated USING (true);

DROP POLICY IF EXISTS "shared_read_subjects" ON subjects;
CREATE POLICY "shared_read_subjects" ON subjects
    FOR SELECT TO anon, authenticated USING (true);

DROP POLICY IF EXISTS "shared_read_phases" ON phases;
CREATE POLICY "shared_read_phases" ON phases
    FOR SELECT TO anon, authenticated USING (true);

DROP POLICY IF EXISTS "shared_read_timetable" ON timetable_entries;
CREATE POLICY "shared_read_timetable" ON timetable_entries
    FOR SELECT TO anon, authenticated USING (true);

DROP POLICY IF EXISTS "shared_read_overrides" ON timetable_overrides;
CREATE POLICY "shared_read_overrides" ON timetable_overrides
    FOR SELECT TO anon, authenticated USING (true);

DROP POLICY IF EXISTS "shared_read_events" ON events;
CREATE POLICY "shared_read_events" ON events
    FOR SELECT TO anon, authenticated USING (true);

DROP POLICY IF EXISTS "shared_read_holidays" ON holidays;
CREATE POLICY "shared_read_holidays" ON holidays
    FOR SELECT TO anon, authenticated USING (true);

COMMIT;
