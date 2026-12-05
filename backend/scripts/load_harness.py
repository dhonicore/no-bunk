#!/usr/bin/env python3
"""Controlled load test for the NoBunk API (non-production only).

Seeds N disposable users with baselines/records, mints ES256 tokens, and runs
concurrent GET /api/home requests at increasing concurrency. Reports
throughput, p50/p95/p99 latency, error rate, API CPU/RSS and database
transaction/block counters. Stops early when the error rate or p95 crosses a
safe threshold.

Example:
    python backend/scripts/load_harness.py \
        --api-url http://127.0.0.1:8001 \
        --db-url postgresql://postgres:test@127.0.0.1:55432/nobunk \
        --private-key /tmp/.../private.pem \
        --issuer http://127.0.0.1:54321/auth/v1 \
        --users 100 --levels 10,25,50,100 --requests 200
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import statistics
import sys
import time
import uuid
from datetime import datetime, timezone

import httpx
import jwt
import psutil
import psycopg

SEMESTER_ID = "a0000000-0000-0000-0000-000000000001"
MATH_ID = "c0000000-0000-0000-0000-000000000001"
JAVA_ID = "c0000000-0000-0000-0000-000000000002"
LAB_ID = "c0000000-0000-0000-0000-000000000003"
BASELINE_CUTOFF = "2026-09-30"
RECORD_DATE = "2026-11-30"


def _token(private_key: str, issuer: str, kid: str, user_id: str) -> str:
    now = int(datetime.now(timezone.utc).timestamp())
    return jwt.encode(
        {
            "sub": user_id,
            "role": "authenticated",
            "iss": issuer,
            "aud": "authenticated",
            "iat": now,
            "exp": now + 3600,
            "email": f"load-{user_id}@example.com",
        },
        private_key,
        algorithm="ES256",
        headers={"kid": kid},
    )


def _seed(db_url: str, users: int) -> list[str]:
    ids = [str(uuid.uuid4()) for _ in range(users)]
    with psycopg.connect(db_url, autocommit=True) as conn:
        with conn.cursor() as cur:
            for user_id in ids:
                cur.execute(
                    """
                    INSERT INTO users
                        (id, email, name, section, batch, attendance_target,
                         onboarded, semester_id)
                    VALUES (%s, %s, 'Load', 'A', 'A2', 85, TRUE, %s)
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (user_id, f"load-{user_id}@example.com", SEMESTER_ID),
                )
                for subject_id, conducted, present in (
                    (MATH_ID, 10, 9),
                    (JAVA_ID, 8, 7),
                    (LAB_ID, 4, 4),
                ):
                    cur.execute(
                        """
                        INSERT INTO attendance_baselines
                            (user_id, subject_id, conducted, present, as_of_date)
                        VALUES (%s, %s, %s, %s, %s)
                        ON CONFLICT (user_id, subject_id) DO UPDATE SET
                            conducted = EXCLUDED.conducted,
                            present = EXCLUDED.present,
                            as_of_date = EXCLUDED.as_of_date
                        """,
                        (user_id, subject_id, conducted, present, BASELINE_CUTOFF),
                    )
                cur.execute(
                    """
                    INSERT INTO attendance_records
                        (user_id, subject_id, date, status, session_count, session_index)
                    VALUES
                        (%s, %s, %s, 'present', 1, 0),
                        (%s, %s, %s, 'absent', 2, 0),
                        (%s, %s, %s, 'present', 1, 0)
                    ON CONFLICT (user_id, subject_id, date, session_index) DO NOTHING
                    """,
                    (
                        user_id, MATH_ID, RECORD_DATE,
                        user_id, JAVA_ID, RECORD_DATE,
                        user_id, LAB_ID, RECORD_DATE,
                    ),
                )
    return ids


