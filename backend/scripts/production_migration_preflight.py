#!/usr/bin/env python3
"""Read-only production preflight for migrations 013 and 014.

Prints schema capabilities, constraint/trigger/policy inventory and data
quality counts. Never prints student rows, emails, names or the DSN.

Usage:
    SUPABASE_DB_URL='postgresql://...' python backend/scripts/production_migration_preflight.py
    SUPABASE_DB_URL='...' python ... --fail-on-blockers
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import psycopg


def _scalar(cur, sql: str, params=None):
    cur.execute(sql, params or ())
    row = cur.fetchone()
    return row[0] if row else None


def _rows(cur, sql: str, params=None):
    cur.execute(sql, params or ())
    return cur.fetchall()


def collect(dsn: str) -> dict:
    with psycopg.connect(dsn, connect_timeout=15) as conn:
        with conn.cursor() as cur:
            cur.execute("SET statement_timeout = '30s'")
            cur.execute(
                """
                CREATE OR REPLACE FUNCTION pg_temp.safe_date(p text)
                RETURNS date LANGUAGE plpgsql AS $$
                BEGIN
                    RETURN p::date;
                EXCEPTION WHEN others THEN
                    RETURN NULL;
                END;
                $$
                """
            )

            columns = {
                (r[0], r[1])
                for r in _rows(
                    cur,
                    """
                    SELECT table_name, column_name
                    FROM information_schema.columns
                    WHERE table_schema = 'public'
                    """,
                )
            }
            tables = {
                r[0]
                for r in _rows(
                    cur,
                    """
                    SELECT c.relname
                    FROM pg_class c
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
                    """,
                )
            }
            constraints = [
                {"table": r[0], "name": r[1], "definition": r[2]}
                for r in _rows(
                    cur,
                    """
                    SELECT c.relname, con.conname, pg_get_constraintdef(con.oid)
                    FROM pg_constraint con
                    JOIN pg_class c ON c.oid = con.conrelid
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'public'
                    ORDER BY c.relname, con.conname
                    """,
                )
            ]
            triggers = [
                {"table": r[0], "name": r[1], "definition": r[2]}
                for r in _rows(
                    cur,
                    """
                    SELECT c.relname, t.tgname, pg_get_triggerdef(t.oid)
                    FROM pg_trigger t
                    JOIN pg_class c ON c.oid = t.tgrelid
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'public' AND NOT t.tgisinternal
                    ORDER BY c.relname, t.tgname
                    """,
                )
            ]
            functions = {
                r[0]
                for r in _rows(
                    cur,
                    """
                    SELECT p.proname
                    FROM pg_proc p
                    JOIN pg_namespace n ON n.oid = p.pronamespace
                    WHERE n.nspname = 'public'
                    """,
                )
            }
            policies = [
                {"table": r[0], "name": r[1], "cmd": r[2], "roles": r[3]}
                for r in _rows(
                    cur,
                    """
                    SELECT tablename, policyname, cmd, roles::text
                    FROM pg_policies
                    WHERE schemaname = 'public'
                    ORDER BY tablename, policyname
                    """,
                )
            ]
            legacy_policies = [
                p for p in policies
                if p["name"].startswith("dev_all") or p["name"].startswith("shared_all")
            ]
            baseline_delete_grants = [
                {"grantee": r[0], "privilege": r[1]}
                for r in _rows(
                    cur,
                    """
                    SELECT grantee, privilege_type
                    FROM information_schema.table_privileges
                    WHERE table_schema='public' AND table_name='attendance_baselines'
                      AND privilege_type='DELETE'
                    """,
                )
            ]

            counts = {}
            for table in (
                "semester_config", "subjects", "users", "attendance_baselines",
                "attendance_records", "timetable_entries", "timetable_overrides",
                "events", "holidays", "phases",
            ):
                if table in tables:
                    counts[table] = _scalar(cur, f"SELECT count(*) FROM public.{table}")

            has_013 = ("attendance_records", "session_index") in columns
            checks = {}
            if "attendance_records" in tables:
                checks["duplicate_user_subject_date"] = _scalar(
                    cur,
                    """
                    SELECT count(*) FROM (
                        SELECT user_id, subject_id, date
                        FROM attendance_records
                        GROUP BY 1,2,3 HAVING count(*) > 1
                    ) d
                    """,
                )
                checks["session_count_out_of_bounds"] = _scalar(
                    cur,
                    "SELECT count(*) FROM attendance_records "
                    "WHERE session_count < 1 OR session_count > 4",
                )
                checks["cancelled_records"] = _scalar(
                    cur,
                    "SELECT count(*) FROM attendance_records WHERE status='cancelled'",
                )
                checks["records_outside_semester"] = _scalar(
                    cur,
                    """
                    SELECT count(*)
                    FROM attendance_records r
                    JOIN users u ON u.id = r.user_id
                    JOIN semester_config s ON s.id = u.semester_id
                    WHERE r.date < s.start_date OR r.date > s.end_date
                    """,
                )
                checks["records_on_holidays"] = _scalar(
                    cur,
                    """
                    SELECT count(*)
                    FROM attendance_records r
                    JOIN users u ON u.id = r.user_id
                    JOIN holidays h ON h.semester_id = u.semester_id AND h.date = r.date
                    """,
                )
                checks["records_on_blackouts"] = _scalar(
                    cur,
                    """
                    SELECT count(*)
                    FROM attendance_records r
                    JOIN users u ON u.id = r.user_id
                    JOIN events e ON e.semester_id = u.semester_id
                      AND e.category IN ('iat','exam','exhibition')
                      AND (
                        r.date = e.date
                        OR (
                          e.category = 'iat'
                          AND r.date BETWEEN e.date
                            AND COALESCE(pg_temp.safe_date(
                              split_part(split_part(e.notes,'End date:',2),' ',1)
                            ), e.date)
                        )
                      )
                    """,
                )
                checks["records_without_recurring_session"] = _scalar(
                    cur,
                    """
                    SELECT count(*)
                    FROM attendance_records r
                    JOIN users u ON u.id = r.user_id
                    WHERE NOT EXISTS (
                        SELECT 1 FROM timetable_entries te
                        WHERE te.semester_id = u.semester_id
                          AND te.section = u.section
                          AND te.subject_id = r.subject_id
                          AND te.day_of_week = EXTRACT(ISODOW FROM r.date)::int - 1
                          AND (te.batch IS NULL OR te.batch = u.batch)
                    )
                    AND NOT EXISTS (
                        SELECT 1 FROM timetable_overrides o
                        WHERE o.semester_id = u.semester_id
                          AND o.override_date = r.date
                          AND o.override_type = 'replace_day'
                    )
                    AND NOT EXISTS (
                        SELECT 1 FROM timetable_overrides o
                        WHERE o.semester_id = u.semester_id
                          AND o.override_date = r.date
                          AND o.override_type = 'cancel_subject'
                          AND o.subject_id = r.subject_id
                    )
                    """,
                )
                aggregate_filter = "r.session_index = 0" if has_013 else "TRUE"
                checks["aggregate_session_count_mismatch_approx"] = _scalar(
                    cur,
                    f"""
                    SELECT count(*)
                    FROM attendance_records r
                    JOIN users u ON u.id = r.user_id
                    WHERE {aggregate_filter}
                      AND r.session_count <> (
                        SELECT count(*) FROM timetable_entries te
                        WHERE te.semester_id = u.semester_id
                          AND te.section = u.section
                          AND te.subject_id = r.subject_id
                          AND te.day_of_week = EXTRACT(ISODOW FROM r.date)::int - 1
                          AND (te.batch IS NULL OR te.batch = u.batch)
                      )
                    """,
                )
            if "attendance_baselines" in tables:
                checks["baseline_null_as_of"] = _scalar(
                    cur, "SELECT count(*) FROM attendance_baselines WHERE as_of_date IS NULL"
                )
                checks["baseline_present_gt_conducted"] = _scalar(
                    cur, "SELECT count(*) FROM attendance_baselines WHERE present > conducted"
                )
                checks["baseline_negative"] = _scalar(
                    cur,
                    "SELECT count(*) FROM attendance_baselines WHERE conducted < 0 OR present < 0",
                )
            if "users" in tables:
                checks["target_out_of_allowed_set"] = _scalar(
                    cur,
                    "SELECT count(*) FROM users WHERE attendance_target NOT IN (75,80,85)",
                )
                checks["invalid_cohort"] = _scalar(
                    cur,
                    """
                    SELECT count(*)
                    FROM users u
                    WHERE u.semester_id IS NOT NULL
                      AND NOT EXISTS (
                        SELECT 1 FROM timetable_entries te
                        WHERE te.semester_id = u.semester_id
                          AND te.section = u.section
                          AND (te.batch IS NULL OR te.batch = u.batch)
                      )
                    """,
                )

            has_014 = "database_boundary_rules" in (
                {
                    r[0]
                    for r in _rows(
                        cur,
                        "SELECT capability FROM schema_capabilities "
                        "WHERE capability='database_boundary_rules'",
                    )
                }
                if "schema_capabilities" in tables
                else set()
            )
            required_columns = {
                "users.semester_id": ("users", "semester_id"),
                "attendance_baselines.as_of_date": ("attendance_baselines", "as_of_date"),
                "attendance_records.session_count": ("attendance_records", "session_count"),
            }
            missing_required = [
                label for label, pair in required_columns.items() if pair not in columns
            ]

            return {
                "database": {
                    "name": _scalar(cur, "SELECT current_database()"),
                    "server_version": _scalar(cur, "SHOW server_version"),
                    "size_bytes": _scalar(cur, "SELECT pg_database_size(current_database())"),
                },
                "tables": sorted(tables),
                "row_counts": counts,
                "migration": {
                    "required_columns_missing": missing_required,
                    "has_013_session_index": has_013,
                    "has_014_boundary_rules": has_014,
                },
                "constraints": constraints,
                "triggers": triggers,
                "functions_present": sorted(
                    name for name in functions
                    if name.startswith("nobunk_") or name.startswith("validate_")
                    or name in {
                        "assert_subject_matches_user_semester",
                        "prevent_client_semester_change",
                    }
                ),
                "policies": policies,
                "legacy_policies": legacy_policies,
                "baseline_delete_grants": baseline_delete_grants,
                "data_checks": checks,
            }


def blockers(state: dict) -> list[str]:
    out = []
    missing = state["migration"]["required_columns_missing"]
    if missing:
        out.append("required columns missing: " + ", ".join(missing))
    checks = state.get("data_checks", {})
    if checks.get("duplicate_user_subject_date", 0):
        out.append(
            "duplicate (user, subject, date) rows exist; 013 unique key would fail"
        )
    if checks.get("session_count_out_of_bounds", 0):
        out.append("attendance_records.session_count outside 1..4 exists")
    if checks.get("cancelled_records", 0):
        out.append("attendance_records with status='cancelled' exist")
    if checks.get("target_out_of_allowed_set", 0):
        out.append("users.attendance_target outside 75/80/85 exists")
    if checks.get("baseline_present_gt_conducted", 0):
        out.append("baseline rows with present > conducted exist")
    if checks.get("baseline_negative", 0):
        out.append("baseline rows with negative counts exist")
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fail-on-blockers", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    dsn = os.environ.get("SUPABASE_DB_URL")
    if not dsn:
        print("PREFLIGHT FAILED: SUPABASE_DB_URL is not configured (fail closed).")
        return 1
    try:
        state = collect(dsn)
    except Exception as exc:  # noqa: BLE001 - never print the DSN
        print(f"PREFLIGHT FAILED: could not inspect database ({type(exc).__name__}).")
        return 1

    problems = blockers(state)
    if args.json:
        print(json.dumps({**state, "blockers": problems}, indent=2, default=str))
    else:
        print("Production migration preflight")
        print(f"  database: {state['database']['name']} "
              f"(PostgreSQL {state['database']['server_version']}, "
              f"{state['database']['size_bytes']} bytes)")
        print(f"  row counts: {state['row_counts']}")
        print(f"  migration: {state['migration']}")
        print(f"  legacy policies: {len(state['legacy_policies'])}")
        print(f"  baseline DELETE grants: {state['baseline_delete_grants']}")
        print("  data checks:")
        for key, value in state["data_checks"].items():
            print(f"    {key}: {value}")
        print("  blockers:")
        for problem in problems or ["none"]:
            print(f"    - {problem}")

    if args.fail_on_blockers and problems:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
