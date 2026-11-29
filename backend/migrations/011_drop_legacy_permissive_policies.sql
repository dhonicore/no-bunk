-- NoBunk V2 — Remove ALL legacy permissive policies (idempotent)
--
-- WHY THIS EXISTS:
--   004_rls_policies.sql creates ten `dev_all_*` policies with
--   FOR ALL USING (true) WITH CHECK (true), including the three user-owned
--   tables. 005 removes them, and 009 removes the shared-table ones — but
--   009 does NOT remove dev_all_users, dev_all_baselines or dev_all_records.
--   Re-running 009 after 004 is therefore NOT sufficient recovery.
--
-- WHAT THIS DOES:
--   Drops every policy in the public schema whose name begins with
--   `dev_all_` or `shared_all_`, on every table (including user tables).
--   It does not touch the correct `users_*_own`, `records_*_own`,
--   `baselines_*_own` or `shared_read_*` policies.
--
-- Safe to re-run: the second execution finds zero matching policies.
-- Apply AFTER 005 (and 009) on existing projects, or any time 004 was run.
-- Re-apply 009 afterwards only if shared_read_* policies were removed too.
--
-- VERIFY AFTER RUNNING (must return zero rows):
--   SELECT tablename, policyname FROM pg_policies
--   WHERE schemaname = 'public'
--     AND (policyname LIKE 'dev_all_%' OR policyname LIKE 'shared_all_%');
--
-- Note: this migration changes database policies only. It does not touch
-- credentials or Supabase Auth configuration.

BEGIN;

DO $$
DECLARE
    r record;
BEGIN
    FOR r IN
        SELECT schemaname, tablename, policyname
        FROM pg_policies
        WHERE schemaname = 'public'
          AND (policyname LIKE 'dev_all%'
               OR policyname LIKE 'shared_all%')
    LOOP
        EXECUTE format('DROP POLICY %I ON %I.%I',
                       r.policyname, r.schemaname, r.tablename);
        RAISE NOTICE 'Dropped legacy policy %.% on %.%',
            r.schemaname, r.policyname, r.schemaname, r.tablename;
    END LOOP;
END $$;

COMMIT;
