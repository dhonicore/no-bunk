#!/usr/bin/env python3
"""Verify migration inventory integrity without touching a database.

The Supabase SQL Editor has no built-in migration ledger, so this script is
the repository-side guard for the authoritative sequence. It detects:

  * missing, duplicated or out-of-order migrations;
  * unexpected migration files (a new file must be added to the manifest);
  * quarantined destructive/dev scripts that lost their opt-in guard;
  * production migrations that lost their transaction wrapper;
  * loss of the authoritative final-state re-assertion in the last migration.

This does NOT prove which migrations were applied to a deployed database.
Use scripts/verify_rls_policies.py against the live catalog for that.

Exit codes: 0 = consistent, 1 = integrity problems found.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "backend" / "migrations"

# Authoritative, ordered inventory. kind controls which structural checks apply.
MANIFEST: dict[str, str] = {
    "000_full_reset.sql": "destructive",
    "001_initial_schema.sql": "schema",
    "002_dev_seed.sql": "dev",
    "003_timetable_seed.sql": "dev",
    "004_rls_policies.sql": "dev",
    "005_rls_production.sql": "policy",
    "006_baseline_as_of_date.sql": "schema",
    "007_cancel_subject_override.sql": "data",
    "008_baseline_as_of_review.sql": "schema",
    "009_shared_tables_read_only.sql": "policy",
    "010_record_session_count.sql": "schema",
    "011_drop_legacy_permissive_policies.sql": "recovery",
    "012_hardening.sql": "final",
    "013_record_session_index.sql": "schema",
    "014_database_boundary_rules.sql": "final",
}

GUARD_SETTINGS = {
    "000_full_reset.sql": "nobunk.allow_full_reset",
    "002_dev_seed.sql": "nobunk.allow_dev_seed",
    "003_timetable_seed.sql": "nobunk.allow_dev_seed",
    "004_rls_policies.sql": "nobunk.allow_dev_migration",
}


def check(directory: Path = MIGRATIONS) -> list[str]:
    """Return a sorted list of integrity problems (empty means consistent)."""
    problems: list[str] = []
    if not directory.is_dir():
        return [f"migration directory missing: {directory}"]

    actual = {p.name for p in directory.glob("*.sql")}
    expected = set(MANIFEST)

    for name in sorted(expected - actual):
        problems.append(f"missing migration: {name}")
    for name in sorted(actual - expected):
        problems.append(f"unexpected migration (add to MANIFEST): {name}")

    numbers = [int(m.group(1)) for name in actual
               if (m := re.match(r"^(\d{3})_", name))]
    if len(numbers) != len(set(numbers)):
        problems.append("duplicate migration numbers")
    expected_numbers = list(range(len(MANIFEST)))
    if sorted(numbers) != expected_numbers:
        problems.append(
            f"out-of-order or gapped migration numbers: {sorted(numbers)}"
        )

    for name in sorted(expected & actual):
        text = (directory / name).read_text(encoding="utf-8", errors="replace")
        kind = MANIFEST[name]

        if name in GUARD_SETTINGS:
            setting = GUARD_SETTINGS[name]
            guard = f"current_setting('{setting}', true)"
            if guard not in text or "RAISE EXCEPTION" not in text:
                problems.append(f"{name}: missing fail-closed dev/destructive guard")

        if kind != "destructive":
            if not re.search(r"^BEGIN;\s*$", text, re.MULTILINE):
                problems.append(f"{name}: missing BEGIN transaction")
            if not re.search(r"^COMMIT;\s*$", text, re.MULTILINE):
                problems.append(f"{name}: missing COMMIT transaction")

        # 010 must be genuinely idempotent, not just claim to be.
        if name == "010_record_session_count.sql":
            if "DROP CONSTRAINT IF EXISTS attendance_records_session_count_positive" not in text:
                problems.append(f"{name}: constraint add is not idempotent")

        # 013 must be safe to re-run and must swap the key, not merely add a
        # column. These markers are the contract the runbook verifies.
        if name == "013_record_session_index.sql":
            for marker in (
                "ADD COLUMN IF NOT EXISTS session_index",
                "DROP CONSTRAINT IF EXISTS attendance_records_user_subject_date_slot_key",
                "UNIQUE (user_id, subject_id, date, session_index)",
                "attendance_records_session_index_bounds",
                "NOT VALID",
            ):
                if marker not in text:
                    problems.append(f"{name}: missing 013 marker {marker!r}")

        # The final migration must be self-contained: drop every permissive
        # policy on every table and re-create the user-scoped policies, so a
        # later re-run of 004 cannot silently reopen user tables.
        if name == "012_hardening.sql":
            for marker in (
                "AUTHORITATIVE production end state",
                "policyname LIKE 'dev_all%'",
                "FORCE ROW LEVEL SECURITY",
                "users_select_own",
                "records_delete_own",
                "baselines_delete_own",
                "prevent_client_semester_change",
                "shared_read_holidays",
            ):
                if marker not in text:
                    problems.append(f"{name}: missing final-state marker {marker!r}")

        if name == "014_database_boundary_rules.sql":
            for marker in (
                "validate_attendance_record",
                "validate_attendance_baseline",
                "validate_user_profile",
                "nobunk_session_count",
                "nobunk_scheduled_count_through",
                "REVOKE DELETE ON attendance_baselines",
                "users_attendance_target_allowed",
                "attendance_records_status_not_cancelled",
            ):
                if marker not in text:
                    problems.append(f"{name}: missing boundary marker {marker!r}")

    return sorted(set(problems))


def main() -> int:
    problems = check()
    if problems:
        print("Migration integrity FAILED:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print(
        f"Migration integrity passed: {len(MANIFEST)} migrations in authoritative "
        "order; guards, transactions and final-state re-assertion present."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
