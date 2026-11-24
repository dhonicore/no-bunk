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
