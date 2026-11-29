-- NoBunk V2 — Security hardening: TRUNCATE, FORCE RLS, bounds and
-- cross-semester subject guard (012)
--
-- Run AFTER 008, 009, 010 and 011 in Supabase Dashboard → SQL Editor.
-- 012 is the AUTHORITATIVE production end state: it re-asserts every policy,
-- grant, bound and trigger below, so applying it last yields the intended
-- schema regardless of which earlier (or quarantined dev) migrations ran.
--
-- Closes four audit findings:
--   1. 009 revoked INSERT/UPDATE/DELETE on shared tables, but TRUNCATE was
--      never revoked. TRUNCATE is NOT subject to RLS, so any client holding
--      the publishable key could empty a shared table.
--   2. RLS on user-owned tables was enabled but not FORCED; the table owner
--      could bypass it. FORCE closes that gap on the three user tables.
--   3. 010 added only a lower bound (>= 1) on session_count. The named
--      constraint below adds the missing upper bound (<= 4) as well.
--   4. Application-level subject/semester validation could be skipped by a
--      client that writes directly through PostgREST. A BEFORE INSERT / UPDATE
--      OF user_id, subject_id trigger enforces the same invariant in the
--      database. Narrowing UPDATE to the identity columns lets service-role
--      maintenance (e.g. baseline_backfill.py setting only as_of_date on
--      legacy rows) proceed without requiring every user to carry a semester.
--
-- Safe to re-run: every object is dropped-if-exists / created-or-replaced
-- first. The whole migration is a single transaction.

BEGIN;

-- ── 1. TRUNCATE bypasses RLS: revoke it everywhere in public ─────────
REVOKE TRUNCATE ON ALL TABLES IN SCHEMA public FROM anon, authenticated;

-- ── 2. FORCE RLS on user-owned tables ────────────────────────────────
ALTER TABLE users FORCE ROW LEVEL SECURITY;
ALTER TABLE attendance_records FORCE ROW LEVEL SECURITY;
ALTER TABLE attendance_baselines FORCE ROW LEVEL SECURITY;

-- ── 3. session_count bounds ──────────────────────────────────────────
-- 010 created exactly "attendance_records_session_count_positive" with
-- CHECK (session_count >= 1). Because its name is known, replacing it with
-- the strictly stronger named constraint below is safe and idempotent.
-- NOT VALID keeps historical rows untouched (their value defaults to 1),
-- while all new/updated rows are checked.
ALTER TABLE attendance_records
    DROP CONSTRAINT IF EXISTS attendance_records_session_count_positive;
ALTER TABLE attendance_records
    DROP CONSTRAINT IF EXISTS attendance_records_session_count_bounds;
ALTER TABLE attendance_records
    ADD CONSTRAINT attendance_records_session_count_bounds
    CHECK (session_count BETWEEN 1 AND 4) NOT VALID;

-- ── 4. Cross-semester subject guard ──────────────────────────────────
-- SECURITY DEFINER with a pinned (empty) search_path: every object below is
-- schema-qualified, so no caller-controlled object can shadow a lookup.
CREATE OR REPLACE FUNCTION public.assert_subject_matches_user_semester()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
    v_user_semester_id    uuid;
    v_subject_semester_id uuid;
BEGIN
    SELECT u.semester_id
      INTO v_user_semester_id
      FROM public.users AS u
     WHERE u.id = NEW.user_id;

    IF NOT FOUND OR v_user_semester_id IS NULL THEN
        RAISE EXCEPTION 'attendance row rejected: user has no semester configured'
            USING ERRCODE = '23514';
    END IF;

    SELECT s.semester_id
      INTO v_subject_semester_id
      FROM public.subjects AS s
     WHERE s.id = NEW.subject_id;

    IF NOT FOUND OR v_subject_semester_id IS NULL
       OR v_subject_semester_id <> v_user_semester_id THEN
        RAISE EXCEPTION 'attendance row rejected: subject does not belong to the user semester'
            USING ERRCODE = '23514';
    END IF;

    RETURN NEW;
END;
$$;

-- Triggers invoke the function as the table owner, so no EXECUTE grant for
-- PUBLIC, anon or authenticated is required (and none is allowed). Only the
-- function owner (postgres) can call it directly; if an administrator ever
-- needs direct invocation, grant EXECUTE to postgres/service_role alone.
-- The owner must be able to read public.users/public.subjects despite FORCE
-- RLS; Supabase's postgres/service_role roles carry BYPASSRLS.
REVOKE ALL ON FUNCTION public.assert_subject_matches_user_semester()
    FROM PUBLIC, anon, authenticated;

-- Only a change to the identity columns can attach a row to the wrong
-- semester. UPDATE OF those columns deliberately skips unrelated column
-- writes (as_of_date, conducted, present, session_count, date, status, ...),
-- which are legitimate service-role backfills/maintenance. INSERT is always
-- checked so a new cross-semester row cannot slip through.
DROP TRIGGER IF EXISTS trg_baselines_subject_semester ON attendance_baselines;
CREATE TRIGGER trg_baselines_subject_semester
    BEFORE INSERT OR UPDATE OF user_id, subject_id ON attendance_baselines
    FOR EACH ROW EXECUTE FUNCTION public.assert_subject_matches_user_semester();

