-- NoBunk V2 — Production RLS Policies
-- Run against Supabase Dashboard → SQL Editor → Run
--
-- Replaces dev_all_* policies (004) with proper authorization:
--   - User-scoped tables: only the authenticated user can access their own rows
--   - Public/shared tables: full access for both anon and authenticated roles
--
-- How it works:
--   When the backend forwards a user's JWT to PostgREST, Supabase sets:
--     auth.uid()  = JWT sub claim (user UUID)
--     auth.role() = 'authenticated'
--   When using the anon key (public routes), Supabase sets:
--     auth.uid()  = NULL
--     auth.role() = 'anon'
--
-- Safe to re-run: drops existing policies before creating them.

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
CREATE POLICY "users_select_own" ON users
    FOR SELECT USING (auth.uid() = id);

CREATE POLICY "users_insert_own" ON users
    FOR INSERT WITH CHECK (auth.uid() = id);

CREATE POLICY "users_update_own" ON users
    FOR UPDATE USING (auth.uid() = id) WITH CHECK (auth.uid() = id);

-- ── attendance_records ─────────────────────────────────────
-- Row identifies the user via `user_id` column.
CREATE POLICY "records_select_own" ON attendance_records
    FOR SELECT USING (auth.uid() = user_id);

CREATE POLICY "records_insert_own" ON attendance_records
    FOR INSERT WITH CHECK (auth.uid() = user_id);

CREATE POLICY "records_update_own" ON attendance_records
    FOR UPDATE USING (auth.uid() = user_id) WITH CHECK (auth.uid() = user_id);

CREATE POLICY "records_delete_own" ON attendance_records
    FOR DELETE USING (auth.uid() = user_id);

-- ── attendance_baselines ───────────────────────────────────
-- Row identifies the user via `user_id` column.
CREATE POLICY "baselines_select_own" ON attendance_baselines
    FOR SELECT USING (auth.uid() = user_id);

CREATE POLICY "baselines_insert_own" ON attendance_baselines
    FOR INSERT WITH CHECK (auth.uid() = user_id);

CREATE POLICY "baselines_update_own" ON attendance_baselines
    FOR UPDATE USING (auth.uid() = user_id) WITH CHECK (auth.uid() = user_id);

CREATE POLICY "baselines_delete_own" ON attendance_baselines
    FOR DELETE USING (auth.uid() = user_id);

-- ══════════════════════════════════════════════════════════════
-- STEP 3: PUBLIC/SHARED TABLES
--   Full access for both anon and authenticated roles.
--   These tables contain shared data (subjects, timetable, etc.)
--   that all users need to read.
-- ══════════════════════════════════════════════════════════════

CREATE POLICY "shared_all_semester_config" ON semester_config
    FOR ALL USING (true) WITH CHECK (true);

CREATE POLICY "shared_all_subjects" ON subjects
    FOR ALL USING (true) WITH CHECK (true);

CREATE POLICY "shared_all_phases" ON phases
    FOR ALL USING (true) WITH CHECK (true);

CREATE POLICY "shared_all_timetable" ON timetable_entries
    FOR ALL USING (true) WITH CHECK (true);

CREATE POLICY "shared_all_overrides" ON timetable_overrides
    FOR ALL USING (true) WITH CHECK (true);

CREATE POLICY "shared_all_events" ON events
    FOR ALL USING (true) WITH CHECK (true);

CREATE POLICY "shared_all_holidays" ON holidays
    FOR ALL USING (true) WITH CHECK (true);
