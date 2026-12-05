#!/usr/bin/env python3
"""Compare two PostgreSQL databases without printing row data.

Used by the production migration workflow to prove that a pg_dump restored
into an isolated database is a faithful copy before any production migration
is applied. Prints only counts and short hash prefixes.

Usage:
    python backend/scripts/compare_database_snapshots.py \
        --source-db-url "$PROD_URL" --target-db-url "$RESTORE_URL"
"""

from __future__ import annotations

import argparse
import sys

import psycopg

# Full-row hashes for user-owned tables; counts for shared config.
HASHED_TABLES = (
    "users",
    "attendance_baselines",
    "attendance_records",
)
COUNTED_TABLES = (
    "semester_config",
    "subjects",
    "timetable_entries",
    "timetable_overrides",
    "events",
    "holidays",
    "phases",
    "baseline_as_of_review",
)


def _table_exists(cur, table: str) -> bool:
    cur.execute("SELECT to_regclass(%s)", (f"public.{table}",))
    return cur.fetchone()[0] is not None


def _count(cur, table: str) -> int:
    cur.execute(f"SELECT count(*) FROM public.{table}")
    return cur.fetchone()[0]


def _hash(cur, table: str) -> str:
    # to_jsonb includes every column; md5 is computed server-side so no row
    # data crosses the connection or appears in logs.
    cur.execute(
        f"SELECT coalesce(md5(string_agg(to_jsonb(t)::text, E'\\n' ORDER BY t)), '') "
        f"FROM public.{table} t"
    )
    return cur.fetchone()[0]


def snapshot(dsn: str) -> dict:
    out = {}
    with psycopg.connect(dsn, connect_timeout=15) as conn:
        with conn.cursor() as cur:
            cur.execute("SET statement_timeout = '60s'")
            for table in HASHED_TABLES:
                if _table_exists(cur, table):
                    out[table] = {
                        "count": _count(cur, table),
                        "hash": _hash(cur, table),
                    }
            for table in COUNTED_TABLES:
                if _table_exists(cur, table):
                    out[table] = {"count": _count(cur, table)}
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-db-url", required=True)
    parser.add_argument("--target-db-url", required=True)
    args = parser.parse_args()

    try:
        source = snapshot(args.source_db_url)
        target = snapshot(args.target_db_url)
    except Exception as exc:  # noqa: BLE001 - never print the DSN
        print(f"SNAPSHOT COMPARISON FAILED: {type(exc).__name__}")
        return 1

    problems = []
    for table in sorted(set(source) | set(target)):
        left = source.get(table)
        right = target.get(table)
        if left is None or right is None:
            problems.append(f"{table}: missing on one side")
            continue
        if left["count"] != right["count"]:
            problems.append(
                f"{table}: count {left['count']} != {right['count']}"
            )
            continue
        if "hash" in left and left["hash"] != right["hash"]:
            problems.append(f"{table}: row hash differs")
        print(
            f"{table}: count={left['count']} "
            f"hash={left.get('hash', '-')[:12]}"
        )

    if problems:
        print("SNAPSHOT COMPARISON FAILED:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print("SNAPSHOT COMPARISON PASSED: counts and row hashes match.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
