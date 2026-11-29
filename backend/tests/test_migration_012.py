"""Static guards for 012_hardening.sql.

These tests inspect the migration text only — no live Postgres is required.
They prevent a future edit from silently reintroducing the audit blind spots:
TRUNCATE writes, owner RLS bypass, unbounded session_count, cross-semester
subjects and SECURITY DEFINER functions with an untrusted search_path.
"""

import re
from pathlib import Path

MIGRATIONS = Path(__file__).parent.parent / "migrations"
MIGRATION = MIGRATIONS / "012_hardening.sql"
SHARED_TABLES = [
    "semester_config", "subjects", "phases", "timetable_entries",
    "timetable_overrides", "events", "holidays",
]
USER_TABLES = ["users", "attendance_records", "attendance_baselines"]
FUNC = "public.assert_subject_matches_user_semester()"


def _sql():
    assert MIGRATION.exists(), "012_hardening.sql must exist"
    return MIGRATION.read_text()


def test_migration_is_transactional():
    sql = _sql().upper()
    assert sql.count("BEGIN;") >= 1
    assert sql.count("COMMIT;") >= 1
    assert sql.index("BEGIN;") < sql.index("COMMIT;")


def test_truncate_is_revoked_from_public_roles():
    sql = _sql()
    assert ("REVOKE TRUNCATE ON ALL TABLES IN SCHEMA public "
            "FROM anon, authenticated;") in sql


def test_force_rls_on_all_user_owned_tables():
    sql = _sql()
    for table in USER_TABLES:
        assert re.search(
            rf"ALTER TABLE\s+(?:public\.)?{table}\s+FORCE ROW LEVEL SECURITY;",
            sql,
        ), table


def test_session_count_bounds_replace_the_010_constraint():
    sql = _sql()
    assert "DROP CONSTRAINT IF EXISTS attendance_records_session_count_positive;" in sql
    assert "DROP CONSTRAINT IF EXISTS attendance_records_session_count_bounds;" in sql
    assert "ADD CONSTRAINT attendance_records_session_count_bounds" in sql
    assert "CHECK (session_count BETWEEN 1 AND 4)" in sql
    assert "NOT VALID" in sql


def test_trigger_function_is_security_definer_with_pinned_search_path():
    sql = _sql()
    assert f"CREATE OR REPLACE FUNCTION {FUNC}" in sql
    assert "RETURNS trigger" in sql
    assert "LANGUAGE plpgsql" in sql
    assert "SECURITY DEFINER" in sql
    assert "SET search_path = ''" in sql


def test_trigger_function_uses_schema_qualified_table_names():
    sql = _sql()
    assert "public.users" in sql
    assert "public.subjects" in sql
    assert not re.search(r"\bFROM\s+(?:users|subjects)\b", sql, re.IGNORECASE)
    assert not re.search(r"\bJOIN\s+(?:users|subjects)\b", sql, re.IGNORECASE)


def test_function_execute_is_revoked_from_public_roles():
    sql = _sql()
    assert f"REVOKE ALL ON FUNCTION {FUNC}" in sql
    assert "FROM PUBLIC, anon, authenticated;" in sql
    statements = "\n".join(
        line for line in sql.splitlines() if not line.lstrip().startswith("--")
    )
    assert not re.search(
        r"GRANT\s+EXECUTE[^;]*\b(?:PUBLIC|anon|authenticated)\b",
        statements,
        re.IGNORECASE,
    )


def test_both_attendance_tables_get_the_guard_trigger():
    sql = _sql()
    triggers = {
        "attendance_baselines": "trg_baselines_subject_semester",
        "attendance_records": "trg_records_subject_semester",
    }
    for table, trigger in triggers.items():
        assert re.search(
            rf"DROP TRIGGER IF EXISTS {trigger} ON (?:public\.)?{table};", sql
        ), table
        assert f"CREATE TRIGGER {trigger}" in sql
        assert re.search(rf"ON (?:public\.)?{table}", sql), table
    assert sql.count("BEFORE INSERT OR UPDATE OF user_id, subject_id ON") == 2
    assert "BEFORE INSERT OR UPDATE ON" not in sql
    assert sql.count(f"FOR EACH ROW EXECUTE FUNCTION {FUNC}") == 2


def test_triggers_explain_why_public_execute_is_not_needed():
    sql = _sql()
    assert "table owner" in sql
    assert "no EXECUTE grant" in sql


def test_client_cannot_change_own_semester_via_postgrest():
    sql = _sql()
    assert "prevent_client_semester_change" in sql
    assert "BEFORE UPDATE OF semester_id ON users" in sql
    assert "request.jwt.claim.role" in sql
    assert "REVOKE ALL ON FUNCTION public.prevent_client_semester_change()" in sql


def test_user_owned_policies_are_reasserted_and_legacy_dropped():
    """012 must be a self-contained final state, safe to apply after 004."""
    sql = _sql()
    for policy in (
        "users_select_own", "users_insert_own", "users_update_own",
        "records_select_own", "records_insert_own", "records_update_own",
        "records_delete_own",
        "baselines_select_own", "baselines_insert_own", "baselines_update_own",
        "baselines_delete_own",
    ):
        assert re.search(rf'CREATE POLICY "{policy}" ON', sql), policy
    assert "policyname LIKE 'dev_all%'" in sql
    assert "policyname LIKE 'shared_all%'" in sql


def test_shared_tables_are_reasserted_select_only():
    sql = _sql()
    creates = re.findall(r"CREATE\s+POLICY[^;]+;", sql, re.IGNORECASE | re.DOTALL)
    shared_creates = [s for s in creates if "shared_read_" in s]
    assert len(shared_creates) == len(SHARED_TABLES)
    for statement in shared_creates:
        assert "FOR SELECT" in statement.upper(), statement
        assert "FOR ALL" not in statement.upper(), statement
    names = {
        "timetable_entries": "shared_read_timetable",
        "timetable_overrides": "shared_read_overrides",
    }
    for table in SHARED_TABLES:
        policy = names.get(table, f"shared_read_{table}")
        assert re.search(
            rf'CREATE POLICY "{policy}" ON (?:public\.)?{table}\b', sql
        ), table
        assert re.search(
            rf'DROP POLICY IF EXISTS "{policy}" ON (?:public\.)?{table};', sql
        ), table


def test_migration_never_creates_a_for_all_policy():
    sql = _sql()
    assert "FOR ALL" not in sql.upper()
    assert re.search(r"CREATE\s+POLICY[^;]*\bALL\b", sql, re.IGNORECASE | re.DOTALL) is None


def test_migration_is_idempotent():
    sql = _sql()
    assert f"CREATE OR REPLACE FUNCTION {FUNC}" in sql
    assert "DROP CONSTRAINT IF EXISTS" in sql
    assert "DROP TRIGGER IF EXISTS" in sql
    assert "DROP POLICY IF EXISTS" in sql
