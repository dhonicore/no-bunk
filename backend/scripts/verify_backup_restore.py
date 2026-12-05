#!/usr/bin/env python3
"""Backup/restore rehearsal for an isolated PostgreSQL database.

Dumps the source with pg_dump (custom format), restores into a freshly
created target database, and compares row counts + required schema objects.
Refuses to run without --allow-destructive and refuses target names that look
like production. Never prints connection strings.

Example:
    python backend/scripts/verify_backup_restore.py \
        --source-db-url postgresql://postgres:test@127.0.0.1:55432/nobunk \
        --target-db-url postgresql://postgres:test@127.0.0.1:55432/nobunk_restore \
        --allow-destructive
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import psycopg
from psycopg import sql

TABLES = [
    "semester_config",
    "subjects",
    "users",
    "attendance_baselines",
    "attendance_records",
    "timetable_entries",
    "timetable_overrides",
    "events",
    "holidays",
    "phases",
]


def _require_tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise RuntimeError(f"{name} is required")
    return path


def _runtime() -> str:
    for candidate in ("podman", "docker"):
        if shutil.which(candidate):
            return candidate
    raise RuntimeError("podman or docker is required for --container mode")


def _counts(dsn: str) -> dict[str, int]:
    with psycopg.connect(dsn, connect_timeout=10) as conn:
        with conn.cursor() as cur:
            out = {}
            for table in TABLES:
                cur.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table)))
                out[table] = cur.fetchone()[0]
            return out


def _schema_ok(dsn: str) -> list[str]:
    problems = []
    with psycopg.connect(dsn, connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name='attendance_records' AND column_name='session_index'"
            )
            if cur.fetchone() is None:
                problems.append("attendance_records.session_index missing")
            cur.execute(
                "SELECT 1 FROM pg_trigger WHERE tgname='trg_records_validate'"
            )
            if cur.fetchone() is None:
                problems.append("trg_records_validate missing")
            cur.execute(
                "SELECT 1 FROM pg_constraint "
                "WHERE conname='attendance_records_user_subject_date_slot_key'"
            )
            if cur.fetchone() is None:
                problems.append("session_index unique key missing")
    return problems


def _reset_target(target_url: str) -> None:
    parsed = psycopg.conninfo.conninfo_to_dict(target_url)
    dbname = parsed.get("dbname")
    if not dbname:
        raise RuntimeError("target-db-url must include a database name")
    admin = dict(parsed)
    admin["dbname"] = "postgres"
    admin_dsn = psycopg.conninfo.make_conninfo(**admin)
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (dbname,),
        )
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(dbname)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-db-url", required=True)
    parser.add_argument("--target-db-url", required=True)
    parser.add_argument("--allow-destructive", action="store_true")
    parser.add_argument("--keep", action="store_true")
    parser.add_argument(
        "--container",
        default="",
        help="run pg_dump/pg_restore inside this container (host lacks the tools)",
    )
    parser.add_argument(
        "--source-container-db-url",
        default="",
        help="source URL as seen inside the container (defaults to --source-db-url)",
    )
    parser.add_argument(
        "--target-container-db-url",
        default="",
        help="target URL as seen inside the container (defaults to --target-db-url)",
    )
    args = parser.parse_args()

    if not args.allow_destructive:
        print("REFUSED: pass --allow-destructive for an isolated target database.")
        return 2
    target_name = psycopg.conninfo.conninfo_to_dict(args.target_db_url).get("dbname", "")
    if "prod" in target_name.lower():
        print("REFUSED: target database name looks like production.")
        return 2
    if args.source_db_url == args.target_db_url:
        print("REFUSED: source and target must differ.")
        return 2

    pg_dump = _require_tool("pg_dump") if not args.container else ""
    pg_restore = _require_tool("pg_restore") if not args.container else ""
    runtime = _runtime() if args.container else ""
    source_container_url = args.source_container_db_url or args.source_db_url
    target_container_url = args.target_container_db_url or args.target_db_url
    work = Path(tempfile.mkdtemp(prefix="nobunk-restore-"))
    dump = work / "nobunk.dump"
    container_dump = "/tmp/nobunk-restore.dump"
    try:
        source_counts = _counts(args.source_db_url)
        started = time.perf_counter()
        if args.container:
            subprocess.run(
                [runtime, "exec", args.container, "pg_dump", "--format=custom",
                 "--no-owner", "--file", container_dump, source_container_url],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            subprocess.run(
                [runtime, "cp", f"{args.container}:{container_dump}", str(dump)],
                check=True,
                stdout=subprocess.DEVNULL,
            )
        else:
            subprocess.run(
                [pg_dump, "--format=custom", "--no-owner", "--file", str(dump),
                 args.source_db_url],
                check=True,
                stdout=subprocess.DEVNULL,
            )
        dump_seconds = time.perf_counter() - started

        _reset_target(args.target_db_url)
        started = time.perf_counter()
        if args.container:
            subprocess.run(
                [runtime, "cp", str(dump), f"{args.container}:{container_dump}"],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            subprocess.run(
                [runtime, "exec", args.container, "pg_restore", "--no-owner",
                 "--dbname", target_container_url, container_dump],
                check=True,
                stdout=subprocess.DEVNULL,
            )
        else:
            subprocess.run(
                [pg_restore, "--no-owner", "--dbname", args.target_db_url, str(dump)],
                check=True,
                stdout=subprocess.DEVNULL,
            )
        restore_seconds = time.perf_counter() - started

        target_counts = _counts(args.target_db_url)
        problems = _schema_ok(args.target_db_url)
        if source_counts != target_counts:
            problems.append(f"row counts differ: source={source_counts} target={target_counts}")

        print(f"dump_size_bytes={dump.stat().st_size}")
        print(f"dump_seconds={dump_seconds:.2f}")
        print(f"restore_seconds={restore_seconds:.2f}")
        print(f"tables={len(TABLES)} rows={sum(target_counts.values())}")
        if problems:
            print("RESTORE VERIFICATION FAILED:")
            for problem in problems:
                print(f"  - {problem}")
            return 1
        print("RESTORE VERIFICATION PASSED: counts, 013 column/key and 014 trigger present.")
        return 0
    finally:
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
