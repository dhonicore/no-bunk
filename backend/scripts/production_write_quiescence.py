#!/usr/bin/env python3
"""Write-quiescence fingerprint for the production migration window.

Prints counts and full-row hashes for user-owned tables (no PII) plus
schedule/config tables that affect remediation preconditions. The workflow
takes a snapshot after the DB-level write freeze and compares it immediately
before applying migrations. A mismatch means writes occurred; the workflow
must abort.

User tables use non-PII projections (users) or full-row hashes that stay
server-side (records/baselines contain no emails/names, only UUIDs/dates).
Schedule tables contain no PII. Never prints row data or the DSN.

Usage:
    SUPABASE_DB_URL='...' python backend/scripts/production_write_quiescence.py --output /tmp/before.json
    SUPABASE_DB_URL='...' python backend/scripts/production_write_quiescence.py --compare /tmp/before.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import psycopg


def _snapshot(dsn: str) -> dict:
    with psycopg.connect(dsn, connect_timeout=15) as conn:
        with conn.cursor() as cur:
            cur.execute("SET statement_timeout = '60s'")
            cur.execute(
                "SELECT count(*), coalesce(md5(string_agg(to_jsonb(t)::text, E'\\n' ORDER BY t)), '') "
                "FROM attendance_records t"
            )
            records = cur.fetchone()
            cur.execute(
                "SELECT count(*), coalesce(md5(string_agg(to_jsonb(t)::text, E'\\n' ORDER BY t)), '') "
                "FROM attendance_baselines t"
            )
            baselines = cur.fetchone()
            cur.execute(
                """
                SELECT count(*), coalesce(md5(string_agg(
                    id::text || '|' || section || '|' || batch || '|' ||
                    attendance_target::text || '|' || onboarded::text || '|' ||
                    coalesce(semester_id::text, ''), E'\\n' ORDER BY id
                )), '')
                FROM users
                """
            )
            users = cur.fetchone()
            schedule: dict[str, dict] = {}
            for table in (
                "semester_config",
                "subjects",
                "timetable_entries",
                "timetable_overrides",
                "events",
                "holidays",
                "phases",
            ):
                cur.execute("SELECT to_regclass(%s)", (f"public.{table}",))
                if cur.fetchone()[0] is None:
                    continue
                cur.execute(
                    "SELECT count(*), coalesce(md5(string_agg(to_jsonb(t)::text, E'\\n' ORDER BY t)), '') "
                    f"FROM public.{table} t"
                )
                row = cur.fetchone()
                schedule[table] = {"count": row[0], "hash": row[1]}
    out = {
        "attendance_records": {"count": records[0], "hash": records[1]},
        "attendance_baselines": {"count": baselines[0], "hash": baselines[1]},
        "users": {"count": users[0], "hash": users[1]},
    }
    out.update(schedule)
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output")
    parser.add_argument("--compare")
    args = parser.parse_args()

    dsn = os.environ.get("SUPABASE_DB_URL")
    if not dsn:
        print("QUIESCENCE CHECK FAILED: SUPABASE_DB_URL is not configured.")
        return 1
    try:
        current = _snapshot(dsn)
    except Exception as exc:  # noqa: BLE001 - never print the DSN
        print(f"QUIESCENCE CHECK FAILED: {type(exc).__name__}")
        return 1

    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            json.dump(current, handle)
        print(json.dumps(current, indent=2))
        return 0

    if args.compare:
        try:
            with open(args.compare, encoding="utf-8") as handle:
                previous = json.load(handle)
        except Exception as exc:  # noqa: BLE001
            print(f"QUIESCENCE CHECK FAILED: cannot read snapshot ({type(exc).__name__})")
            return 1
        if previous != current:
            print("QUIESCENCE CHECK FAILED: production writes occurred during the window.")
            print(json.dumps({"previous": previous, "current": current}, indent=2))
            return 1
        print("QUIESCENCE CHECK PASSED: no writes observed during the window.")
        print(json.dumps(current, indent=2))
        return 0

    print(json.dumps(current, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
