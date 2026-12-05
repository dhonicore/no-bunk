#!/usr/bin/env python3
"""Aggregated diagnostics for 014 boundary violations (no PII).

Run after 014 is applied to a restored production copy. Prints subject names,
dates, counts and sanitized per-user impact labels only; never user IDs,
emails or names.

Usage:
    SUPABASE_DB_URL='postgresql://...' python backend/scripts/production_boundary_diagnostics.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import psycopg

# Allow importing the pure attendance engine when run from the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.attendance import is_below_target, percentage, safe_bunks  # noqa: E402
from app.services.semester import compose_totals  # noqa: E402


def _covered_sql(alias: str = "r", baseline: str = "b") -> str:
    return f"""(
        {baseline}.as_of_date IS NOT NULL AND {alias}.date <= {baseline}.as_of_date
    ) OR (
        {baseline}.as_of_date IS NULL AND {baseline}.created_at IS NOT NULL
        AND {alias}.date < ({baseline}.created_at AT TIME ZONE 'Asia/Kolkata')::date
    ) OR (
        {baseline}.as_of_date IS NULL AND {baseline}.created_at IS NULL
    )"""


def main() -> int:
    dsn = os.environ.get("SUPABASE_DB_URL")
    if not dsn:
        print("DIAGNOSTICS FAILED: SUPABASE_DB_URL is not configured.")
        return 1
    try:
        with psycopg.connect(dsn, connect_timeout=15) as conn:
            with conn.cursor() as cur:
                cur.execute("SET statement_timeout = '60s'")

                covered_where = _covered_sql()
                cur.execute(
                    f"""
                    SELECT s.name,
                           CASE WHEN b.as_of_date IS NULL THEN 'legacy_null'
                                ELSE 'inclusive' END AS baseline_mode,
                           b.as_of_date,
                           (b.created_at AT TIME ZONE 'Asia/Kolkata')::date AS baseline_created,
                           b.conducted,
                           b.present,
                           r.date,
                           r.status,
                           r.session_count,
                           (r.created_at AT TIME ZONE 'Asia/Kolkata')::date AS record_created,
                           count(*) AS records
                    FROM attendance_records r
                    JOIN attendance_baselines b
                      ON b.user_id = r.user_id AND b.subject_id = r.subject_id
                    JOIN subjects s ON s.id = r.subject_id
                    WHERE {covered_where}
                    GROUP BY s.name, baseline_mode, b.as_of_date, baseline_created,
                             b.conducted, b.present, r.date, r.status,
                             r.session_count, record_created
                    ORDER BY r.date, s.name
                    LIMIT 200
                    """
                )
                covered = [
                    {
                        "subject": row[0],
                        "baseline_mode": row[1],
                        "baseline_as_of": str(row[2]) if row[2] else None,
                        "baseline_created": str(row[3]) if row[3] else None,
                        "baseline_conducted": row[4],
                        "baseline_present": row[5],
                        "record_date": str(row[6]),
                        "status": row[7],
                        "session_count": row[8],
                        "record_created": str(row[9]) if row[9] else None,
                        "records": row[10],
                    }
                    for row in cur.fetchall()
                ]

                cur.execute(
                    f"""
                    SELECT s.name,
                           r.date,
                           r.status,
                           r.session_count,
                           public.nobunk_session_count(
                               r.user_id, r.subject_id, r.date
                           ) AS scheduled,
                           (r.created_at AT TIME ZONE 'Asia/Kolkata')::date AS record_created,
                           b.as_of_date,
                           (b.created_at AT TIME ZONE 'Asia/Kolkata')::date AS baseline_created,
                           ({covered_where}) AS covered,
                           count(*) AS records
                    FROM attendance_records r
                    JOIN subjects s ON s.id = r.subject_id
                    LEFT JOIN attendance_baselines b
                      ON b.user_id = r.user_id AND b.subject_id = r.subject_id
                    WHERE COALESCE((to_jsonb(r) ->> 'session_index')::int, 0) = 0
                      AND r.session_count <> public.nobunk_session_count(
                          r.user_id, r.subject_id, r.date
                      )
                    GROUP BY s.name, r.date, r.status, r.session_count,
                             scheduled, record_created, b.as_of_date,
                             baseline_created, covered
                    ORDER BY r.date, s.name
                    LIMIT 200
                    """
                )
                mismatches = [
                    {
                        "subject": row[0],
                        "record_date": str(row[1]),
                        "status": row[2],
                        "session_count": row[3],
                        "scheduled": row[4],
                        "record_created": str(row[5]) if row[5] else None,
                        "baseline_as_of": str(row[6]) if row[6] else None,
                        "baseline_created": str(row[7]) if row[7] else None,
                        "covered": row[8],
                        "records": row[9],
                    }
                    for row in cur.fetchall()
                ]

                cur.execute(
                    f"""
                    SELECT s.name,
                           b.as_of_date,
                           (b.created_at AT TIME ZONE 'Asia/Kolkata')::date AS baseline_created,
                           b.conducted,
                           b.present,
                           public.nobunk_scheduled_count_through(
                               b.user_id, b.subject_id, b.as_of_date
                           ) AS scheduled_through_cutoff,
                           count(r.id) AS covered_records
                    FROM attendance_baselines b
                    JOIN subjects s ON s.id = b.subject_id
                    LEFT JOIN attendance_records r
                      ON r.user_id = b.user_id AND r.subject_id = b.subject_id
                     AND ({_covered_sql('r', 'b')})
                    WHERE b.as_of_date IS NOT NULL
                    GROUP BY s.name, b.as_of_date, baseline_created,
                             b.conducted, b.present, b.user_id, b.subject_id
                    HAVING count(r.id) > 0
                    ORDER BY covered_records DESC, s.name
                    LIMIT 200
                    """
                )
                baseline_evidence = [
                    {
                        "subject": row[0],
                        "baseline_as_of": str(row[1]) if row[1] else None,
                        "baseline_created": str(row[2]) if row[2] else None,
                        "baseline_conducted": row[3],
                        "baseline_present": row[4],
                        "scheduled_through_cutoff": row[5],
                        "covered_records": row[6],
                    }
                    for row in cur.fetchall()
                ]

                # Sanitized per-user impact of the ACTIVE (non-covered)
                # session_count corrections.
                cur.execute(
                    f"""
                    SELECT DISTINCT r.user_id
                    FROM attendance_records r
                    LEFT JOIN attendance_baselines b
                      ON b.user_id = r.user_id AND b.subject_id = r.subject_id
                    WHERE COALESCE((to_jsonb(r) ->> 'session_index')::int, 0) = 0
                      AND r.session_count <> public.nobunk_session_count(
                          r.user_id, r.subject_id, r.date
                      )
                      AND NOT ({covered_where})
                    """
                )
                affected_ids = [row[0] for row in cur.fetchall()]

                impact = []
                if affected_ids:
                    cur.execute(
                        """
                        SELECT id, attendance_target, semester_id
                        FROM users WHERE id = ANY(%s)
                        """,
                        (affected_ids,),
                    )
                    users = {row[0]: {"target": row[1], "semester_id": row[2]}
                             for row in cur.fetchall()}
                    semester_ids = sorted({u["semester_id"] for u in users.values()
                                           if u["semester_id"]})
                    cur.execute(
                        """
                        SELECT id, name, is_lab FROM subjects
                        WHERE semester_id = ANY(%s)
                        ORDER BY name
                        """,
                        (semester_ids,),
                    )
                    subjects = [{"id": row[0], "name": row[1], "is_lab": row[2]}
                                for row in cur.fetchall()]
                    subject_ids = [s["id"] for s in subjects]
                    subject_names = {s["id"]: s["name"] for s in subjects}

                    cur.execute(
                        """
                        SELECT user_id, subject_id, conducted, present, as_of_date
                        FROM attendance_baselines WHERE user_id = ANY(%s)
                        """,
                        (affected_ids,),
                    )
                    baselines = [
                        {"user_id": row[0], "subject_id": row[1],
                         "conducted": row[2], "present": row[3],
                         "as_of_date": str(row[4]) if row[4] else None}
                        for row in cur.fetchall()
                    ]
                    cur.execute(
                        """
                        SELECT user_id, subject_id, date, status, session_count,
                               session_index
                        FROM attendance_records WHERE user_id = ANY(%s)
                        """,
                        (affected_ids,),
                    )
                    records = [
                        {"user_id": row[0], "subject_id": row[1],
                         "date": str(row[2]), "status": row[3],
                         "session_count": row[4], "session_index": row[5]}
                        for row in cur.fetchall()
                    ]
                    cur.execute(
                        f"""
                        SELECT r.user_id, r.subject_id, r.date,
                               public.nobunk_session_count(
                                   r.user_id, r.subject_id, r.date
                               ) AS scheduled
                        FROM attendance_records r
                        LEFT JOIN attendance_baselines b
                          ON b.user_id = r.user_id AND b.subject_id = r.subject_id
                        WHERE r.user_id = ANY(%s)
                          AND COALESCE((to_jsonb(r) ->> 'session_index')::int, 0) = 0
                          AND r.session_count <> public.nobunk_session_count(
                              r.user_id, r.subject_id, r.date
                          )
                          AND NOT ({covered_where})
                        """,
                        (affected_ids,),
                    )
                    corrections = {
                        (row[0], row[1], str(row[2])): row[3]
                        for row in cur.fetchall()
                    }

                    for index, user_id in enumerate(sorted(affected_ids)):
                        label = f"User {chr(ord('A') + index)}"
                        target = users[user_id]["target"] or 85
                        user_baselines = [b for b in baselines if b["user_id"] == user_id]
                        user_records = [r for r in records if r["user_id"] == user_id]
                        current = compose_totals(subject_ids, user_baselines, user_records)
                        corrected_records = []
                        for record in user_records:
                            key = (user_id, record["subject_id"], record["date"])
                            if key in corrections:
                                corrected_records.append({
                                    **record,
                                    "session_count": corrections[key],
                                })
                            else:
                                corrected_records.append(record)
                        corrected = compose_totals(
                            subject_ids, user_baselines, corrected_records
                        )

                        def summary(totals):
                            conducted = sum(v["conducted"] for v in totals.values())
                            present = sum(v["present"] for v in totals.values())
                            return {
                                "conducted": conducted,
                                "present": present,
                                "percentage": percentage(present, conducted),
                                "safe_bunks": safe_bunks(present, conducted, target),
                                "below_target": is_below_target(
                                    present, conducted, target
                                ),
                            }

                        java_id = next(
                            (s["id"] for s in subjects if s["name"] == "Java"), None
                        )
                        java_current = summary(
                            {java_id: current.get(java_id, {"conducted": 0, "present": 0})}
                        ) if java_id else None
                        java_corrected = summary(
                            {java_id: corrected.get(java_id, {"conducted": 0, "present": 0})}
                        ) if java_id else None
                        impact.append({
                            "label": label,
                            "target": target,
                            "corrections": sum(
                                1 for key in corrections if key[0] == user_id
                            ),
                            "current": summary(current),
                            "corrected": summary(corrected),
                            "java_current": java_current,
                            "java_corrected": java_corrected,
                        })

                print(json.dumps({
                    "records_covered_by_baseline": covered,
                    "aggregate_session_count_mismatches": mismatches,
                    "baseline_coverage_evidence": baseline_evidence,
                    "active_correction_impact": impact,
                }, indent=2))
    except Exception as exc:  # noqa: BLE001 - never print the DSN
        print(f"DIAGNOSTICS FAILED: {type(exc).__name__}: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
