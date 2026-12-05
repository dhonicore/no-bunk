#!/usr/bin/env python3
"""Read-only production backup/PITR capability check.

Prints WAL/archive settings and the last archived WAL timestamp. Never prints
the archive command or the DSN. This proves whether the database is currently
archiving WAL (a PITR prerequisite); it cannot prove Supabase backup retention
or restore availability, which require dashboard/API access.

Usage:
    SUPABASE_DB_URL='postgresql://...' python backend/scripts/production_backup_check.py
"""

from __future__ import annotations

import json
import os
import sys

import psycopg


def main() -> int:
    dsn = os.environ.get("SUPABASE_DB_URL")
    if not dsn:
        print("BACKUP CHECK FAILED: SUPABASE_DB_URL is not configured.")
        return 1
    try:
        with psycopg.connect(dsn, connect_timeout=15) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT name, setting
                    FROM pg_settings
                    WHERE name IN (
                        'wal_level', 'archive_mode', 'archive_timeout',
                        'max_wal_senders', 'wal_keep_size'
                    )
                    ORDER BY name
                    """
                )
                settings = {row[0]: row[1] for row in cur.fetchall()}

                cur.execute(
                    """
                    SELECT archived_count, last_archived_wal, last_archived_time,
                           failed_count, last_failed_wal, last_failed_time,
                           stats_reset
                    FROM pg_stat_archiver
                    """
                )
                row = cur.fetchone()
                archiver = {
                    "archived_count": row[0],
                    "last_archived_wal": row[1],
                    "last_archived_time": str(row[2]) if row[2] else None,
                    "failed_count": row[3],
                    "last_failed_wal": row[4],
                    "last_failed_time": str(row[5]) if row[5] else None,
                    "stats_reset": str(row[6]) if row[6] else None,
                }

                cur.execute("SELECT pg_is_in_recovery()")
                in_recovery = cur.fetchone()[0]
                cur.execute("SELECT pg_database_size(current_database())")
                size_bytes = cur.fetchone()[0]

        archive_mode = settings.get("archive_mode", "off")
        wal_level = settings.get("wal_level", "")
        last_archived = archiver["last_archived_time"]
        pitr_prerequisite = (
            archive_mode in ("on", "always")
            and wal_level in ("replica", "logical")
            and last_archived is not None
        )
        print(json.dumps({
            "database_size_bytes": size_bytes,
            "in_recovery": in_recovery,
            "settings": settings,
            "archiver": archiver,
            "pitr_prerequisite_observed": pitr_prerequisite,
            "durable_backup_verified": False,
            "note": (
                "WAL archiving is a PITR prerequisite, not proof of retained "
                "Supabase backups. Confirm the dashboard backup/PITR retention "
                "and restore window before applying migrations."
            ),
        }, indent=2))
    except Exception as exc:  # noqa: BLE001 - never print the DSN
        print(f"BACKUP CHECK FAILED: {type(exc).__name__}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