DROP TRIGGER IF EXISTS trg_records_subject_semester ON attendance_records;
CREATE TRIGGER trg_records_subject_semester
    BEFORE INSERT OR UPDATE OF user_id, subject_id ON attendance_records
    FOR EACH ROW EXECUTE FUNCTION public.assert_subject_matches_user_semester();

-- A client must not move its own row to a different semester through direct
-- PostgREST access: that would leave existing attendance rows pointing at
-- subjects from the previous semester, bypassing the invariant above.
CREATE OR REPLACE FUNCTION public.prevent_client_semester_change()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
BEGIN
    IF NEW.semester_id IS DISTINCT FROM OLD.semester_id
       AND COALESCE(current_setting('request.jwt.claim.role', true), '') <> 'service_role'
       AND session_user NOT IN ('postgres', 'service_role') THEN
        RAISE EXCEPTION 'semester_id is server-managed and cannot be changed by clients'
            USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END;
$$;

REVOKE ALL ON FUNCTION public.prevent_client_semester_change()
    FROM PUBLIC, anon, authenticated;

DROP TRIGGER IF EXISTS trg_users_semester_immutable ON users;
CREATE TRIGGER trg_users_semester_immutable
    BEFORE UPDATE OF semester_id ON users
    FOR EACH ROW EXECUTE FUNCTION public.prevent_client_semester_change();

-- ── 5. Re-assert the complete final authorization state ──────────────
-- This migration is the authoritative production end state. It removes EVERY
-- legacy permissive policy on EVERY public table — including the three
-- user-owned tables that 009 does not cover — so re-running the quarantined
-- 004 migration after 012 cannot silently leave a table exposed. It then
-- re-creates the least-privilege policies itself, independently of whether
-- 005/009/011 previously succeeded.
DO $$
DECLARE
    r record;
BEGIN
    FOR r IN
        SELECT schemaname, tablename, policyname
        FROM pg_policies
        WHERE schemaname = 'public'
          AND (policyname LIKE 'dev_all%' OR policyname LIKE 'shared_all%')
    LOOP
        EXECUTE format('DROP POLICY %I ON %I.%I',
                       r.policyname, r.schemaname, r.tablename);
    END LOOP;
END $$;

-- ── User-owned tables (restore 005's exact ownership policies) ───────
DROP POLICY IF EXISTS "users_select_own" ON users;
CREATE POLICY "users_select_own" ON users FOR SELECT USING (auth.uid() = id);
DROP POLICY IF EXISTS "users_insert_own" ON users;
CREATE POLICY "users_insert_own" ON users FOR INSERT WITH CHECK (auth.uid() = id);
DROP POLICY IF EXISTS "users_update_own" ON users;
CREATE POLICY "users_update_own" ON users
    FOR UPDATE USING (auth.uid() = id) WITH CHECK (auth.uid() = id);

DROP POLICY IF EXISTS "records_select_own" ON attendance_records;
CREATE POLICY "records_select_own" ON attendance_records FOR SELECT USING (auth.uid() = user_id);
DROP POLICY IF EXISTS "records_insert_own" ON attendance_records;
CREATE POLICY "records_insert_own" ON attendance_records FOR INSERT WITH CHECK (auth.uid() = user_id);
DROP POLICY IF EXISTS "records_update_own" ON attendance_records;
CREATE POLICY "records_update_own" ON attendance_records
    FOR UPDATE USING (auth.uid() = user_id) WITH CHECK (auth.uid() = user_id);
DROP POLICY IF EXISTS "records_delete_own" ON attendance_records;
CREATE POLICY "records_delete_own" ON attendance_records FOR DELETE USING (auth.uid() = user_id);

DROP POLICY IF EXISTS "baselines_select_own" ON attendance_baselines;
CREATE POLICY "baselines_select_own" ON attendance_baselines FOR SELECT USING (auth.uid() = user_id);
DROP POLICY IF EXISTS "baselines_insert_own" ON attendance_baselines;
CREATE POLICY "baselines_insert_own" ON attendance_baselines FOR INSERT WITH CHECK (auth.uid() = user_id);
DROP POLICY IF EXISTS "baselines_update_own" ON attendance_baselines;
CREATE POLICY "baselines_update_own" ON attendance_baselines
    FOR UPDATE USING (auth.uid() = user_id) WITH CHECK (auth.uid() = user_id);
DROP POLICY IF EXISTS "baselines_delete_own" ON attendance_baselines;
CREATE POLICY "baselines_delete_own" ON attendance_baselines FOR DELETE USING (auth.uid() = user_id);

-- ── Shared config tables are SELECT-only ─────────────────────────────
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

-- Defence in depth for the read-only tables (TRUNCATE already revoked above).
REVOKE INSERT, UPDATE, DELETE ON
    semester_config, subjects, phases,
    timetable_entries, timetable_overrides,
    events, holidays
    FROM anon, authenticated;

COMMIT;
