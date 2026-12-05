#!/usr/bin/env python3
"""Check deployed schema capabilities against this release's requirements.

This is the CI/deployment gate for schema compatibility. It reads the real
catalog (not PostgREST's cache) and fails when a REQUIRED object is missing.
Migration 013 (per-slot attendance) is optional for this release: its absence
is reported as a warning unless ``--require-013`` is passed, which is what a
post-migration verification job should use.

Usage:
    SUPABASE_DB_URL='postgresql://...' python backend/scripts/check_schema_readiness.py
    SUPABASE_DB_URL='postgresql://...' python backend/scripts/check_schema_readiness.py --require-013

Exit codes: 0 = compatible, 1 = required mismatch (or 013 required but absent).
The DSN is never printed.
"""

from __future__ import annotations

import argparse
import os
import sys

REQUIRED_COLUMNS = {
    ("users", "semester_id"),
    ("attendance_baselines", "as_of_date"),
    ("attendance_records", "session_count"),
}
REQUIRED_CONSTRAINTS = {
    "attendance_records_session_count_bounds",
}
REQUIRED_FUNCTIONS = {
    "assert_subject_matches_user_semester",
    "prevent_client_semester_change",
}
REQUIRED_TRIGGERS = {
    "trg_baselines_subject_semester",
    "trg_records_subject_semester",
    "trg_users_semester_immutable",
}
BOUNDARY_FUNCTIONS = {
    "nobunk_session_count",
    "nobunk_scheduled_count_through",
    "validate_attendance_record",
    "validate_attendance_baseline",
    "validate_user_profile",
}
BOUNDARY_TRIGGERS = {
    "trg_records_validate",
    "trg_baselines_validate",
    "trg_users_validate_profile",
}
BOUNDARY_CONSTRAINTS = {
    "users_attendance_target_allowed",
    "attendance_records_status_not_cancelled",
}
OPTIONAL_013_COLUMN = ("attendance_records", "session_index")
OPTIONAL_013_CONSTRAINT = "attendance_records_user_subject_date_slot_key"
OPTIONAL_013_BOUNDS = "attendance_records_session_index_bounds"


