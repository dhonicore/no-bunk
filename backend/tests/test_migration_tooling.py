"""Tooling tests for production migration guards (no production writes).

Pure unit tests run everywhere. Isolated-Postgres tests run only when
SUPABASE_DB_URL points at a disposable database (CI migration job).
They never touch production: they use the provided DSN as-is.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
SCRIPTS = BACKEND / "scripts"


def _run(script: str, *args: str, env_extra: dict | None = None):
    env = dict(os.environ)
    if env_extra is not None:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(SCRIPTS / script), *args],
        capture_output=True,
        text=True,
        env=env,
    )


def test_quiescence_fails_closed_without_dsn():
    env = {k: v for k, v in os.environ.items() if k != "SUPABASE_DB_URL"}
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "production_write_quiescence.py")],
        capture_output=True,
        text=True,
        env=env,
    )
    assert proc.returncode == 1
    assert "SUPABASE_DB_URL" in proc.stdout


def test_freeze_fails_closed_without_dsn():
    env = {k: v for k, v in os.environ.items() if k != "SUPABASE_DB_URL"}
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "production_write_freeze.py"), "--status"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert proc.returncode == 1
    assert "SUPABASE_DB_URL" in proc.stdout


def test_state_fails_closed_without_dsn():
    env = {k: v for k, v in os.environ.items() if k != "SUPABASE_DB_URL"}
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "production_migration_state.py")],
        capture_output=True,
        text=True,
        env=env,
    )
    assert proc.returncode == 1
    assert "SUPABASE_DB_URL" in proc.stdout


def test_quiescence_compare_missing_file_fails_closed(tmp_path):
    # Needs a DSN to get past the first gate; use an unroutable one so the
    # failure is still closed without touching any database.
    proc = _run(
        "production_write_quiescence.py",
        "--compare",
        str(tmp_path / "missing.json"),
        env_extra={"SUPABASE_DB_URL": "postgresql://127.0.0.1:1/none"},
    )
    assert proc.returncode == 1
    assert "QUIESCENCE CHECK FAILED" in proc.stdout


def test_freeze_script_has_required_statements():
    text = (SCRIPTS / "production_write_freeze.py").read_text()
    for stmt in (
        "REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.users",
        "REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.attendance_records",
        "REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.attendance_baselines",
        "GRANT SELECT, INSERT, UPDATE ON public.users TO authenticated",
        "GRANT SELECT, INSERT, UPDATE, DELETE ON public.attendance_records TO authenticated",
        "GRANT SELECT, INSERT, UPDATE ON public.attendance_baselines TO authenticated",
    ):
        assert stmt in text


def test_quiescence_covers_schedule_tables():
    text = (SCRIPTS / "production_write_quiescence.py").read_text()
    for table in (
        "timetable_entries",
        "timetable_overrides",
        "events",
        "holidays",
        "semester_config",
    ):
        assert table in text


def test_workflow_has_db_freeze_and_recovery():
    wf = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "production-migrate.yml"
    text = wf.read_text()
    assert "production_write_freeze.py --freeze" in text
    assert "production_write_freeze.py --unfreeze" in text
    assert "production_migration_state.py" in text
    assert "concurrency:" in text
    assert "lock_timeout" in text
    assert "production.dump.enc" in text
    assert "upload-artifact" in text
    # Plaintext dump must never be an uploaded artifact path: the artifact
    # block may only list .enc / .sha256 files.
    artifact_block = text.split("upload-artifact")[1].split("retention-days")[0]
    assert "production.dump.enc" in artifact_block
    assert "/tmp/production.dump\n" not in artifact_block
    assert "/tmp/production.dump " not in artifact_block


@pytest.mark.skipif(
    not os.environ.get("SUPABASE_DB_URL"),
    reason="isolated Postgres only",
)
def test_quiescence_snapshot_and_compare_roundtrip(tmp_path):
    out = tmp_path / "q.json"
    first = _run("production_write_quiescence.py", "--output", str(out))
    assert first.returncode == 0, first.stdout
    snapshot = json.loads(out.read_text())
    assert set(snapshot) >= {
        "attendance_records",
        "attendance_baselines",
        "users",
        "timetable_entries",
    }
    second = _run("production_write_quiescence.py", "--compare", str(out))
    assert second.returncode == 0, second.stdout
    assert "PASSED" in second.stdout


@pytest.mark.skipif(
    not os.environ.get("SUPABASE_DB_URL"),
    reason="isolated Postgres only",
)
def test_freeze_blocks_authenticated_write_and_unfreeze_restores():
    import psycopg

    dsn = os.environ["SUPABASE_DB_URL"]
    assert _run("production_write_freeze.py", "--freeze").returncode == 0
    try:
        status = _run("production_write_freeze.py", "--status")
        assert status.returncode == 0
        assert '"frozen": true' in status.stdout
        with psycopg.connect(dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute("SET ROLE authenticated")
                with pytest.raises(Exception):
                    cur.execute(
                        "INSERT INTO attendance_records "
                        "(user_id, subject_id, date, status, session_count) "
                        "SELECT u.id, s.id, CURRENT_DATE, 'present', 1 "
                        "FROM users u, subjects s LIMIT 1"
                    )
                cur.execute("RESET ROLE")
    finally:
        assert _run("production_write_freeze.py", "--unfreeze").returncode == 0
    final = _run("production_write_freeze.py", "--status")
    assert final.returncode == 0
    assert '"frozen": false' in final.stdout
