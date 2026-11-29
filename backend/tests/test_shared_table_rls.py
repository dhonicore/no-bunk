"""Static guard: shared config tables must be SELECT-only for public roles.

Migration 005 intentionally granted `FOR ALL` on shared tables so the app
could read them. That also left them writable through Supabase's PostgREST
API with the public anon key. Migration 009 must close those writes without
breaking reads.
"""

import re
from pathlib import Path

MIGRATIONS = Path(__file__).parent.parent / "migrations"
SHARED_TABLES = [
    "semester_config", "subjects", "phases", "timetable_entries",
    "timetable_overrides", "events", "holidays",
]


def test_migration_009_exists():
    assert (MIGRATIONS / "009_shared_tables_read_only.sql").exists()


def test_no_for_all_policies_on_shared_tables_in_final_state():
    sql = (MIGRATIONS / "009_shared_tables_read_only.sql").read_text()
    creates = re.findall(r"CREATE\s+POLICY[^;]+;", sql, re.IGNORECASE | re.DOTALL)
    assert len(creates) == len(SHARED_TABLES)
    for statement in creates:
        assert "FOR SELECT" in statement.upper(), statement
        assert "FOR ALL" not in statement.upper(), statement


def test_every_shared_table_has_a_select_policy():
    sql = (MIGRATIONS / "009_shared_tables_read_only.sql").read_text()
    names = {
        "timetable_entries": "shared_read_timetable",
        "timetable_overrides": "shared_read_overrides",
    }
    for table in SHARED_TABLES:
        policy = names.get(table, f"shared_read_{table}")
        assert f'CREATE POLICY "{policy}" ON {table}' in sql


def test_write_grants_revoked_from_public_roles():
    sql = (MIGRATIONS / "009_shared_tables_read_only.sql").read_text()
    assert "REVOKE INSERT, UPDATE, DELETE" in sql
    assert "FROM anon, authenticated" in sql


def test_dev_migration_warns_against_production_use():
    sql = (MIGRATIONS / "004_rls_policies.sql").read_text()
    assert "DEV ONLY" in sql
    assert "NEVER RUN THIS ON PRODUCTION" in sql


def test_dev_migration_is_guarded_and_transactional():
    sql = (MIGRATIONS / "004_rls_policies.sql").read_text()
    assert "nobunk.allow_dev_migration" in sql
    assert "RAISE EXCEPTION" in sql
    assert sql.upper().count("BEGIN;") >= 1
    assert "COMMIT;" in sql.upper()
    assert "Run 011_drop_legacy_permissive_policies.sql" in sql


def test_full_reset_migration_is_guarded():
    sql = (MIGRATIONS / "000_full_reset.sql").read_text()
    assert "nobunk.allow_full_reset" in sql
    assert "RAISE EXCEPTION" in sql
    assert "COMMIT;" in sql.upper()


def test_production_migration_never_grants_shared_writes():
    sql = (MIGRATIONS / "005_rls_production.sql").read_text()
    shared = sql.split("STEP 3: PUBLIC/SHARED TABLES", 1)[1]
    assert "FOR ALL" not in shared.upper()
    assert shared.count("FOR SELECT") == len(SHARED_TABLES)


def test_production_migration_is_transactional_and_idempotent():
    sql = (MIGRATIONS / "005_rls_production.sql").read_text()
    upper = sql.upper()
    assert upper.count("BEGIN;") >= 1
    assert upper.count("COMMIT;") >= 1
    assert upper.index("BEGIN;") < upper.index("COMMIT;")

    creates = re.findall(
        r'CREATE\s+POLICY\s+"([^"]+)"\s+ON\s+(\w+)', sql, re.IGNORECASE
    )
    assert len(creates) == 18
    for name, table in creates:
        assert re.search(
            rf'DROP\s+POLICY\s+IF\s+EXISTS\s+"{re.escape(name)}"\s+ON\s+{re.escape(table)}\s*;',
            sql,
            re.IGNORECASE,
        ), (name, table)
