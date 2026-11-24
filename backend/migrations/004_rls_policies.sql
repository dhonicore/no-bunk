-- NoBunk V2 — RLS Policies for Publishable Key
-- Paste this into Supabase Dashboard → SQL Editor → Run
--
-- The V2 schema enables RLS on all tables but has no policies,
-- so the publishable/anon key can't read or write any data.
-- These policies grant full access to the anon role for development.
--
-- !! DEV ONLY — NEVER RUN THIS ON PRODUCTION !!
-- It grants anon write access to every table, including other users' rows.
-- Production uses 005 (user-scoped policies) followed by 009 (shared tables
-- are SELECT-only). Running this file after 005/009 reopens those writes;
-- re-run 009 to restore the lockdown.
--
-- Safe to re-run: drops existing policies before creating them.

DO $$ BEGIN
    DROP POLICY IF EXISTS "dev_all_semester_config" ON semester_config;
    CREATE POLICY "dev_all_semester_config" ON semester_config FOR ALL USING (true) WITH CHECK (true);
EXCEPTION WHEN undefined_object THEN NULL; END $$;

DO $$ BEGIN
    DROP POLICY IF EXISTS "dev_all_users" ON users;
    CREATE POLICY "dev_all_users" ON users FOR ALL USING (true) WITH CHECK (true);
EXCEPTION WHEN undefined_object THEN NULL; END $$;

DO $$ BEGIN
    DROP POLICY IF EXISTS "dev_all_subjects" ON subjects;
    CREATE POLICY "dev_all_subjects" ON subjects FOR ALL USING (true) WITH CHECK (true);
EXCEPTION WHEN undefined_object THEN NULL; END $$;

DO $$ BEGIN
    DROP POLICY IF EXISTS "dev_all_baselines" ON attendance_baselines;
    CREATE POLICY "dev_all_baselines" ON attendance_baselines FOR ALL USING (true) WITH CHECK (true);
EXCEPTION WHEN undefined_object THEN NULL; END $$;

DO $$ BEGIN
    DROP POLICY IF EXISTS "dev_all_records" ON attendance_records;
    CREATE POLICY "dev_all_records" ON attendance_records FOR ALL USING (true) WITH CHECK (true);
EXCEPTION WHEN undefined_object THEN NULL; END $$;

DO $$ BEGIN
    DROP POLICY IF EXISTS "dev_all_phases" ON phases;
    CREATE POLICY "dev_all_phases" ON phases FOR ALL USING (true) WITH CHECK (true);
EXCEPTION WHEN undefined_object THEN NULL; END $$;

DO $$ BEGIN
    DROP POLICY IF EXISTS "dev_all_timetable" ON timetable_entries;
    CREATE POLICY "dev_all_timetable" ON timetable_entries FOR ALL USING (true) WITH CHECK (true);
EXCEPTION WHEN undefined_object THEN NULL; END $$;

DO $$ BEGIN
    DROP POLICY IF EXISTS "dev_all_overrides" ON timetable_overrides;
    CREATE POLICY "dev_all_overrides" ON timetable_overrides FOR ALL USING (true) WITH CHECK (true);
EXCEPTION WHEN undefined_object THEN NULL; END $$;

DO $$ BEGIN
    DROP POLICY IF EXISTS "dev_all_events" ON events;
    CREATE POLICY "dev_all_events" ON events FOR ALL USING (true) WITH CHECK (true);
EXCEPTION WHEN undefined_object THEN NULL; END $$;

DO $$ BEGIN
    DROP POLICY IF EXISTS "dev_all_holidays" ON holidays;
    CREATE POLICY "dev_all_holidays" ON holidays FOR ALL USING (true) WITH CHECK (true);
EXCEPTION WHEN undefined_object THEN NULL; END $$;
