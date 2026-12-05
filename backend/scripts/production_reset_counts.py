#!/usr/bin/env python3
"""Fresh counts for the production user-reset rehearsal (no PII).

Prints counts only — never emails, names, or row data:
  public.users, auth.users (best-effort), attendance_baselines,
  attendance_records, plus shared academic tables for preservation checks.

Usage:
    SUPABASE_DB_URL='postgresql://...' python backend/scripts/production_reset_counts.py [--json]

Exit 0 with JSON on stdout. auth.users may be null when the role cannot
read the auth schema; the workflow treats that as an auth-backup blocker
for apply, not as a silent zero.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import psycopg

SHARED_TABLES = (
    "semester_config",
    "subjects",
    "phases",
    "timetable_entries",
    "timetable_overrides",
    "events",
    "holidays",
)


def _count(cur, sql: str, params=()):
    cur.execute(sql, params)
    row = cur.fetchone()
    return row[0] if row else None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    dsn = os.environ.get("SUPABASE_DB_URL")
    if not dsn:
        print("RESET COUNTS FAILED: SUPABASE_DB_URL is not configured.")
        return 1
    try:
        with psycopg.connect(dsn, connect_timeout=15) as conn:
            with conn.cursor() as cur:
                cur.execute("SET statement_timeout = '60s'")
                public_users = _count(cur, "SELECT count(*) FROM public.users")
                baselines = _count(
                    cur, "SELECT count(*) FROM public.attendance_baselines"
                )
                records = _count(
                    cur, "SELECT count(*) FROM public.attendance_records"
                )
                try:
                    auth_users = _count(cur, "SELECT count(*) FROM auth.users")
                except Exception:
                    conn.rollback()
                    auth_users = None
                shared = {}
                for table in SHARED_TABLES:
                    try:
                        shared[table] = _count(
                            cur, f"SELECT count(*) FROM public.{table}"
                        )
                    except Exception:
                        conn.rollback()
                        shared[table] = None
    except Exception as exc:  # noqa: BLE001 - never print the DSN
        print(f"RESET COUNTS FAILED: {type(exc).__name__}")
        return 1

    out = {
        "public_users": public_users,
        "auth_users": auth_users,
        "auth_users_readable": auth_users is not None,
        "attendance_baselines": baselines,
        "attendance_records": records,
        "shared": shared,
    }
    print(json.dumps(out, indent=2))
    if not args.json:
        if auth_users is None:
            print(
                "NOTE: auth.users is not readable with this role; "
                "auth backup/recovery is unverified."
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
