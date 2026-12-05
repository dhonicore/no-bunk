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
