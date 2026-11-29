"""Onboarding cohort is persisted BEFORE counts and baselines are computed."""

from datetime import date
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.core.auth import get_current_user_id
from app.core.database import get_user_db
from app.main import app
from app.services.semester import invalidate_semester_cache
from tests.test_user_provisioning import SEMESTER_ID, FRESH_USER, _FakeDB

TODAY = date(2026, 9, 17)  # cutoff 09-16 includes Mon/Tue/Wed lab sessions
SUBJECTS = [
    {"id": "math", "semester_id": SEMESTER_ID, "name": "Math", "is_lab": False},
    {"id": "lab_a1", "semester_id": SEMESTER_ID, "name": "Lab A1", "is_lab": True},
    {"id": "lab_a2", "semester_id": SEMESTER_ID, "name": "Lab A2", "is_lab": True},
    {"id": "lab_a3", "semester_id": SEMESTER_ID, "name": "Lab A3", "is_lab": True},
]


def _db():
    db = _FakeDB()
    db.store["semester_config"] = [{
        "id": SEMESTER_ID, "name": "3rd Sem", "start_date": "2026-09-08",
        "end_date": "2026-12-31",
    }]
    db.store["users"] = [{
        "id": FRESH_USER, "email": "u@example.com", "name": "U",
        "section": "A", "batch": "A2", "attendance_target": 85,
        "onboarded": False, "semester_id": SEMESTER_ID,
    }]
    db.store["subjects"] = [dict(s) for s in SUBJECTS]
    entries = [{
        "id": "theory-mon", "semester_id": SEMESTER_ID, "section": "A", "batch": None,
        "day_of_week": 0, "subject_id": "math", "start_time": "09:00",
        "end_time": "10:00", "is_lab": False,
    }]
    for dow, batch, subject in (
        (0, "A1", "lab_a1"), (1, "A2", "lab_a2"), (2, "A3", "lab_a3"),
    ):
        entries.append({
            "id": f"lab-{batch}", "semester_id": SEMESTER_ID, "section": "A",
            "batch": batch, "day_of_week": dow, "subject_id": subject,
            "start_time": "14:00", "end_time": "16:00", "is_lab": True,
        })
    db.store["timetable_entries"] = entries
    db.store["holidays"] = []
    db.store["timetable_overrides"] = []
    db.store["events"] = []
    db.store["attendance_baselines"] = []
    db.store["attendance_records"] = []
    return db


def _client(user_id, db):
    invalidate_semester_cache()
    app.dependency_overrides[get_current_user_id] = lambda: user_id
    app.dependency_overrides[get_user_db] = lambda: db
    return TestClient(app)


def _release():
    app.dependency_overrides.clear()
    invalidate_semester_cache()


def _counts(client):
    with patch("app.routes.onboarding.today_local", return_value=TODAY):
        resp = client.get(
            "/api/onboarding/scheduled-counts",
            headers={"Authorization": "Bearer x"},
        )
    assert resp.status_code == 200, resp.text
    return {s["subject_id"]: s["scheduled_count"] for s in resp.json()["subjects"]}


@pytest.mark.parametrize("batch,lab_subject", [
    ("A1", "lab_a1"), ("A2", "lab_a2"), ("A3", "lab_a3"),
])
def test_counts_and_baselines_use_the_same_stored_batch(batch, lab_subject):
    db = _db()
    client = _client(FRESH_USER, db)
    try:
        saved = client.post(
            "/api/onboarding/cohort",
            json={"section": "A", "batch": batch},
            headers={"Authorization": "Bearer x"},
        )
        assert saved.status_code == 200, saved.text
        assert db.store["users"][0]["batch"] == batch

        counts = _counts(client)
        assert counts[lab_subject] >= 1, counts
        for other in ("lab_a1", "lab_a2", "lab_a3"):
            if other != lab_subject:
                assert counts[other] == 0, counts

        # Baselines must be accepted with the stored cohort's counts and
        # rejected with another batch's counts.
        with patch("app.routes.attendance.today_local", return_value=TODAY):
            ok = client.post(
                "/api/attendance/baseline",
                json={"baselines": [
                    {"subject_id": sid, "conducted": n, "present": n}
                    for sid, n in counts.items()
                ]},
                headers={"Authorization": "Bearer x"},
            )
        assert ok.status_code == 200, ok.text
        stored = {b["subject_id"]: b["conducted"]
                  for b in db.store["attendance_baselines"]}
        assert stored == counts

        wrong = dict(counts)
        other_lab = "lab_a1" if lab_subject != "lab_a1" else "lab_a2"
        wrong[other_lab] = 1
        with patch("app.routes.attendance.today_local", return_value=TODAY):
            rejected = client.post(
                "/api/attendance/baseline",
                json={"baselines": [
                    {"subject_id": sid, "conducted": n, "present": n}
                    for sid, n in wrong.items()
                ]},
                headers={"Authorization": "Bearer x"},
            )
        assert rejected.status_code == 400, rejected.text
    finally:
        _release()


def test_invalid_cohort_is_rejected_without_changing_the_user():
    db = _db()
    client = _client(FRESH_USER, db)
    try:
        for payload in ({"section": "Z", "batch": "A1"},
                        {"section": "A", "batch": "A9"},
                        {"section": "A", "batch": None}):
            resp = client.post(
                "/api/onboarding/cohort",
                json=payload,
                headers={"Authorization": "Bearer x"},
            )
            assert resp.status_code == 400, (payload, resp.text)
        assert db.store["users"][0]["section"] == "A"
        assert db.store["users"][0]["batch"] == "A2"
    finally:
        _release()


def test_week_timetable_ignores_client_cohort():
    client = _client(FRESH_USER, _db())
    try:
        resp = client.get(
            "/api/timetable/week?section=ZZ&batch=NOPE",
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["section"] == "A"
        assert body["batch"] == "A2"
    finally:
        _release()
