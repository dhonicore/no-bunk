#!/usr/bin/env python3
"""Database-level write freeze for the production migration window.

Render scale-to-zero and an operator boolean do NOT block direct PostgREST
writes: any client holding the publishable key plus a valid user JWT writes
as the `authenticated` role straight to Supabase. This script enforces the
freeze inside Postgres itself by revoking write privileges from the public
roles that PostgREST uses.

- `--freeze`: REVOKE INSERT/UPDATE/DELETE/TRUNCATE on the three user-owned
  tables FROM anon, authenticated. SELECT stays granted so read-only
  verification keeps working. Shared config tables are already SELECT-only
  (009/012 revoked their writes), so no change is needed there.
- `--unfreeze`: restore the least-privilege grants documented in
  012/014 and `test_db_grants.sql`. This is the only supported unfreeze path;
  it normalizes any drift back to the reviewed state.
- `--status`: print current write grants (no change).

The migration itself runs as postgres/service_role via SUPABASE_DB_URL, which
retains BYPASSRLS/superuser rights and is unaffected by the REVOKE. The
workflow must run `--unfreeze` with `if: always()` so a failed apply cannot
leave production frozen.

Usage:
    SUPABASE_DB_URL='...' python backend/scripts/production_write_freeze.py --freeze
    SUPABASE_DB_URL='...' python backend/scripts/production_write_freeze.py --status
    SUPABASE_DB_URL='...' python backend/scripts/production_write_freeze.py --unfreeze

Never prints the DSN.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import psycopg

USER_TABLES = ("users", "attendance_records", "attendance_baselines")


def _grants(cur) -> list[dict]:
    cur.execute(
        """
        SELECT table_name, grantee, privilege_type
        FROM information_schema.table_privileges
        WHERE table_schema = 'public'
          AND table_name IN ('users', 'attendance_records', 'attendance_baselines')
          AND grantee IN ('anon', 'authenticated')
          AND privilege_type IN ('INSERT', 'UPDATE', 'DELETE', 'TRUNCATE')
        ORDER BY table_name, grantee, privilege_type
        """
    )
    return [
        {"table": r[0], "grantee": r[1], "privilege": r[2]} for r in cur.fetchall()
    ]


def _freeze(cur) -> None:
    cur.execute("SET statement_timeout = '60s'")
    for table in USER_TABLES:
        cur.execute(
            f"REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.{table} "
            "FROM anon, authenticated"
        )


def _unfreeze(cur) -> None:
    cur.execute("SET statement_timeout = '60s'")
    # Users: SELECT for anon; SELECT/INSERT/UPDATE for authenticated (no DELETE).
    cur.execute("REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.users FROM anon, authenticated")
    cur.execute("GRANT SELECT ON public.users TO anon")
    cur.execute("GRANT SELECT, INSERT, UPDATE ON public.users TO authenticated")
    # Records: SELECT for anon; full row lifecycle for authenticated.
    cur.execute(
        "REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.attendance_records "
        "FROM anon, authenticated"
    )
    cur.execute("GRANT SELECT ON public.attendance_records TO anon")
    cur.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON public.attendance_records TO authenticated"
    )
    # Baselines: SELECT for anon; INSERT/UPDATE (no DELETE) for authenticated.
    cur.execute(
        "REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.attendance_baselines "
        "FROM anon, authenticated"
    )
    cur.execute("GRANT SELECT ON public.attendance_baselines TO anon")
    cur.execute(
        "GRANT SELECT, INSERT, UPDATE ON public.attendance_baselines TO authenticated"
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--freeze", action="store_true")
    group.add_argument("--unfreeze", action="store_true")
    group.add_argument("--status", action="store_true")
    args = parser.parse_args()

    dsn = os.environ.get("SUPABASE_DB_URL")
    if not dsn:
        print("WRITE FREEZE FAILED: SUPABASE_DB_URL is not configured.")
        return 1
    try:
        with psycopg.connect(dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                if args.freeze:
                    _freeze(cur)
                elif args.unfreeze:
                    _unfreeze(cur)
                grants = _grants(cur)
    except Exception as exc:  # noqa: BLE001 - never print the DSN
        print(f"WRITE FREEZE FAILED: {type(exc).__name__}")
        return 1

    frozen = not grants
    print(json.dumps({"frozen": frozen, "write_grants": grants}, indent=2))
    if args.status:
        print("WRITE FREEZE STATUS: " + ("FROZEN" if frozen else "NOT FROZEN"))
        return 0
    if args.freeze and not frozen:
        print("WRITE FREEZE FAILED: write grants remain after REVOKE.")
        return 1
    if args.freeze:
        print("WRITE FREEZE APPLIED: user tables are read-only for anon/authenticated.")
    else:
        print("WRITE FREEZE RELEASED: least-privilege grants restored.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
