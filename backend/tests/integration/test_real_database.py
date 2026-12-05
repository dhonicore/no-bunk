"""Authenticated integration tests against real PostgreSQL + PostgREST.

Run with the harness in ``scripts/run_integration_tests.sh``. Every test uses
a disposable user and cleans up its rows; no production data is touched.
"""

from __future__ import annotations

import concurrent.futures
import os

import httpx
import pytest

from .conftest import (
    JAVA_ID,
    LAB_ID,
    MATH_ID,
    delete_records,
    insert_baseline,
)

pytestmark = pytest.mark.skipif(
    not all([
        os.environ.get("NOBUNK_INTEGRATION_API_URL"),
        os.environ.get("NOBUNK_INTEGRATION_DB_URL"),
        os.environ.get("NOBUNK_INTEGRATION_PRIVATE_KEY_PATH"),
    ]),
    reason="integration harness not configured",
)

PAST_MONDAY = "2026-11-30"
PAST_TUESDAY = "2026-12-01"
BASELINE_CUTOFF = "2026-09-30"


def _mark(client, subject_id, date, status, session_index=0):
    return client.post(
        "/api/attendance/record",
        json={
            "subject_id": subject_id,
            "date": date,
            "status": status,
            "session_index": session_index,
        },
    )


def _dashboard(client):
    resp = client.get("/api/dashboard")
    assert resp.status_code == 200, resp.text
    return resp.json()


def _subject(dashboard, subject_id):
    return next(s for s in dashboard["subjects"] if s["subject_id"] == subject_id)


def test_onboarding_and_baseline_persistence(user_factory, db):
    user_id, _headers, client = user_factory()
    try:
        counts = client.get("/api/onboarding/scheduled-counts")
        assert counts.status_code == 200, counts.text
        body = counts.json()
        assert body["counts_through"] < "2026-12-05"
        assert any(s["subject_id"] == MATH_ID for s in body["subjects"])

        saved = client.post(
            "/api/attendance/baseline",
            json={"baselines": [
                {"subject_id": MATH_ID, "conducted": 4, "present": 3},
                {"subject_id": JAVA_ID, "conducted": 2, "present": 2},
            ]},
        )
        assert saved.status_code == 200, saved.text

        me = client.get("/api/users/me")
        assert me.status_code == 200
        assert me.json()["onboarded"] is True

        baselines = client.get("/api/attendance/baseline")
        assert baselines.status_code == 200, baselines.text
        rows = {b["subject_id"]: b for b in baselines.json()["baselines"]}
        assert rows[MATH_ID]["conducted"] == 4
        assert rows[MATH_ID]["present"] == 3
        assert rows[MATH_ID]["as_of_date"] is not None
        assert rows[MATH_ID]["edit_mode"] == "inclusive"

        with db.cursor() as cur:
            cur.execute(
                "SELECT conducted, present FROM attendance_baselines "
                "WHERE user_id = %s AND subject_id = %s",
                (user_id, MATH_ID),
            )
            assert cur.fetchone() == (4, 3)
    finally:
        client.close()


def test_home_and_history_marking(user_factory, db):
    user_id, _headers, client = user_factory()
    try:
        insert_baseline(db, user_id, MATH_ID, 10, 9, BASELINE_CUTOFF)
        resp = _mark(client, MATH_ID, PAST_MONDAY, "present")
        assert resp.status_code == 200, resp.text

        today = client.get(f"/api/forecast/today?target_date={PAST_MONDAY}")
        assert today.status_code == 200, today.text
        math = next(c for c in today.json()["classes"] if c["subject_id"] == MATH_ID)
        assert math["recorded_status"] == "present"

        records = client.get("/api/attendance/records")
        assert records.status_code == 200
        assert len(records.json()["records"]) == 1

        dash = _dashboard(client)
        math_stats = _subject(dash, MATH_ID)
        assert math_stats["total_conducted"] == 11
        assert math_stats["total_present"] == 10

        deleted = client.delete(
            "/api/attendance/record",
            params={"subject_id": MATH_ID, "date": PAST_MONDAY},
        )
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True
        assert client.get("/api/attendance/records").json()["records"] == []
    finally:
        delete_records(db, user_id)
        client.close()


