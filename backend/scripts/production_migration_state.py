#!/usr/bin/env python3
"""Report migration state across 013, 014 and the 2026-12-05 remediation.

013, 014 and the remediation each run in their own transaction, so the trio
is NOT atomic. All three are idempotent: re-running the apply sequence after
a partial failure converges to the full end state. This script reports which
parts are applied so the operator (and the workflow) can detect a partial
application and recover by re-running apply instead of assuming success.

- has_013: session_index column + slot unique key + bounds constraint.
- has_014: database_boundary_rules capability + validate triggers.
- remediation: archive/correction tables exist and their row counts.
- audit: exact 014 boundary counts when 014 helpers exist, else null.

Prints counts only, never row data or the DSN.

Usage:
    SUPABASE_DB_URL='...' python backend/scripts/production_migration_state.py
"""

from __future__ import annotations

import json
import os
import sys

import psycopg


def main() -> int:
    dsn = os.environ.get("SUPABASE_DB_URL")
    if not dsn:
        print("MIGRATION STATE FAILED: SUPABASE_DB_URL is not configured.")
        return 1
    try:
        with psycopg.connect(dsn, connect_timeout=15) as conn:
            with conn.cursor() as cur:
                cur.execute("SET statement_timeout = '60s'")
                cur.execute(
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE table_schema='public' AND table_name='attendance_records' "
                    "AND column_name='session_index'"
                )
                has_column = cur.fetchone()[0] > 0
                cur.execute(
                    "SELECT count(*) FROM pg_constraint "
                    "WHERE conname='attendance_records_user_subject_date_slot_key'"
                )
                has_slot_key = cur.fetchone()[0] > 0
                cur.execute(
                    "SELECT count(*) FROM pg_constraint "
                    "WHERE conname='attendance_records_session_index_bounds'"
                )
                has_slot_bounds = cur.fetchone()[0] > 0
                has_013 = bool(has_column and has_slot_key and has_slot_bounds)

                cur.execute("SELECT to_regclass('public.schema_capabilities')")
                has_caps_table = cur.fetchone()[0] is not None
                has_014_cap = False
                if has_caps_table:
                    cur.execute(
                        "SELECT count(*) FROM schema_capabilities "
                        "WHERE capability='database_boundary_rules'"
                    )
                    has_014_cap = cur.fetchone()[0] > 0
                cur.execute(
                    "SELECT count(*) FROM pg_trigger WHERE tgname='trg_records_validate'"
                )
                has_record_trigger = cur.fetchone()[0] > 0
                cur.execute(
                    "SELECT count(*) FROM pg_trigger WHERE tgname='trg_baselines_validate'"
                )
                has_baseline_trigger = cur.fetchone()[0] > 0
                has_014 = bool(has_014_cap and has_record_trigger and has_baseline_trigger)

                cur.execute(
                    "SELECT to_regclass('remediation.attendance_records_archive_20261205')"
                )
                has_archive = cur.fetchone()[0] is not None
                cur.execute(
                    "SELECT to_regclass('remediation.attendance_session_count_corrections_20261205')"
                )
                has_corrections = cur.fetchone()[0] is not None
                archived = corrections = None
                if has_archive:
                    cur.execute(
                        "SELECT count(*) FROM remediation.attendance_records_archive_20261205"
                    )
                    archived = cur.fetchone()[0]
                if has_corrections:
                    cur.execute(
                        "SELECT count(*) FROM remediation.attendance_session_count_corrections_20261205"
                    )
                    corrections = cur.fetchone()[0]

                audit = None
                if has_record_trigger:
                    try:
                        cur.execute(
                            "SELECT count(*) FROM attendance_records r "
                            "WHERE public.nobunk_session_count(r.user_id, r.subject_id, r.date) = 0"
                        )
                        no_session = cur.fetchone()[0]
                        cur.execute(
                            "SELECT count(*) FROM attendance_records r "
                            "WHERE COALESCE((to_jsonb(r) ->> 'session_index')::int, 0) = 0 "
                            "AND r.session_count <> public.nobunk_session_count("
                            "r.user_id, r.subject_id, r.date)"
                        )
                        mismatch = cur.fetchone()[0]
                        audit = {
                            "records_no_scheduled_session": no_session,
                            "aggregate_session_count_mismatch": mismatch,
                        }
                    except Exception:
                        audit = None
    except Exception as exc:  # noqa: BLE001 - never print the DSN
        print(f"MIGRATION STATE FAILED: {type(exc).__name__}")
        return 1

    state = {
        "has_013": has_013,
        "has_014": has_014,
        "fully_applied": bool(has_013 and has_014),
        "remediation": {
            "archive_table": bool(has_archive),
            "corrections_table": bool(has_corrections),
            "archived_records": archived,
            "session_count_corrections": corrections,
        },
        "audit_sample": audit,
    }
    print(json.dumps(state, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
