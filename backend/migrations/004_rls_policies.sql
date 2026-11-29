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
-- are SELECT-only). Running this file after 005/009 reopens those writes.
--
-- RECOVERY IF THIS WAS RUN ON A REAL PROJECT:
--   Run 011_drop_legacy_permissive_policies.sql (not 009 alone — 009 does
--   NOT drop dev_all_users, dev_all_baselines or dev_all_records), then
--   re-run 009 only if any shared_read_* policy was lost. Verify with
--   scripts/verify_rls_policies.py against the live database.
--
-- REFUSED BY DEFAULT: this script is wrapped in a transaction and aborts
-- unless the caller explicitly opts in with:
--   SET nobunk.allow_dev_migration = 'yes';
-- Safe to re-run in disposable dev databases once opted in.

BEGIN;

DO $$
BEGIN
    IF current_setting('nobunk.allow_dev_migration', true) IS DISTINCT FROM 'yes' THEN
        RAISE EXCEPTION
            'REFUSED: 004_rls_policies.sql is DEV ONLY and grants anon full '
            'write access to every table. Do not run this on production.';
    END IF;
END $$;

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

COMMIT;