def _fetch(dsn: str) -> dict:
    import psycopg

    with psycopg.connect(dsn, connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT table_name, column_name
                FROM information_schema.columns
                WHERE table_schema = 'public'
                """
            )
            columns = {(r[0], r[1]) for r in cur.fetchall()}

            cur.execute(
                """
                SELECT c.relname, con.conname, pg_get_constraintdef(con.oid)
                FROM pg_constraint con
                JOIN pg_class c ON c.oid = con.conrelid
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public'
                """
            )
            constraints = {r[1]: (r[0], r[2]) for r in cur.fetchall()}

            cur.execute(
                """
                SELECT p.proname
                FROM pg_proc p
                JOIN pg_namespace n ON n.oid = p.pronamespace
                WHERE n.nspname = 'public'
                """
            )
            functions = {r[0] for r in cur.fetchall()}

            cur.execute(
                """
                SELECT t.tgname
                FROM pg_trigger t
                JOIN pg_class c ON c.oid = t.tgrelid
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND NOT t.tgisinternal
                """
            )
            triggers = {r[0] for r in cur.fetchall()}

            cur.execute(
                """
                SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
                """
            )
            rls = {r[0]: (bool(r[1]), bool(r[2])) for r in cur.fetchall()}

            cur.execute(
                """
                SELECT table_name, grantee, privilege_type
                FROM information_schema.table_privileges
                WHERE table_schema = 'public'
                  AND table_name = 'attendance_baselines'
                """
            )
            baseline_grants = [
                (r[1], str(r[2]).upper()) for r in cur.fetchall()
            ]

            cur.execute("SELECT to_regclass('public.schema_capabilities')")
            capabilities = set()
            if cur.fetchone()[0] is not None:
                cur.execute(
                    """
                    SELECT capability FROM schema_capabilities
                    WHERE capability = 'database_boundary_rules'
                    """
                )
                capabilities = {r[0] for r in cur.fetchall()}
    return {
        "columns": columns,
        "constraints": constraints,
        "functions": functions,
        "triggers": triggers,
        "rls": rls,
        "baseline_grants": baseline_grants,
        "capabilities": capabilities,
    }


def check(state: dict, require_013: bool, require_014: bool = False) -> tuple[list[str], list[str]]:
    failures: list[str] = []
    warnings: list[str] = []

    for table, column in sorted(REQUIRED_COLUMNS):
        if (table, column) not in state["columns"]:
            failures.append(f"required column missing: {table}.{column}")

    for name in sorted(REQUIRED_CONSTRAINTS):
        if name not in state["constraints"]:
            failures.append(f"required constraint missing: {name}")

    for name in sorted(REQUIRED_FUNCTIONS):
        if name not in state["functions"]:
            failures.append(f"required function missing: public.{name}")

    for name in sorted(REQUIRED_TRIGGERS):
        if name not in state["triggers"]:
            failures.append(f"required trigger missing: {name}")

    for table in ("users", "attendance_records", "attendance_baselines"):
        enabled, forced = state["rls"].get(table, (False, False))
        if not enabled:
            failures.append(f"RLS is not enabled on {table}")
        elif not forced:
            failures.append(f"FORCE RLS is not enabled on {table}")

    has_slot = OPTIONAL_013_COLUMN in state["columns"]
    has_slot_key = OPTIONAL_013_CONSTRAINT in state["constraints"]
    has_slot_bounds = OPTIONAL_013_BOUNDS in state["constraints"]
    if has_slot and not (has_slot_key and has_slot_bounds):
        failures.append(
            "013 is partially applied: session_index exists but its unique key "
            "or bounds constraint is missing"
        )
    if not has_slot:
        message = (
            "013 not applied: attendance_records.session_index is missing; "
            "per-slot attendance is disabled (aggregate path remains compatible)"
        )
        if require_013:
            failures.append(message)
        else:
            warnings.append(message)

    missing_boundary = []
    missing_boundary.extend(
        f"function public.{name}" for name in sorted(
            BOUNDARY_FUNCTIONS - state["functions"])
    )
    missing_boundary.extend(
        f"trigger {name}" for name in sorted(
            BOUNDARY_TRIGGERS - state["triggers"])
    )
    missing_boundary.extend(
        f"constraint {name}" for name in sorted(
            BOUNDARY_CONSTRAINTS - set(state["constraints"]))
    )
    if "database_boundary_rules" not in state["capabilities"]:
        missing_boundary.append("capability database_boundary_rules")
    if missing_boundary:
        message = (
            "014 not fully applied: " + ", ".join(missing_boundary)
            + " (application validation remains, but direct PostgREST writes "
              "are not fully constrained)"
        )
        if require_014:
            failures.append(message)
        else:
            warnings.append(message)

    if any(
        grantee in ("anon", "authenticated", "PUBLIC")
        and privilege == "DELETE"
        for grantee, privilege in state["baseline_grants"]
    ):
        failures.append(
            "attendance_baselines: DELETE must not be granted to public roles"
        )

    return failures, warnings


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--require-013",
        action="store_true",
        help="fail when migration 013 is not applied (post-migration verification)",
    )
    parser.add_argument(
        "--require-014",
        action="store_true",
        help="fail when migration 014 database-boundary rules are not applied",
    )
    args = parser.parse_args()

    dsn = os.environ.get("SUPABASE_DB_URL")
    if not dsn:
        print("Schema readiness FAILED: SUPABASE_DB_URL is not configured (fail closed).")
        return 1
    try:
        state = _fetch(dsn)
    except Exception as exc:  # noqa: BLE001 - never print the DSN
        print(f"Schema readiness FAILED: could not inspect database ({type(exc).__name__}).")
        return 1

    failures, warnings = check(state, args.require_013, args.require_014)
    if failures:
        print("Schema readiness FAILED:")
        for item in failures:
            print(f"  - {item}")
        for item in warnings:
            print(f"  - WARNING: {item}")
        return 1
    if warnings:
        print("Schema readiness PASSED with warnings:")
        for item in warnings:
            print(f"  - {item}")
        return 0
    print("Schema readiness passed: required objects and migration 013 are present.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
