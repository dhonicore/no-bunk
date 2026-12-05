#!/usr/bin/env python3
"""Run the real PostgreSQL/PostgREST integration suite.

Starts (or reuses) a disposable database, applies the production migration
chain, starts PostgREST + a JWKS proxy + the FastAPI app, runs
``tests/integration`` and tears everything down.

Requirements: psycopg, PyJWT, cryptography, httpx, a container runtime
(podman or docker) for PostgREST. The database itself may be a local service
or a container; pass ``--db-url``.

Example (CI):
    python backend/scripts/run_integration_tests.py \
        --db-url postgresql://postgres:postgres@127.0.0.1:5432/nobunk \
        --reset-db

Never point this at production: it drops and recreates the target database.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import jwt
import psycopg
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from psycopg import sql

BACKEND = Path(__file__).resolve().parents[1]
MIGRATIONS = [
    "001_initial_schema.sql",
    "005_rls_production.sql",
    "006_baseline_as_of_date.sql",
    "007_cancel_subject_override.sql",
    "008_baseline_as_of_review.sql",
    "009_shared_tables_read_only.sql",
    "010_record_session_count.sql",
    "011_drop_legacy_permissive_policies.sql",
    "012_hardening.sql",
    "013_record_session_index.sql",
    "014_database_boundary_rules.sql",
]


def _b64(n: int) -> str:
    return base64.urlsafe_b64encode(n.to_bytes(32, "big")).rstrip(b"=").decode()


def _free_port(start: int) -> int:
    for port in range(start, start + 100):
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError("no free port")


def _wait(url: str, *, headers: dict | None = None, timeout: float = 30.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            resp = httpx.get(url, headers=headers, timeout=2.0)
            if resp.status_code < 500:
                return resp
            last = f"HTTP {resp.status_code}"
        except Exception as exc:  # noqa: BLE001
            last = type(exc).__name__
        time.sleep(0.25)
    raise RuntimeError(f"timed out waiting for {url}: {last}")


def _apply_sql(dsn: str, path: Path):
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(path.read_text(encoding="utf-8"))


def _reset_database(db_url: str):
    parsed = psycopg.conninfo.conninfo_to_dict(db_url)
    dbname = parsed.get("dbname")
    if not dbname:
        raise RuntimeError("db-url must include a database name")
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


def _runtime() -> str:
    for candidate in ("podman", "docker"):
        if shutil.which(candidate):
            return candidate
    raise RuntimeError("podman or docker is required for PostgREST")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--db-url",
        default=os.environ.get(
            "NOBUNK_TEST_DB_URL",
            "postgresql://postgres:postgres@127.0.0.1:5432/nobunk",
        ),
    )
    parser.add_argument("--reset-db", action="store_true")
    parser.add_argument("--keep", action="store_true", help="leave services running")
    parser.add_argument("--pytest-args", default="")
    args = parser.parse_args()

    runtime = _runtime()
    work = Path(tempfile.mkdtemp(prefix="nobunk-int-"))
    processes: list[subprocess.Popen] = []
    container = f"nobunk-int-postgrest-{os.getpid()}"
    api_port = _free_port(18001)
    proxy_port = _free_port(15432)
    rest_port = _free_port(13001)

    try:
        if args.reset_db:
            _reset_database(args.db_url)
        _apply_sql(args.db_url, BACKEND / "scripts" / "test_db_bootstrap.sql")
        for name in MIGRATIONS:
            _apply_sql(args.db_url, BACKEND / "migrations" / name)
        _apply_sql(args.db_url, BACKEND / "scripts" / "test_db_grants.sql")

        # Key material for the API's ES256/JWKS verification and PostgREST.
        key = ec.generate_private_key(ec.SECP256R1())
        nums = key.public_key().public_numbers()
        jwk = {
            "kty": "EC", "crv": "P-256", "x": _b64(nums.x), "y": _b64(nums.y),
            "alg": "ES256", "use": "sig", "kid": "int-kid",
        }
        (work / "jwks.json").write_text(json.dumps({"keys": [jwk]}))
        (work / "public.jwk").write_text(json.dumps(jwk))
        (work / "private.pem").write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        now = int(time.time())
        issuer = f"http://127.0.0.1:{proxy_port}/auth/v1"
        anon = jwt.encode(
            {
                "role": "anon", "iss": issuer, "aud": "authenticated",
                "iat": now, "exp": now + 86400,
            },
            key, algorithm="ES256", headers={"kid": "int-kid"},
        )
        (work / "anon.jwt").write_text(anon)

        parsed = psycopg.conninfo.conninfo_to_dict(args.db_url)
        db_host = parsed.get("host", "127.0.0.1")
        db_port = parsed.get("port", "5432")
        db_name = parsed.get("dbname", "nobunk")
        db_user = parsed.get("user", "postgres")
        db_pass = parsed.get("password", "postgres")
        pg_dsn = (
            f"postgres://authenticator:authpass@{db_host}:{db_port}/{db_name}"
        )

        subprocess.run(
            [
                runtime, "run", "-d", "--rm", "--name", container,
                "--network", "host",
                "-e", f"PGRST_DB_URI={pg_dsn}",
                "-e", "PGRST_DB_SCHEMAS=public",
                "-e", "PGRST_DB_ANON_ROLE=anon",
                "-e", f"PGRST_JWT_SECRET={(work / 'public.jwk').read_text()}",
                "-e", f"PGRST_SERVER_PORT={rest_port}",
                "-e", "PGRST_LOG_LEVEL=error",
                "docker.io/postgrest/postgrest:v12.2.12",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )

        proxy = subprocess.Popen(
            [
                sys.executable,
                str(BACKEND / "tests" / "integration" / "proxy.py"),
                str(work / "jwks.json"),
                f"http://127.0.0.1:{rest_port}",
                str(proxy_port),
            ],
            cwd=BACKEND,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        processes.append(proxy)

        env = {
            **os.environ,
            "SUPABASE_URL": f"http://127.0.0.1:{proxy_port}",
            "SUPABASE_KEY": anon,
            "ENVIRONMENT": "development",
            "RATE_LIMIT_ENABLED": "false",
            "CORS_ORIGINS": "http://localhost:5173",
        }
        api = subprocess.Popen(
            [
                sys.executable, "-m", "uvicorn", "app.main:app",
                "--host", "127.0.0.1", "--port", str(api_port),
            ],
            cwd=BACKEND,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        processes.append(api)

        _wait(f"http://127.0.0.1:{api_port}/api/health")
        ready = _wait(f"http://127.0.0.1:{api_port}/api/ready")
        if ready.status_code != 200:
            raise RuntimeError(f"API not ready: {ready.status_code} {ready.text}")

        test_env = {
            **os.environ,
            "NOBUNK_INTEGRATION_API_URL": f"http://127.0.0.1:{api_port}",
            "NOBUNK_INTEGRATION_DB_URL": args.db_url,
            "NOBUNK_INTEGRATION_PRIVATE_KEY_PATH": str(work / "private.pem"),
            "NOBUNK_INTEGRATION_ISSUER": issuer,
            "NOBUNK_INTEGRATION_KID": "int-kid",
            "NOBUNK_INTEGRATION_POSTGREST_URL": f"http://127.0.0.1:{proxy_port}/rest/v1",
            "NOBUNK_INTEGRATION_ANON_KEY": anon,
        }
        cmd = [sys.executable, "-m", "pytest", "-q", "tests/integration"]
        if args.pytest_args:
            cmd.extend(args.pytest_args.split())
        result = subprocess.run(cmd, cwd=BACKEND, env=test_env)
        return result.returncode
    finally:
        if not args.keep:
            for proc in processes:
                proc.terminate()
            for proc in processes:
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
            subprocess.run(
                [runtime, "rm", "-f", container],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            shutil.rmtree(work, ignore_errors=True)
        else:
            print(f"kept services: api={api_port} proxy={proxy_port} rest={rest_port}")
            print(f"workdir={work}")


if __name__ == "__main__":
    raise SystemExit(main())
