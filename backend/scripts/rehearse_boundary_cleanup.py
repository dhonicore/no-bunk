#!/usr/bin/env python3
"""Rehearse the 2026-12-05 boundary cleanup on an isolated production copy.

Sequence:
  1. snapshot per-user totals;
  2. apply the remediation SQL;
  3. verify only the expected two users changed, by the expected amounts;
  4. apply the remediation again (idempotency);
  5. run the exact 014 audit (must pass);
  6. run the rollback SQL and verify the original rows/counts return;
  7. re-apply the remediation and verify the audit passes again.

Prints sanitized user labels and aggregate totals only. Never user IDs,
emails or names.

Usage:
    SUPABASE_DB_URL='postgresql://...' python backend/scripts/rehearse_boundary_cleanup.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import psycopg

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "scripts"))

from app.services.attendance import percentage, safe_bunks  # noqa: E402
from app.services.semester import compose_totals  # noqa: E402
from production_boundary_audit import CHECKS  # noqa: E402

REMEDIATION = BACKEND / "migrations" / "remediation" / "2026-12-05_boundary_cleanup.sql"
ROLLBACK = BACKEND / "migrations" / "remediation" / "2026-12-05_boundary_cleanup_rollback.sql"


def _execute_file(conn, path: Path) -> None:
    conn.execute(path.read_text(encoding="utf-8"))


def _snapshot(conn) -> dict:
    with conn.cursor() as cur:
        cur.execute("SELECT id, attendance_target FROM users")
        users = {row[0]: row[1] or 85 for row in cur.fetchall()}
        cur.execute("SELECT id FROM subjects")
        subject_ids = [row[0] for row in cur.fetchall()]
        cur.execute(
            "SELECT user_id, subject_id, conducted, present, as_of_date "
            "FROM attendance_baselines"
        )
        baselines = [
            {"user_id": row[0], "subject_id": row[1], "conducted": row[2],
             "present": row[3], "as_of_date": str(row[4]) if row[4] else None}
            for row in cur.fetchall()
        ]
        cur.execute(
            "SELECT user_id, subject_id, date, status, session_count, session_index "
            "FROM attendance_records"
        )
        records = [
            {"user_id": row[0], "subject_id": row[1], "date": str(row[2]),
             "status": row[3], "session_count": row[4], "session_index": row[5]}
            for row in cur.fetchall()
        ]
    out = {}
    for user_id, target in users.items():
        user_baselines = [b for b in baselines if b["user_id"] == user_id]
        user_records = [r for r in records if r["user_id"] == user_id]
        totals = compose_totals(subject_ids, user_baselines, user_records)
        conducted = sum(v["conducted"] for v in totals.values())
        present = sum(v["present"] for v in totals.values())
        out[user_id] = {
            "target": target,
            "conducted": conducted,
            "present": present,
            "percentage": percentage(present, conducted),
            "safe_bunks": safe_bunks(present, conducted, target),
        }
    return out


def _audit(conn) -> dict:
    results = {}
    with conn.cursor() as cur:
        for name, sql in CHECKS.items():
            cur.execute(sql)
            results[name] = cur.fetchone()[0]
    return results


def _archive_counts(conn) -> dict:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM remediation.attendance_records_archive_20261205"
        )
        archived = cur.fetchone()[0]
        cur.execute(
            "SELECT count(*) FROM remediation.attendance_session_count_corrections_20261205"
        )
        corrections = cur.fetchone()[0]
    return {"archived_records": archived, "corrections": corrections}


def _diff(before: dict, after: dict) -> list[dict]:
    labels = {
        user_id: f"User {chr(ord('A') + index)}"
        for index, user_id in enumerate(sorted(before))
    }
    changes = []
    for user_id in sorted(before):
        left = before[user_id]
        right = after[user_id]
        if left == right:
            continue
        changes.append({
            "label": labels[user_id],
            "target": left["target"],
            "before": left,
            "after": right,
            "delta_conducted": right["conducted"] - left["conducted"],
            "delta_present": right["present"] - left["present"],
            "delta_percentage": round(
                right["percentage"] - left["percentage"], 1
            ),
            "delta_safe_bunks": right["safe_bunks"] - left["safe_bunks"],
        })
    return changes


def main() -> int:
    dsn = os.environ.get("SUPABASE_DB_URL")
    if not dsn:
        print("REHEARSAL FAILED: SUPABASE_DB_URL is not configured.")
        return 1
    try:
        with psycopg.connect(dsn, autocommit=True) as conn:
            before = _snapshot(conn)
            _execute_file(conn, REMEDIATION)
            after = _snapshot(conn)
            changes = _diff(before, after)
            archive_after = _archive_counts(conn)
            audit_after = _audit(conn)

            # Idempotency: a second run must not change anything.
            _execute_file(conn, REMEDIATION)
            after_second = _snapshot(conn)
            audit_second = _audit(conn)

            # Rollback rehearsal.
            _execute_file(conn, ROLLBACK)
            restored = _snapshot(conn)
            restored_matches = restored == before
            audit_rolled_back = _audit(conn)

            # Re-apply and verify again.
            _execute_file(conn, REMEDIATION)
            final = _snapshot(conn)
            audit_final = _audit(conn)

        expected_changes = (
            len(changes) == 2
            and sum(c["delta_conducted"] for c in changes) == 4
            and sum(c["delta_present"] for c in changes) == 2
        )
        audit_clean = not any(audit_after.values())
        idempotent = after_second == after and not any(audit_second.values())
        final_clean = not any(audit_final.values()) and final == after
        rollback_ok = restored_matches and any(audit_rolled_back.values())

        report = {
            "before": {"users": len(before), "totals": list(before.values())},
            "after": {"users": len(after), "totals": list(after.values())},
            "changes": changes,
            "archive_after": archive_after,
            "audit_after": audit_after,
            "audit_second": audit_second,
            "audit_rolled_back": audit_rolled_back,
            "audit_final": audit_final,
            "checks": {
                "expected_two_users_plus_four_conducted_plus_two_present": expected_changes,
                "audit_clean_after_remediation": audit_clean,
                "second_remediation_is_idempotent": idempotent,
                "rollback_restores_original_totals": restored_matches,
                "rollback_reintroduces_audit_failures": any(audit_rolled_back.values()),
                "final_remediation_clean": final_clean,
            },
        }
        print(json.dumps(report, indent=2, default=str))
        if not all(report["checks"].values()):
            print("REHEARSAL FAILED: one or more checks did not pass.")
            return 1
        print("REHEARSAL PASSED: remediation, idempotency, audit and rollback verified.")
        return 0
    except Exception as exc:  # noqa: BLE001 - never print the DSN
        print(f"REHEARSAL FAILED: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