def test_present_absent_undo_reload(user_factory, db):
    user_id, _headers, client = user_factory()
    try:
        insert_baseline(db, user_id, MATH_ID, 10, 9, BASELINE_CUTOFF)
        assert _mark(client, MATH_ID, PAST_MONDAY, "present").status_code == 200
        assert _mark(client, MATH_ID, PAST_MONDAY, "absent").status_code == 200

        records = client.get("/api/attendance/records").json()["records"]
        assert len(records) == 1
        assert records[0]["status"] == "absent"

        dash = _dashboard(client)
        math_stats = _subject(dash, MATH_ID)
        assert math_stats["total_conducted"] == 11
        assert math_stats["total_present"] == 9

        assert client.delete(
            "/api/attendance/record",
            params={"subject_id": MATH_ID, "date": PAST_MONDAY},
        ).json()["deleted"] is True
        assert client.get("/api/attendance/records").json()["records"] == []
        assert _subject(_dashboard(client), MATH_ID)["total_conducted"] == 10
    finally:
        delete_records(db, user_id)
        client.close()


def test_multi_session_classes(user_factory, db):
    user_id, _headers, client = user_factory()
    try:
        insert_baseline(db, user_id, JAVA_ID, 5, 5, BASELINE_CUTOFF)
        # Monday has two Java sessions. The aggregate row must weight both.
        resp = _mark(client, JAVA_ID, PAST_MONDAY, "present")
        assert resp.status_code == 200, resp.text
        rows = client.get("/api/attendance/records").json()["records"]
        assert len(rows) == 1
        assert rows[0]["session_count"] == 2
        assert _subject(_dashboard(client), JAVA_ID)["total_conducted"] == 7

        client.delete(
            "/api/attendance/record",
            params={"subject_id": JAVA_ID, "date": PAST_MONDAY},
        )
        # Per-slot rows: one present, one absent.
        assert _mark(client, JAVA_ID, PAST_MONDAY, "present", session_index=1).status_code == 200
        assert _mark(client, JAVA_ID, PAST_MONDAY, "absent", session_index=2).status_code == 200
        rows = client.get("/api/attendance/records").json()["records"]
        assert len(rows) == 2
        assert {r["session_index"] for r in rows} == {1, 2}
        stats = _subject(_dashboard(client), JAVA_ID)
        assert stats["total_conducted"] == 7
        assert stats["total_present"] == 6
    finally:
        delete_records(db, user_id)
        client.close()


def test_baseline_boundaries(user_factory, db):
    user_id, _headers, client = user_factory()
    try:
        insert_baseline(db, user_id, MATH_ID, 10, 9, BASELINE_CUTOFF)
        covered = _mark(client, MATH_ID, "2026-09-28", "present")
        assert covered.status_code == 400, covered.text
        assert "baseline" in covered.json()["detail"].lower()

        before = _mark(client, MATH_ID, "2026-09-29", "present")
        assert before.status_code == 400, before.text

        after = _mark(client, MATH_ID, "2026-10-05", "present")
        assert after.status_code == 200, after.text
    finally:
        delete_records(db, user_id)
        client.close()


def test_target_changes_and_forecast(user_factory):
    _user_id, _headers, client = user_factory()
    try:
        resp = client.patch("/api/users/me", json={"attendance_target": 75})
        assert resp.status_code == 200, resp.text
        forecast = client.get("/api/forecast/semester")
        assert forecast.status_code == 200, forecast.text
        body = forecast.json()
        assert body["planning_target"] == 75.0
        assert body["status_target"] == 75.0

        invalid = client.patch("/api/users/me", json={"attendance_target": 82})
        assert invalid.status_code == 422, invalid.text

        restored = client.patch("/api/users/me", json={"attendance_target": 85})
        assert restored.status_code == 200
    finally:
        client.close()


