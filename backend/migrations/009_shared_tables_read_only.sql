-- NoBunk V2 — Shared config tables: read-only for anon/authenticated
--
-- Run AFTER 005_rls_production.sql in Supabase Dashboard → SQL Editor.
--
-- Why: the original production policy set (and the quarantined 004 dev
-- migration) created `FOR ALL USING (true) WITH CHECK (true)` policies on
-- the seven shared tables. Supabase's PostgREST API is reachable directly
-- with the public anon/publishable key (shipped in the frontend bundle), so
-- any internet client could INSERT/UPDATE/DELETE phases, holidays, events,
-- timetable rows etc. — i.e. change every student's target and remaining
-- class counts. Removing the FastAPI mutation routes did not close this.
-- Current 005 already creates SELECT-only policies; 009 re-asserts them and
-- is the recovery step for databases that still carry the older FOR ALL ones.
--
-- This migration replaces those policies with SELECT-only ones and revokes
-- write grants from anon/authenticated as defence in depth. The backend's
-- service-role key (used by one-off scripts) is unaffected: service_role
-- bypasses RLS and keeps its own grants.
--
-- Safe to re-run. The whole migration is one transaction.

BEGIN;

-- ── Drop permissive policies from 004 and 005 ──────────────────
DO $$ DECLARE t text; BEGIN
    FOREACH t IN ARRAY ARRAY[
        'semester_config', 'subjects', 'phases', 'timetable_entries',
        'timetable_overrides', 'events', 'holidays'
    ] LOOP
        EXECUTE format('DROP POLICY IF EXISTS %I ON %I', 'dev_all_' || t, t);
        EXECUTE format('DROP POLICY IF EXISTS %I ON %I', 'shared_all_' || t, t);
        EXECUTE format('DROP POLICY IF EXISTS %I ON %I', 'shared_read_' || t, t);
    END LOOP;
END $$;

-- Policy names must match the actual table names used by 005 (note the
-- abbreviations: timetable / overrides). Drop those too.
DROP POLICY IF EXISTS "dev_all_timetable" ON timetable_entries;
DROP POLICY IF EXISTS "dev_all_overrides" ON timetable_overrides;
DROP POLICY IF EXISTS "shared_all_timetable" ON timetable_entries;
DROP POLICY IF EXISTS "shared_all_overrides" ON timetable_overrides;
DROP POLICY IF EXISTS "shared_read_timetable" ON timetable_entries;
DROP POLICY IF EXISTS "shared_read_overrides" ON timetable_overrides;

-- ── SELECT-only policies for all shared tables ─────────────────
CREATE POLICY "shared_read_semester_config" ON semester_config
    FOR SELECT TO anon, authenticated USING (true);
CREATE POLICY "shared_read_subjects" ON subjects
    FOR SELECT TO anon, authenticated USING (true);
CREATE POLICY "shared_read_phases" ON phases
    FOR SELECT TO anon, authenticated USING (true);
CREATE POLICY "shared_read_timetable" ON timetable_entries
    FOR SELECT TO anon, authenticated USING (true);
CREATE POLICY "shared_read_overrides" ON timetable_overrides
    FOR SELECT TO anon, authenticated USING (true);
CREATE POLICY "shared_read_events" ON events
    FOR SELECT TO anon, authenticated USING (true);
CREATE POLICY "shared_read_holidays" ON holidays
    FOR SELECT TO anon, authenticated USING (true);

-- ── Defence in depth: no write grants for public roles ─────────
REVOKE INSERT, UPDATE, DELETE ON semester_config, subjects, phases,
    timetable_entries, timetable_overrides, events, holidays
    FROM anon, authenticated;

COMMIT;
