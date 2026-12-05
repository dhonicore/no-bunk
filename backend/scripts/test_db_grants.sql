-- Test-only grants applied AFTER migrations. Supabase projects ship these
-- table grants by default; RLS policies are what actually restrict rows.
-- NEVER run against a real Supabase project.

GRANT SELECT, INSERT, UPDATE, DELETE ON
    users, attendance_records
    TO authenticated;

-- Baselines are insert/update only: deleting one would silently re-count
-- records it covers. 014 revokes DELETE; keep the test grants consistent.
GRANT SELECT, INSERT, UPDATE ON attendance_baselines TO authenticated;
REVOKE DELETE ON attendance_baselines FROM anon, authenticated;

-- Supabase grants anon SELECT on public tables by default; RLS policies
-- (which target authenticated ownership) still return zero rows.
GRANT SELECT ON users, attendance_records, attendance_baselines TO anon;

GRANT SELECT ON
    semester_config, subjects, phases, timetable_entries,
    timetable_overrides, events, holidays
    TO anon, authenticated;

GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO authenticated;

DO $$
BEGIN
    IF to_regclass('public.schema_capabilities') IS NOT NULL THEN
        EXECUTE 'GRANT SELECT ON public.schema_capabilities TO anon, authenticated';
        EXECUTE 'REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.schema_capabilities FROM anon, authenticated';
    END IF;
END $$;

-- Restored dumps with --no-acl lose the 012/014 function REVOKEs. Public
-- functions are trigger helpers only; no client needs EXECUTE.
DO $$
DECLARE
    r record;
BEGIN
    FOR r IN
        SELECT p.oid::regprocedure AS signature
        FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname = 'public'
    LOOP
        EXECUTE format(
            'REVOKE ALL ON FUNCTION %s FROM PUBLIC, anon, authenticated',
            r.signature
        );
    END LOOP;
END $$;