def test_concurrent_writes_do_not_double_count(user_factory, db):
    user_id, _headers, client = user_factory()
    try:
        insert_baseline(db, user_id, MATH_ID, 10, 9, BASELINE_CUTOFF)

        def write(i: int):
            status = "present" if i % 2 == 0 else "absent"
            return _mark(client, MATH_ID, PAST_MONDAY, status).status_code

        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
            statuses = list(pool.map(write, range(10)))
        assert all(code == 200 for code in statuses), statuses

        rows = client.get("/api/attendance/records").json()["records"]
        assert len(rows) == 1
        stats = _subject(_dashboard(client), MATH_ID)
        assert stats["total_conducted"] == 11
        assert stats["total_present"] in (9, 10)
    finally:
        delete_records(db, user_id)
        client.close()


def test_duplicate_requests_are_idempotent(user_factory, db):
    user_id, _headers, client = user_factory()
    try:
        insert_baseline(db, user_id, MATH_ID, 10, 9, BASELINE_CUTOFF)
        for _ in range(3):
            assert _mark(client, MATH_ID, PAST_MONDAY, "present").status_code == 200
        assert len(client.get("/api/attendance/records").json()["records"]) == 1
        assert _subject(_dashboard(client), MATH_ID)["total_conducted"] == 11

        first = client.delete(
            "/api/attendance/record",
            params={"subject_id": MATH_ID, "date": PAST_MONDAY},
        )
        second = client.delete(
            "/api/attendance/record",
            params={"subject_id": MATH_ID, "date": PAST_MONDAY},
        )
        assert first.json()["deleted"] is True
        assert second.json()["deleted"] is False
        assert _subject(_dashboard(client), MATH_ID)["total_conducted"] == 10
    finally:
        delete_records(db, user_id)
        client.close()


def test_cross_user_isolation(user_factory, db):
    user_a, _headers_a, client_a = user_factory()
    user_b, _headers_b, client_b = user_factory()
    try:
        insert_baseline(db, user_a, MATH_ID, 10, 9, BASELINE_CUTOFF)
        assert _mark(client_a, MATH_ID, PAST_MONDAY, "present").status_code == 200

        assert client_b.get("/api/attendance/records").json()["records"] == []
        deleted = client_b.delete(
            "/api/attendance/record",
            params={"subject_id": MATH_ID, "date": PAST_MONDAY},
        )
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is False

        # Direct PostgREST read with B's JWT must not see A's row.
        postgrest = os.environ.get("NOBUNK_INTEGRATION_POSTGREST_URL")
        anon = os.environ.get("NOBUNK_INTEGRATION_ANON_KEY")
        if postgrest and anon:
            headers = {
                "apikey": anon,
                "Authorization": _headers_b["Authorization"],
            }
            resp = httpx.get(
                f"{postgrest}/attendance_records",
                params={"select": "user_id,subject_id,date", "user_id": f"eq.{user_a}"},
                headers=headers,
                timeout=10,
            )
            assert resp.status_code == 200, resp.text
            assert resp.json() == []

            # A direct insert naming another user must be rejected by RLS.
            forged = httpx.post(
                f"{postgrest}/attendance_records",
                json={
                    "user_id": user_a,
                    "subject_id": MATH_ID,
                    "date": PAST_TUESDAY,
                    "status": "present",
                },
                headers=headers,
                timeout=10,
            )
            assert forged.status_code in (401, 403), forged.text
    finally:
        delete_records(db, user_a)
        delete_records(db, user_b)
        client_a.close()
        client_b.close()


def test_bulk_writes_are_idempotent(user_factory, db):
    user_id, _headers, client = user_factory()
    try:
        insert_baseline(db, user_id, MATH_ID, 10, 9, BASELINE_CUTOFF)
        payload = {"records": [
            {"subject_id": MATH_ID, "date": PAST_MONDAY, "status": "present"},
            {"subject_id": JAVA_ID, "date": PAST_MONDAY, "status": "absent"},
        ]}
        first = client.post("/api/attendance/record/bulk", json=payload)
        assert first.status_code == 200, first.text
        second = client.post("/api/attendance/record/bulk", json=payload)
        assert second.status_code == 200, second.text
        assert second.json()["created"] == 0
        assert second.json()["updated"] == 2

        rows = client.get("/api/attendance/records").json()["records"]
        assert len(rows) == 2
        assert _subject(_dashboard(client), MATH_ID)["total_conducted"] == 11
        assert _subject(_dashboard(client), JAVA_ID)["total_conducted"] == 2
    finally:
        delete_records(db, user_id)
        client.close()


