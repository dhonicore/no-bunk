-- Test-only grants applied AFTER migrations. Supabase projects ship these
-- table grants by default; RLS policies are what actually restrict rows.
-- NEVER run against a real Supabase project.

GRANT SELECT, INSERT, UPDATE, DELETE ON
    users, attendance_records, attendance_baselines
    TO authenticated;

GRANT SELECT ON
    semester_config, subjects, phases, timetable_entries,
    timetable_overrides, events, holidays
    TO anon, authenticated;

GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO authenticated;