def _cleanup(db_url: str, ids: list[str]) -> None:
    with psycopg.connect(db_url, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM users WHERE id = ANY(%s)", (ids,))


def _db_stats(db_url: str) -> dict:
    with psycopg.connect(db_url, connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT xact_commit, blks_hit, blks_read, tup_returned, tup_fetched
                FROM pg_stat_database WHERE datname = current_database()
                """
            )
            row = cur.fetchone()
            cur.execute("SELECT count(*) FROM pg_stat_activity")
            connections = cur.fetchone()[0]
    return {
        "xact_commit": row[0],
        "blks_hit": row[1],
        "blks_read": row[2],
        "tup_returned": row[3],
        "tup_fetched": row[4],
        "connections": connections,
    }


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(pct / 100 * len(ordered)) - 1))
    return ordered[index]


async def _run_level(
    api_url: str,
    tokens: list[str],
    concurrency: int,
    requests: int,
    path: str,
) -> dict:
    semaphore = asyncio.Semaphore(concurrency)
    latencies: list[float] = []
    errors: list[int] = []
    limits = httpx.Limits(max_connections=concurrency + 10, max_keepalive_connections=concurrency)
    async with httpx.AsyncClient(
        base_url=api_url, timeout=30.0, limits=limits
    ) as client:
        async def one(index: int):
            token = tokens[index % len(tokens)]
            async with semaphore:
                started = time.perf_counter()
                try:
                    resp = await client.get(
                        path, headers={"Authorization": f"Bearer {token}"}
                    )
                    latencies.append((time.perf_counter() - started) * 1000)
                    if resp.status_code != 200:
                        errors.append(resp.status_code)
                except Exception:
                    latencies.append((time.perf_counter() - started) * 1000)
                    errors.append(0)

        started = time.perf_counter()
        await asyncio.gather(*(one(i) for i in range(requests)))
        elapsed = time.perf_counter() - started

    return {
        "concurrency": concurrency,
        "requests": requests,
        "elapsed_s": round(elapsed, 3),
        "throughput_rps": round(requests / elapsed, 2) if elapsed else 0,
        "p50_ms": round(_percentile(latencies, 50), 1),
        "p95_ms": round(_percentile(latencies, 95), 1),
        "p99_ms": round(_percentile(latencies, 99), 1),
        "mean_ms": round(statistics.fmean(latencies), 1) if latencies else 0,
        "error_count": len(errors),
        "error_rate": round(len(errors) / max(1, requests), 4),
        "error_statuses": sorted(set(errors)),
    }


async def main_async(args) -> int:
    private_key = open(args.private_key, encoding="utf-8").read()
    ids = _seed(args.db_url, args.users)
    tokens = [_token(private_key, args.issuer, args.kid, uid) for uid in ids]
    api_process = psutil.Process(args.api_pid) if args.api_pid else None
    results = []
    try:
        # Warm the semester context cache before measuring.
        async with httpx.AsyncClient(base_url=args.api_url, timeout=30.0) as client:
            await client.get(
                "/api/home", headers={"Authorization": f"Bearer {tokens[0]}"}
            )

        for level in args.levels:
            before_db = _db_stats(args.db_url)
            before_cpu = api_process.cpu_times() if api_process else None
            before_rss = api_process.memory_info().rss if api_process else None
            started = time.perf_counter()
            result = await _run_level(
                args.api_url, tokens, level, args.requests, args.path
            )
            wall = time.perf_counter() - started
            after_db = _db_stats(args.db_url)
            after_cpu = api_process.cpu_times() if api_process else None
            after_rss = api_process.memory_info().rss if api_process else None

            result["db_xact_per_s"] = round(
                (after_db["xact_commit"] - before_db["xact_commit"]) / wall, 1
            )
            result["db_connections"] = after_db["connections"]
            if api_process and before_cpu and after_cpu:
                cpu_s = (
                    (after_cpu.user - before_cpu.user)
                    + (after_cpu.system - before_cpu.system)
                )
                result["api_cpu_pct"] = round(cpu_s / wall * 100, 1)
                result["api_rss_mb"] = round(after_rss / (1024 * 1024), 1)
            results.append(result)
            print(json.dumps(result, sort_keys=True))
            if result["error_rate"] > args.max_error_rate:
                print("STOP: error rate threshold exceeded", file=sys.stderr)
                break
            if result["p95_ms"] > args.max_p95_ms:
                print("STOP: p95 threshold exceeded", file=sys.stderr)
                break
    finally:
        _cleanup(args.db_url, ids)

    print(json.dumps({"results": results}, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api-url", required=True)
    parser.add_argument("--db-url", required=True)
    parser.add_argument("--private-key", required=True)
    parser.add_argument("--issuer", required=True)
    parser.add_argument("--kid", default="int-kid")
    parser.add_argument("--users", type=int, default=100)
    parser.add_argument("--levels", default="10,25,50,100")
    parser.add_argument("--requests", type=int, default=200)
    parser.add_argument("--path", default="/api/home")
    parser.add_argument("--api-pid", type=int, default=0)
    parser.add_argument("--max-error-rate", type=float, default=0.05)
    parser.add_argument("--max-p95-ms", type=float, default=5000)
    args = parser.parse_args()
    args.levels = [int(x) for x in args.levels.split(",") if x.strip()]
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    sys.exit(main())
