"""
NoBunk V2 — RLS Migration Policy Tests (static guards)

Parses backend/migrations/005_rls_production.sql and asserts the
security contract, so a future migration edit cannot silently reopen
user data:

- users / attendance_records / attendance_baselines: every policy must
  gate on auth.uid(); none may use USING (true) / WITH CHECK (true).
- The dev open-access policies from 004 must be dropped.
- Shared tables (subjects, semester_config, phases, timetable_entries,
  timetable_overrides, events, holidays) must stay readable.

Usage:
    python -m tests.test_rls_policies
"""

import re
from pathlib import Path

MIGRATION = Path(__file__).parent.parent / "migrations" / "005_rls_production.sql"

USER_TABLES = ["users", "attendance_records", "attendance_baselines"]
SHARED_TABLES = [
    "semester_config",
    "subjects",
    "phases",
    "timetable_entries",
    "timetable_overrides",
    "events",
    "holidays",
]


def _load() -> str:
    assert MIGRATION.exists(), f"migration missing: {MIGRATION}"
    return MIGRATION.read_text()


def _policy_blocks(sql: str) -> list[tuple[str, str]]:
    """Return (table, full CREATE POLICY statement) pairs."""
    blocks = []
    for m in re.finditer(
        r"CREATE POLICY\s+\"([^\"]+)\"\s+ON\s+(\w+)\s+(.*?);",
        sql,
        re.IGNORECASE | re.DOTALL,
    ):
        _name, table, body = m.group(1), m.group(2), m.group(3)
        blocks.append((table, body))
    return blocks


def _norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def test_migration_file_exists():
    assert MIGRATION.exists()
    print("  OK  005_rls_production.sql exists")


def test_user_tables_gated_on_auth_uid():
    """Every user-table policy must reference auth.uid()."""
    blocks = _policy_blocks(_load())
    by_table: dict[str, list[str]] = {}
    for table, body in blocks:
        by_table.setdefault(table, []).append(body)

    for table in USER_TABLES:
        assert table in by_table, f"no policies defined for {table}"
        # users: select/insert/update; records/baselines: + delete
        assert len(by_table[table]) >= 3, f"too few policies for {table}"
        for body in by_table[table]:
            assert "auth.uid()" in body, f"policy on {table} missing auth.uid(): {body[:80]}"
    print("  OK  All user-table policies gate on auth.uid()")


def test_user_tables_have_no_open_policies():
    """No USING (true) / WITH CHECK (true) on user-owned tables."""
    blocks = _policy_blocks(_load())
    for table, body in blocks:
        if table in USER_TABLES:
            norm = _norm_ws(body)
            assert "using (true)" not in norm, f"open USING on {table}: {body[:80]}"
            assert "with check (true)" not in norm, f"open WITH CHECK on {table}: {body[:80]}"
    print("  OK  No open policies on user-owned tables")


def test_dev_policies_dropped():
    """All dev_all_* policies from 004 must be dropped first."""
    sql = _load()
    for table in USER_TABLES + SHARED_TABLES:
        assert f'"dev_all_' in sql, "migration must reference dev policies to drop them"
        break
    for name in [
        "dev_all_users", "dev_all_records", "dev_all_baselines",
        "dev_all_semester_config", "dev_all_subjects", "dev_all_phases",
        "dev_all_timetable", "dev_all_overrides", "dev_all_events",
        "dev_all_holidays",
    ]:
        assert f'DROP POLICY IF EXISTS "{name}"' in sql, f"missing DROP for {name}"
    print("  OK  All dev open-access policies are dropped")


def test_shared_tables_stay_readable():
    """Shared tables keep permissive policies (app needs them without auth scoping)."""
    blocks = _policy_blocks(_load())
    tables_with_policies = {t for t, _ in blocks}
    for table in SHARED_TABLES:
        assert table in tables_with_policies, f"no policy keeps {table} readable"
    print("  OK  Shared tables stay readable")


def test_user_insert_policies_check_owner():
    """INSERT policies on user tables must WITH CHECK the owner column."""
    blocks = _policy_blocks(_load())
    for table, body in blocks:
        if table in USER_TABLES and "for insert" in body.lower():
            norm = _norm_ws(body)
            assert "with check" in norm, f"INSERT policy on {table} missing WITH CHECK"
            assert "auth.uid()" in body, f"INSERT policy on {table} missing auth.uid()"
    print("  OK  INSERT policies check row ownership")
