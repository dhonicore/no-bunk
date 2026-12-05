#!/usr/bin/env python3
"""Exact audit of existing rows against the 014 database-boundary rules.

Run only after 014 is applied (the functions must exist). Used on the restored
production copy before applying 014 to production, and again on production
afterwards. Prints counts only; exits 1 if any existing row would violate a
rule that the triggers enforce on future writes.

Usage:
    SUPABASE_DB_URL='postgresql://...' python backend/scripts/production_boundary_audit.py
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import psycopg

CHECKS = {
    "records_no_scheduled_session": """
        SELECT count(*) FROM attendance_records r
        WHERE public.nobunk_session_count(r.user_id, r.subject_id, r.date) = 0
    """,
    "records_aggregate_session_count_mismatch": """
        SELECT count(*) FROM attendance_records r
        WHERE COALESCE((to_jsonb(r) ->> 'session_index')::int, 0) = 0
          AND r.session_count <> public.nobunk_session_count(
              r.user_id, r.subject_id, r.date
          )
    """,
    "records_slot_invalid": """
        SELECT count(*) FROM attendance_records r
        WHERE COALESCE((to_jsonb(r) ->> 'session_index')::int, 0) > 0
          AND (
              r.session_count <> 1
              OR COALESCE((to_jsonb(r) ->> 'session_index')::int, 0)
                 > public.nobunk_session_count(r.user_id, r.subject_id, r.date)
          )
    """,
    "records_covered_by_baseline": """
        SELECT count(*)
        FROM attendance_records r
        JOIN attendance_baselines b
          ON b.user_id = r.user_id AND b.subject_id = r.subject_id
        WHERE (
            b.as_of_date IS NOT NULL AND r.date <= b.as_of_date
        ) OR (
            b.as_of_date IS NULL AND b.created_at IS NOT NULL
            AND r.date < (b.created_at AT TIME ZONE 'Asia/Kolkata')::date
        ) OR (
            b.as_of_date IS NULL AND b.created_at IS NULL
        )
    """,
    "baselines_conducted_exceeds_scheduled": """
        SELECT count(*) FROM attendance_baselines b
        WHERE b.as_of_date IS NOT NULL
          AND b.conducted > public.nobunk_scheduled_count_through(
              b.user_id, b.subject_id, b.as_of_date
          )
    """,
    "baselines_future_cutoff": """
        SELECT count(*) FROM attendance_baselines b
        WHERE b.as_of_date IS NOT NULL
          AND b.as_of_date > public.nobunk_local_today()
    """,
    "baselines_cover_existing_records": """
        SELECT count(*)
        FROM attendance_baselines b
        JOIN attendance_records r
          ON r.user_id = b.user_id AND r.subject_id = b.subject_id
        WHERE (
            b.as_of_date IS NOT NULL AND r.date <= b.as_of_date
        ) OR (
            b.as_of_date IS NULL AND b.created_at IS NOT NULL
            AND r.date < (b.created_at AT TIME ZONE 'Asia/Kolkata')::date
        ) OR (
            b.as_of_date IS NULL AND b.created_at IS NULL
        )
    """,
    "users_invalid_cohort": """
        SELECT count(*) FROM users u
        WHERE u.semester_id IS NOT NULL
          AND NOT EXISTS (
              SELECT 1 FROM timetable_entries te
              WHERE te.semester_id = u.semester_id
                AND te.section = u.section
                AND (te.batch IS NULL OR te.batch = u.batch)
          )
    """,
    "users_target_out_of_set": """
        SELECT count(*) FROM users
        WHERE attendance_target NOT IN (75, 80, 85)
    """,
    "records_cancelled": """
        SELECT count(*) FROM attendance_records WHERE status = 'cancelled'
    """,
    "records_session_count_out_of_bounds": """
        SELECT count(*) FROM attendance_records
        WHERE session_count < 1 OR session_count > 4
    """,
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    dsn = os.environ.get("SUPABASE_DB_URL")
    if not dsn:
        print("BOUNDARY AUDIT FAILED: SUPABASE_DB_URL is not configured.")
        return 1
    try:
        with psycopg.connect(dsn, connect_timeout=15) as conn:
            with conn.cursor() as cur:
                cur.execute("SET statement_timeout = '60s'")
                cur.execute(
                    "SELECT count(*) FROM pg_proc p "
                    "JOIN pg_namespace n ON n.oid = p.pronamespace "
                    "WHERE n.nspname='public' AND p.proname='nobunk_session_count'"
                )
                if cur.fetchone()[0] == 0:
                    print("BOUNDARY AUDIT FAILED: 014 is not applied.")
                    return 1
                results = {}
                for name, sql in CHECKS.items():
                    cur.execute(sql)
                    results[name] = cur.fetchone()[0]
    except Exception as exc:  # noqa: BLE001 - never print the DSN
        print(f"BOUNDARY AUDIT FAILED: {type(exc).__name__}")
        return 1

    failures = {name: count for name, count in results.items() if count}
    if args.json:
        print(json.dumps({"checks": results, "failures": failures}, indent=2))
    else:
        print("014 boundary audit")
        for name, count in results.items():
            print(f"  {name}: {count}")
        print("  result:", "FAIL" if failures else "PASS")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
