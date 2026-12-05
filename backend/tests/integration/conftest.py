"""Fixtures for real PostgreSQL/PostgREST integration tests.

These tests are skipped unless the harness environment is present. They never
run against production: the harness creates a disposable database and the
tests only touch rows they create.
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone

import httpx
import jwt
import pytest

API_URL = os.environ.get("NOBUNK_INTEGRATION_API_URL")
DB_URL = os.environ.get("NOBUNK_INTEGRATION_DB_URL")
PRIVATE_KEY_PATH = os.environ.get("NOBUNK_INTEGRATION_PRIVATE_KEY_PATH")
ISSUER = os.environ.get("NOBUNK_INTEGRATION_ISSUER", "http://127.0.0.1:54321/auth/v1")
KID = os.environ.get("NOBUNK_INTEGRATION_KID", "int-kid")
SEMESTER_ID = "a0000000-0000-0000-0000-000000000001"
MATH_ID = "c0000000-0000-0000-0000-000000000001"
JAVA_ID = "c0000000-0000-0000-0000-000000000002"
LAB_ID = "c0000000-0000-0000-0000-000000000003"

pytestmark = pytest.mark.skipif(
    not all([API_URL, DB_URL, PRIVATE_KEY_PATH]),
    reason="integration harness not configured",
)


def _private_key() -> str:
    with open(PRIVATE_KEY_PATH, encoding="utf-8") as handle:
        return handle.read()


def make_token(sub: str, email: str | None = None) -> str:
    now = int(datetime.now(timezone.utc).timestamp())
    payload = {
        "sub": sub,
        "role": "authenticated",
        "iss": ISSUER,
        "aud": "authenticated",
        "iat": now,
        "exp": now + 3600,
    }
    if email:
        payload["email"] = email
    return jwt.encode(
        payload, _private_key(), algorithm="ES256", headers={"kid": KID}
    )


@pytest.fixture(scope="session")
def db():
    import psycopg

    with psycopg.connect(DB_URL, autocommit=True) as conn:
        yield conn


@pytest.fixture(scope="session", autouse=True)
def seed_base(db):
    """Idempotent shared schedule used by every integration test."""
    with db.cursor() as cur:
        cur.execute(
            """
            INSERT INTO semester_config (id, name, start_date, end_date)
            VALUES (%s, 'Integration Semester', '2026-09-08', '2026-12-31')
            ON CONFLICT (id) DO NOTHING
            """,
            (SEMESTER_ID,),
        )
        for subject_id, name, is_lab in (
            (MATH_ID, "Math", False),
            (JAVA_ID, "Java", False),
            (LAB_ID, "Lab", True),
        ):
            cur.execute(
                """
                INSERT INTO subjects (id, semester_id, name, is_lab)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (id) DO NOTHING
                """,
                (subject_id, SEMESTER_ID, name, is_lab),
            )
        cur.execute(
            "SELECT count(*) FROM timetable_entries WHERE semester_id = %s",
            (SEMESTER_ID,),
        )
        if cur.fetchone()[0] == 0:
            cur.executemany(
                """
                INSERT INTO timetable_entries
                    (semester_id, section, batch, day_of_week, subject_id,
                     start_time, end_time, room, is_lab)
                VALUES (%s, 'A', NULL, %s, %s, %s, %s, 'R1', %s)
                """,
                [
                    (SEMESTER_ID, 0, MATH_ID, "10:00", "11:00", False),
                    (SEMESTER_ID, 0, JAVA_ID, "11:00", "12:00", False),
                    (SEMESTER_ID, 0, JAVA_ID, "12:00", "13:00", False),
                    (SEMESTER_ID, 1, MATH_ID, "10:00", "11:00", False),
                ],
            )
            cur.execute(
                """
                INSERT INTO timetable_entries
                    (semester_id, section, batch, day_of_week, subject_id,
                     start_time, end_time, room, is_lab)
                VALUES (%s, 'A', 'A2', 0, %s, '09:00', '10:00', 'Lab 102', TRUE)
                """,
                (SEMESTER_ID, LAB_ID),
            )
        cur.execute(
            """
            INSERT INTO phases (semester_id, name, start_date, end_date, target_pct, is_active)
            SELECT %s, 'IAT 1', '2026-09-08', '2026-12-31', 75, TRUE
            WHERE NOT EXISTS (
                SELECT 1 FROM phases WHERE semester_id = %s AND name = 'IAT 1'
            )
            """,
            (SEMESTER_ID, SEMESTER_ID),
        )
        cur.execute(
            """
            INSERT INTO holidays (semester_id, date, name)
            VALUES (%s, '2026-11-23', 'Integration holiday')
            ON CONFLICT (semester_id, date) DO NOTHING
            """,
            (SEMESTER_ID,),
        )
        # Schedule-resolution fixtures used by the engine/trigger agreement
        # test. Seeded before the first API call so the 60 s semester cache
        # sees them.
        cur.execute(
            """
            INSERT INTO timetable_overrides
                (semester_id, override_date, override_type, target_day_of_week, notes)
            SELECT %s, '2026-11-28', 'replace_day', 0, 'integration replace'
            WHERE NOT EXISTS (
                SELECT 1 FROM timetable_overrides
                WHERE semester_id = %s AND override_date = '2026-11-28'
            )
            """,
            (SEMESTER_ID, SEMESTER_ID),
        )
        cur.execute(
            """
            INSERT INTO timetable_overrides
                (semester_id, override_date, override_type, subject_id, notes)
            SELECT %s, '2026-11-16', 'cancel_subject', %s, 'integration cancel'
            WHERE NOT EXISTS (
                SELECT 1 FROM timetable_overrides
                WHERE semester_id = %s AND override_date = '2026-11-16'
            )
            """,
            (SEMESTER_ID, MATH_ID, SEMESTER_ID),
        )
        cur.execute(
            """
            INSERT INTO events (semester_id, title, date, category, notes)
            SELECT %s, 'Integration IAT', '2026-11-17', 'iat',
                   'End date: 2026-11-18'
            WHERE NOT EXISTS (
                SELECT 1 FROM events
                WHERE semester_id = %s AND title = 'Integration IAT'
            )
            """,
            (SEMESTER_ID, SEMESTER_ID),
        )


@pytest.fixture
def api():
    with httpx.Client(base_url=API_URL, timeout=20.0) as client:
        yield client


@pytest.fixture
def user_factory(db, api):
    """Create a disposable authenticated user and delete it afterwards."""
    created: list[str] = []

    def _make() -> tuple[str, dict[str, str], httpx.Client]:
        user_id = str(uuid.uuid4())
        token = make_token(user_id, email=f"it-{user_id}@example.com")
        headers = {"Authorization": f"Bearer {token}"}
        client = httpx.Client(base_url=API_URL, headers=headers, timeout=20.0)
        resp = client.get("/api/users/me")
        assert resp.status_code == 200, resp.text
        # Section A has an A2 lab rotation in the seeded timetable.
        resp = client.post("/api/onboarding/cohort", json={"section": "A", "batch": "A2"})
        assert resp.status_code == 200, resp.text
        created.append(user_id)
        return user_id, headers, client

    yield _make

    with db.cursor() as cur:
        for user_id in created:
            cur.execute("DELETE FROM users WHERE id = %s", (user_id,))
    for user_id in created:
        # Clients are closed by the tests that create them; nothing else to do.
        pass


def insert_baseline(db, user_id: str, subject_id: str, conducted: int, present: int, as_of: str):
    with db.cursor() as cur:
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
            (user_id, subject_id, conducted, present, as_of),
        )


def delete_records(db, user_id: str):
    with db.cursor() as cur:
        cur.execute("DELETE FROM attendance_records WHERE user_id = %s", (user_id,))