def test_direct_postgrest_business_rules(user_factory, db):
    user_id, headers, client = user_factory()
    postgrest = os.environ.get("NOBUNK_INTEGRATION_POSTGREST_URL")
    anon = os.environ.get("NOBUNK_INTEGRATION_ANON_KEY")
    if not postgrest or not anon:
        pytest.skip("direct PostgREST URL not configured")
    pg_headers = {
        "apikey": anon,
        "Authorization": headers["Authorization"],
        "Prefer": "return=representation",
    }
    try:
        insert_baseline(db, user_id, MATH_ID, 10, 9, BASELINE_CUTOFF)

        def insert_record(**overrides):
            row = {
                "user_id": user_id,
                "subject_id": MATH_ID,
                "date": PAST_MONDAY,
                "status": "present",
                "session_count": 1,
                "session_index": 0,
            }
            row.update(overrides)
            return httpx.post(
                f"{postgrest}/attendance_records",
                json=row,
                headers=pg_headers,
                timeout=10,
            )

        # Covered by the baseline.
        assert insert_record(date="2026-09-28").status_code == 400
        # Holiday (seeded 2026-11-23).
        assert insert_record(date="2026-11-23").status_code == 400
        # Unscheduled subject/date (Java on Tuesday).
        assert insert_record(subject_id=JAVA_ID, date=PAST_TUESDAY).status_code == 400
        # Wrong aggregate weight (Java Monday has two sessions).
        assert insert_record(subject_id=JAVA_ID, session_count=1).status_code == 400
        # Cancelled is server-managed.
        assert insert_record(status="cancelled").status_code == 400
        # A valid direct write still works (RLS + triggers agree).
        valid = insert_record()
        assert valid.status_code == 201, valid.text

        # User-editable columns are constrained.
        target = httpx.patch(
            f"{postgrest}/users?id=eq.{user_id}",
            json={"attendance_target": 90},
            headers=pg_headers,
            timeout=10,
        )
        assert target.status_code == 400, target.text
        cohort = httpx.patch(
            f"{postgrest}/users?id=eq.{user_id}",
            json={"section": "Z"},
            headers=pg_headers,
            timeout=10,
        )
        assert cohort.status_code == 400, cohort.text

        # Baselines cannot be deleted by a client.
        deleted = httpx.delete(
            f"{postgrest}/attendance_baselines?user_id=eq.{user_id}",
            headers=pg_headers,
            timeout=10,
        )
        assert deleted.status_code in (401, 403), deleted.text
    finally:
        delete_records(db, user_id)
        client.close()


def test_schedule_engine_and_db_trigger_agree(user_factory, db):
    user_id, _headers, client = user_factory()
    try:
        # replace_day: Saturday 2026-11-28 runs the Monday timetable.
        replaced = _mark(client, MATH_ID, "2026-11-28", "present")
        assert replaced.status_code == 200, replaced.text

        # cancel_subject: Math is cancelled on Monday 2026-11-16.
        cancelled = _mark(client, MATH_ID, "2026-11-16", "present")
        assert cancelled.status_code == 400, cancelled.text

        # IAT blackout range: 2026-11-17..2026-11-18.
        blackout = _mark(client, MATH_ID, "2026-11-17", "present")
        assert blackout.status_code == 400, blackout.text

        # Lab batch A2 has a Monday 09:00 session; the trigger must agree.
        lab = _mark(client, LAB_ID, "2026-11-30", "present")
        assert lab.status_code == 200, lab.text
    finally:
        delete_records(db, user_id)
        client.close()


def test_schema_compatibility(db):
    with db.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'attendance_records' AND column_name = 'session_index'"
        )
        assert cur.fetchone() is not None
        cur.execute(
            "SELECT conname FROM pg_constraint "
            "WHERE conrelid = 'attendance_records'::regclass AND contype = 'u'"
        )
        names = {row[0] for row in cur.fetchall()}
        assert "attendance_records_user_subject_date_slot_key" in names
