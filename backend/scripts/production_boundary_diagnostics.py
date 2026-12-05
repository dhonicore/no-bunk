#!/usr/bin/env python3
"""Aggregated diagnostics for 014 boundary violations (no PII).

Run after 014 is applied to a restored production copy. Prints subject names,
dates and counts only; never user IDs, emails or names.

Usage:
    SUPABASE_DB_URL='postgresql://...' python backend/scripts/production_boundary_diagnostics.py
"""

from __future__ import annotations

import json
import os
import sys

import psycopg


def main() -> int:
    dsn = os.environ.get("SUPABASE_DB_URL")
    if not dsn:
        print("DIAGNOSTICS FAILED: SUPABASE_DB_URL is not configured.")
        return 1
    try:
        with psycopg.connect(dsn, connect_timeout=15) as conn:
            with conn.cursor() as cur:
                cur.execute("SET statement_timeout = '60s'")

                cur.execute(
                    """
                    SELECT s.name,
                           CASE WHEN b.as_of_date IS NULL THEN 'legacy_null'
                                ELSE 'inclusive' END AS baseline_mode,
                           b.as_of_date,
                           r.date,
                           count(*) AS records
                    FROM attendance_records r
                    JOIN attendance_baselines b
                      ON b.user_id = r.user_id AND b.subject_id = r.subject_id
                    JOIN subjects s ON s.id = r.subject_id
                    WHERE (
                        b.as_of_date IS NOT NULL AND r.date <= b.as_of_date
                    ) OR (
                        b.as_of_date IS NULL AND b.created_at IS NOT NULL
                        AND r.date < (b.created_at AT TIME ZONE 'Asia/Kolkata')::date
                    ) OR (
                        b.as_of_date IS NULL AND b.created_at IS NULL
                    )
                    GROUP BY s.name, baseline_mode, b.as_of_date, r.date
                    ORDER BY r.date, s.name
                    LIMIT 100
                    """
                )
                covered = [
                    {
                        "subject": row[0],
                        "baseline_mode": row[1],
                        "baseline_as_of": str(row[2]) if row[2] else None,
                        "record_date": str(row[3]),
                        "records": row[4],
                    }
                    for row in cur.fetchall()
                ]

                cur.execute(
                    """
                    SELECT s.name,
                           r.date,
                           r.session_count,
                           public.nobunk_session_count(
                               r.user_id, r.subject_id, r.date
                           ) AS scheduled,
                           count(*) AS records
                    FROM attendance_records r
                    JOIN subjects s ON s.id = r.subject_id
                    WHERE COALESCE((to_jsonb(r) ->> 'session_index')::int, 0) = 0
                      AND r.session_count <> public.nobunk_session_count(
                          r.user_id, r.subject_id, r.date
                      )
                    GROUP BY s.name, r.date, r.session_count, scheduled
                    ORDER BY r.date, s.name
                    LIMIT 100
                    """
                )
                mismatches = [
                    {
                        "subject": row[0],
                        "record_date": str(row[1]),
                        "session_count": row[2],
                        "scheduled": row[3],
                        "records": row[4],
                    }
                    for row in cur.fetchall()
                ]

                cur.execute(
                    """
                    SELECT s.name,
                           b.as_of_date,
                           count(*) AS covered_records
                    FROM attendance_baselines b
                    JOIN attendance_records r
                      ON r.user_id = b.user_id AND r.subject_id = b.subject_id
                    JOIN subjects s ON s.id = b.subject_id
                    WHERE (
                        b.as_of_date IS NOT NULL AND r.date <= b.as_of_date
                    ) OR (
                        b.as_of_date IS NULL AND b.created_at IS NOT NULL
                        AND r.date < (b.created_at AT TIME ZONE 'Asia/Kolkata')::date
                    ) OR (
                        b.as_of_date IS NULL AND b.created_at IS NULL
                    )
                    GROUP BY s.name, b.as_of_date
                    ORDER BY covered_records DESC
                    LIMIT 100
                    """
                )
                baselines = [
                    {
                        "subject": row[0],
                        "baseline_as_of": str(row[1]) if row[1] else None,
                        "covered_records": row[2],
                    }
                    for row in cur.fetchall()
                ]

                print(json.dumps({
                    "records_covered_by_baseline": covered,
                    "aggregate_session_count_mismatches": mismatches,
                    "baselines_covering_records": baselines,
                }, indent=2))
    except Exception as exc:  # noqa: BLE001 - never print the DSN
        print(f"DIAGNOSTICS FAILED: {type(exc).__name__}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
