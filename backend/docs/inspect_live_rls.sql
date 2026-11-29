-- ═══════════════════════════════════════════════════════════════════════
-- NoBunk — LIVE DATABASE SECURITY INSPECTION (100% READ-ONLY)
--
-- Run in: Supabase Dashboard → SQL Editor → New query → paste → Run.
-- Every statement below is a SELECT. Nothing is created, altered or dropped.
-- Results contain only catalog metadata (policy text, grants, column names):
-- no user rows, no credentials. Safe to paste back for analysis.
--
-- The SQL Editor session runs as `postgres`, which bypasses RLS, so it sees
-- the true policy/grant state that anon/authenticated are subject to.
--
-- Queries are ordered; each result grid is self-describing. Run all of them.
-- Q1  : migration object fingerprints (which of 001–012 actually ran)
-- Q2  : RLS enabled + FORCE + owners for every public table
-- Q3  : every policy with full USING / WITH CHECK expressions
-- Q4  : diff of live policies vs migration 012's intended end state
-- Q5  : effective table privileges for anon / authenticated (incl TRUNCATE)
-- Q6  : column-level and PUBLIC-role table grants
-- Q7  : sequence and schema-CREATE privileges (both bypass RLS)
-- Q8  : functions — SECURITY DEFINER, search_path pinning, EXECUTE grants
-- Q9  : role inheritance (pg_auth_members) for the public roles
-- Q10 : triggers on public tables (012's cross-semester guards)
-- Q11 : constraints on attendance_records (010/012 session_count bounds)
-- Q12 : legacy dev_all_*/shared_all_* policies that must not exist
--
-- INTERPRETATION KEY (expected state after 005+009+010+011+012):
--   Q1  : 010/012 rows = false today (known: session_count column absent);
--         006/007 = true; 008 = table likely absent.
--   Q2  : every table rls_enabled = true; users/attendance_records/
--         attendance_baselines rls_forced = true.
--   Q3/Q4: zero MISSING expected policies, zero UNEXPECTED policies.
--         Shared tables: only shared_read_* SELECT policies.
--         User tables: only *_own policies. baseline_as_of_review: none.
--   Q5  : shared tables → anon/auth ALL false (SELECT included: the shared
--         read policies do not require a table grant? they do — see note*);
--         user tables → SELECT/INSERT/UPDATE true, DELETE true for
--         records/baselines, TRUNCATE false everywhere.
--         * Supabase default privileges grant SELECT to anon on all public
--           tables, so shared-table SELECT may read true — that is expected.
--           INSERT/UPDATE/DELETE on shared tables must be FALSE.
--   Q6  : normally zero rows (column grants are unused); PUBLIC table
--         grants must be zero rows.
--   Q7  : anon/authenticated UPDATE on any sequence = FAIL; CREATE on
--         public schema = FAIL.
--   Q8  : assert_subject_matches_user_semester and
--         prevent_client_semester_change: security_definer = true,
--         proconfig pins search_path, anon/auth/public EXECUTE = false.
--   Q9  : anon/authenticated must not inherit any privileged role.
--   Q10 : trg_records_subject_semester, trg_baselines_subject_semester,
--         trg_users_semester_immutable present (after 012).
--   Q11 : attendance_records_session_count_bounds present (after 012).
--   Q12 : zero rows.
-- ═══════════════════════════════════════════════════════════════════════

-- ── Q1. Migration fingerprints ─────────────────────────────────────────
SELECT '010: attendance_records.session_count column' AS check_name,
       EXISTS (SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name   = 'attendance_records'
                  AND column_name  = 'session_count') AS present,
       'must be TRUE (010 applied)' AS expected
UNION ALL
SELECT '010: session_count_positive constraint',
       EXISTS (SELECT 1 FROM pg_constraint
                WHERE conname = 'attendance_records_session_count_positive'),
       '012 replaces this with _bounds'
UNION ALL
SELECT '012: session_count_bounds constraint (1..4)',
       EXISTS (SELECT 1 FROM pg_constraint
                WHERE conname = 'attendance_records_session_count_bounds'),
       'must be TRUE (012 applied)'
UNION ALL
SELECT '012: function assert_subject_matches_user_semester',
       EXISTS (SELECT 1 FROM pg_proc p
                 JOIN pg_namespace n ON n.oid = p.pronamespace
                WHERE n.nspname = 'public'
                  AND p.proname = 'assert_subject_matches_user_semester'),
       'must be TRUE (012 applied)'
UNION ALL
SELECT '012: function prevent_client_semester_change',
       EXISTS (SELECT 1 FROM pg_proc p
                 JOIN pg_namespace n ON n.oid = p.pronamespace
                WHERE n.nspname = 'public'
                  AND p.proname = 'prevent_client_semester_change'),
       'must be TRUE (012 applied)'
UNION ALL
SELECT '006: attendance_baselines.as_of_date column',
       EXISTS (SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name   = 'attendance_baselines'
                  AND column_name  = 'as_of_date'),
       'TRUE observed via PostgREST'
UNION ALL
SELECT '007: timetable_overrides.subject_id column',
       EXISTS (SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name   = 'timetable_overrides'
                  AND column_name  = 'subject_id'),
       'TRUE observed via PostgREST'
UNION ALL
SELECT '008: baseline_as_of_review table',
       EXISTS (SELECT 1 FROM pg_class c
                 JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relname = 'baseline_as_of_review'),
       'PostgREST said PGRST205 — confirm here'
UNION ALL
SELECT '001: update_updated_at function',
       EXISTS (SELECT 1 FROM pg_proc p
                 JOIN pg_namespace n ON n.oid = p.pronamespace
                WHERE n.nspname = 'public' AND p.proname = 'update_updated_at'),
       'TRUE = base schema present'
ORDER BY 1;

-- ── Q2. RLS enabled / FORCE / owner / policy count, every public table ─
SELECT c.relname                                        AS table_name,
       c.relrowsecurity                                 AS rls_enabled,
       c.relforcerowsecurity                            AS rls_forced,
       pg_get_userbyid(c.relowner)                      AS owner,
       (SELECT count(*) FROM pg_policy pol
         WHERE pol.polrelid = c.oid)                     AS policy_count
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
ORDER BY c.relname;

-- ── Q3. Every policy with full expressions ─────────────────────────────
SELECT schemaname, tablename, policyname,
       permissive, roles, cmd,
       qual, with_check
FROM pg_policies
WHERE schemaname = 'public'
ORDER BY tablename, policyname;

-- ── Q4. Live policies vs migration 012 intended end state ──────────────
WITH expected (tablename, policyname) AS (
    VALUES
      ('users',               'users_select_own'),
      ('users',               'users_insert_own'),
      ('users',               'users_update_own'),
      ('attendance_records',  'records_select_own'),
      ('attendance_records',  'records_insert_own'),
      ('attendance_records',  'records_update_own'),
      ('attendance_records',  'records_delete_own'),
      ('attendance_baselines','baselines_select_own'),
      ('attendance_baselines','baselines_insert_own'),
      ('attendance_baselines','baselines_update_own'),
      ('attendance_baselines','baselines_delete_own'),
      ('semester_config',     'shared_read_semester_config'),
      ('subjects',            'shared_read_subjects'),
      ('phases',              'shared_read_phases'),
      ('timetable_entries',   'shared_read_timetable'),
      ('timetable_overrides', 'shared_read_overrides'),
      ('events',              'shared_read_events'),
      ('holidays',            'shared_read_holidays')
),
actual AS (
    SELECT tablename, policyname FROM pg_policies WHERE schemaname = 'public'
)
SELECT 'MISSING (expected by 012, absent live)' AS issue,
       e.tablename, e.policyname
FROM expected e
LEFT JOIN actual a ON a.tablename = e.tablename AND a.policyname = e.policyname
WHERE a.policyname IS NULL
UNION ALL
SELECT 'UNEXPECTED (live, not in 012 state)',
       a.tablename, a.policyname
FROM actual a
LEFT JOIN expected e ON e.tablename = a.tablename AND e.policyname = a.policyname
WHERE e.policyname IS NULL
ORDER BY 1, 2, 3;
-- Zero rows = live policy set exactly matches 012.

-- ── Q5. Effective table privileges (grants ∩ RLS is separate) ──────────
SELECT c.relname AS table_name,
       has_table_privilege('anon',          c.oid, 'SELECT')   AS anon_sel,
       has_table_privilege('anon',          c.oid, 'INSERT')   AS anon_ins,
       has_table_privilege('anon',          c.oid, 'UPDATE')   AS anon_upd,
       has_table_privilege('anon',          c.oid, 'DELETE')   AS anon_del,
       has_table_privilege('anon',          c.oid, 'TRUNCATE') AS anon_trunc,
       has_table_privilege('authenticated', c.oid, 'SELECT')   AS auth_sel,
       has_table_privilege('authenticated', c.oid, 'INSERT')   AS auth_ins,
       has_table_privilege('authenticated', c.oid, 'UPDATE')   AS auth_upd,
       has_table_privilege('authenticated', c.oid, 'DELETE')   AS auth_del,
       has_table_privilege('authenticated', c.oid, 'TRUNCATE') AS auth_trunc,
       has_table_privilege('service_role',  c.oid, 'TRUNCATE') AS svc_trunc
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
ORDER BY c.relname;
-- After 012: every *_trunc = false; shared tables ins/upd/del = false;
-- user tables sel/ins/upd = true, records/baselines del = true.
-- (users.del may be true from default grants — harmless: no DELETE policy
--  exists on users, so RLS still denies the operation.)

-- ── Q6. Column-level grants and PUBLIC-role table grants ──────────────
SELECT 'column_grant' AS grant_kind,
       table_name, column_name, grantee, privilege_type
FROM information_schema.column_privileges
WHERE table_schema = 'public'
  AND grantee IN ('anon', 'authenticated', 'service_role', 'PUBLIC')
UNION ALL
SELECT 'table_grant_to_PUBLIC', table_name, NULL, grantee, privilege_type
FROM information_schema.role_table_grants
WHERE table_schema = 'public' AND grantee = 'PUBLIC'
ORDER BY 1, 2, 3, 4, 5;
-- Expected: zero rows.

-- ── Q7. Sequences and schema CREATE (both bypass RLS) ──────────────────
SELECT 'sequence' AS kind,
       c.relname AS object_name,
       has_sequence_privilege('anon',          c.oid, 'USAGE')  AS anon_usage,
       has_sequence_privilege('anon',          c.oid, 'UPDATE') AS anon_update,
       has_sequence_privilege('authenticated', c.oid, 'UPDATE') AS auth_update
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind = 'S'
UNION ALL
SELECT 'schema',
       'public',
       has_schema_privilege('anon',          'public', 'CREATE'),
       has_schema_privilege('authenticated', 'public', 'CREATE'),
       false
ORDER BY 1, 2;
-- Expected: anon_update/auth_update = false; schema CREATE = false.

-- ── Q8. Functions: SECURITY DEFINER, search_path, EXECUTE grants ───────
SELECT n.nspname || '.' || p.proname AS function_name,
       p.prosecdef                   AS security_definer,
       COALESCE(array_to_string(p.proconfig, ', '), '<none>') AS proconfig,
       has_function_privilege('anon',          p.oid, 'EXECUTE') AS anon_exec,
       has_function_privilege('authenticated', p.oid, 'EXECUTE') AS auth_exec,
       CASE WHEN p.proacl IS NULL THEN true          -- default: PUBLIC may execute
            ELSE EXISTS (SELECT 1 FROM aclexplode(p.proacl) a
                          WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE')
       END AS public_exec
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'public'
ORDER BY 1;
-- 012 functions: security_definer = true, proconfig must contain
-- search_path=, anon_exec/auth_exec/public_exec = false.

-- ── Q9. Role inheritance for the public-facing roles ───────────────────
SELECT m.member::regrole::text AS member_role,
       m.roleid::regrole::text AS inherits_role,
       r.rolbypassrls          AS inherited_role_bypasses_rls,
       r.rolsuper              AS inherited_role_is_superuser
FROM pg_auth_members m
JOIN pg_roles r ON r.oid = m.roleid
WHERE m.member::regrole::text IN ('anon', 'authenticated', 'service_role')
ORDER BY 1, 2;
-- Expected: anon/authenticated inherit nothing privileged. service_role
-- inheriting a role with BYPASSRLS is normal Supabase behaviour.

-- ── Q10. Triggers on public tables ─────────────────────────────────────
SELECT c.relname AS table_name,
       t.tgname  AS trigger_name,
       pg_get_triggerdef(t.oid) AS definition
FROM pg_trigger t
JOIN pg_class c    ON c.oid = t.tgrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND NOT t.tgisinternal
ORDER BY 1, 2;
-- After 012 expect: trg_records_subject_semester,
-- trg_baselines_subject_semester, trg_users_semester_immutable,
-- plus the updated_at triggers from 001.

-- ── Q11. Constraints on attendance_records ─────────────────────────────
SELECT conname,
       pg_get_constraintdef(oid) AS definition,
       convalidated              AS validated
FROM pg_constraint
WHERE conrelid = 'public.attendance_records'::regclass
ORDER BY conname;
-- After 012: attendance_records_session_count_bounds CHECK (1..4) NOT VALID.

-- ── Q12. Legacy permissive policies (must be zero rows) ────────────────
SELECT tablename, policyname
FROM pg_policies
WHERE schemaname = 'public'
  AND (policyname LIKE 'dev_all%' OR policyname LIKE 'shared_all%')
ORDER BY tablename, policyname;

-- ═══════════════════════════════════════════════════════════════════════
-- End of inspection. No statements above modify the database.
-- Paste all 12 result grids back for the migration-status verdict and
-- the safe migration plan (Phase 3 continues only after your approval).
-- ═══════════════════════════════════════════════════════════════════════
