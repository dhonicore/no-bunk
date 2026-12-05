"""
NoBunk V2 — Cross-semester baseline subject validation regressions.

Covers POST /api/attendance/baseline rejecting subject IDs that do not belong
to the authenticated user's stored semester, while preserving the existing
cohort, cutoff, coverage and upsert behaviour.

Offline: FakeDB only, no network. Usage:
    python -m pytest tests/test_baseline_subject_validation.py -v
"""

from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.core.auth import get_current_user_id
from app.core.database import get_user_db
from app.main import app
from app.services.semester import invalidate_semester_cache

SEMESTER_3 = "a1000000-0000-0000-0000-000000000001"
SEMESTER_5 = "b1000000-0000-0000-0000-000000000005"
USER_ID = "d329fdab-b52a-4fd4-b606-52566b441b92"
OTHER_USER_ID = "c6a2e4f1-8d33-4b92-9f10-1a7c5e2d4b60"

MATH = "subj-math-001"
JAVA = "subj-java-001"
LAB_A1 = "subj-lab-a1"
LAB_A2 = "subj-lab-a2"
LAB_A3 = "subj-lab-a3"
OTHER_SEM_SUBJECT = "subj-semester-5-only"
UNKNOWN_SUBJECT = "00000000-0000-0000-0000-ffffffffffff"

TODAY = date(2026, 9, 21)  # Monday; last class day before today is Friday 09-18
SEMESTER_START = date(2026, 9, 8)
SEMESTER_END = date(2026, 12, 31)

CUTOFF_BY_BATCH = {"A1": "2026-09-16", "A2": "2026-09-17", "A3": "2026-09-18"}
EXPECTED_COUNTS = {
    "A1": {MATH: 1, JAVA: 2, LAB_A1: 2, LAB_A2: 0, LAB_A3: 0},
    "A2": {MATH: 1, JAVA: 2, LAB_A1: 0, LAB_A2: 2, LAB_A3: 0},
    "A3": {MATH: 1, JAVA: 2, LAB_A1: 0, LAB_A2: 0, LAB_A3: 2},
}
ALL_SUBJECTS = [MATH, JAVA, LAB_A1, LAB_A2, LAB_A3]


class _FakeTable:
    def __init__(self, db, table):
        self._db = db
        self._table = table
        self._filters: dict = {}
        self._in_filters: dict = {}
        self._insert_rows: list | None = None
        self._updates: dict | None = None

    def select(self, *args, **kwargs):
        return self

    def eq(self, key, value):
        self._filters[key] = value
        return self

    def in_(self, key, values):
        self._in_filters[key] = set(values)
        return self

    def limit(self, *a, **kw):
        return self

    def insert(self, rows):
        self._insert_rows = rows if isinstance(rows, list) else [rows]
        return self

    def upsert(self, rows, on_conflict=None):
        self._upsert_rows = rows if isinstance(rows, list) else [rows]
        self._on_conflict = on_conflict
        return self

    def update(self, data):
        self._updates = data
        return self

    def execute(self):
        rows = self._db.store.setdefault(self._table, [])
        upsert_rows = getattr(self, "_upsert_rows", None)
        if upsert_rows is not None:
            keys = [k.strip() for k in (getattr(self, "_on_conflict", "") or "").split(",") if k.strip()]
            for row in upsert_rows:
                match = next(
                    (r for r in rows if keys and all(r.get(k) == row.get(k) for k in keys)),
                    None,
                )
                if match is not None:
                    match.update(row)
                else:
                    new_row = dict(row)
                    new_row.setdefault("id", f"fake-{len(rows)}-{new_row.get('subject_id', '')}")
                    rows.append(new_row)
            return SimpleNamespace(data=[dict(r) for r in upsert_rows])
        if self._insert_rows is not None:
            for r in self._insert_rows:
                r.setdefault("id", f"fake-{len(rows)}-{r.get('subject_id', '')}")
                rows.append(dict(r))
            return SimpleNamespace(data=[dict(r) for r in self._insert_rows])
        matched = [r for r in rows if all(r.get(k) == v for k, v in self._filters.items())
                   and all(r.get(k) in vals for k, vals in self._in_filters.items())]
        if self._updates is not None:
            for r in matched:
                r.update(self._updates)
        return SimpleNamespace(data=[dict(r) for r in matched])


class _FakeDB:
    def __init__(self, store=None):
        self.store: dict = store or {}

    def table(self, name):
        return _FakeTable(self, name)


def _entries():
    rows = []
    for dow, sid, batch in (
        (0, MATH, None),
        (1, JAVA, None),
        (2, LAB_A1, "A1"),
        (3, LAB_A2, "A2"),
        (4, LAB_A3, "A3"),
    ):
        rows.append({
            "id": f"entry-{sid}", "semester_id": SEMESTER_3, "section": "A",
            "batch": batch, "day_of_week": dow, "subject_id": sid,
            "start_time": "09:00", "end_time": "10:00", "is_lab": batch is not None,
        })
    return rows


def _store(batch="A2"):
    return {
        "semester_config": [
            {"id": SEMESTER_3, "name": "3rd Sem", "start_date": SEMESTER_START.isoformat(),
             "end_date": SEMESTER_END.isoformat()},
            {"id": SEMESTER_5, "name": "5th Sem", "start_date": SEMESTER_START.isoformat(),
             "end_date": SEMESTER_END.isoformat()},
        ],
        "users": [
            {"id": USER_ID, "email": "student@example.com", "name": "Student",
             "section": "A", "batch": batch, "attendance_target": 85,
             "onboarded": True, "semester_id": SEMESTER_3},
            {"id": OTHER_USER_ID, "email": "other@example.com", "name": "Other",
             "section": "A", "batch": "A2", "attendance_target": 85,
             "onboarded": True, "semester_id": SEMESTER_5},
        ],
        "subjects": [
            {"id": sid, "semester_id": SEMESTER_3, "name": sid, "is_lab": sid.startswith("subj-lab")}
            for sid in ALL_SUBJECTS
        ] + [{"id": OTHER_SEM_SUBJECT, "semester_id": SEMESTER_5,
              "name": "Semester 5 subject", "is_lab": False}],
        "timetable_entries": _entries(),
        "holidays": [],
        "timetable_overrides": [],
        "events": [],
        "attendance_baselines": [],
        "attendance_records": [],
    }


def _client(user_id, db):
    invalidate_semester_cache()
    app.dependency_overrides[get_current_user_id] = lambda: user_id
    app.dependency_overrides[get_user_db] = lambda: db
    return TestClient(app)


def _release():
    app.dependency_overrides.clear()
    invalidate_semester_cache()


def _post(client, baselines):
    with patch("app.routes.attendance.today_local", return_value=TODAY):
        return client.post("/api/attendance/baseline", json={"baselines": baselines})


def _baseline(sid, conducted=0, present=0):
    return {"subject_id": sid, "conducted": conducted, "present": present}


# ── 1. valid subject from the user's semester ──────────────────


def test_subject_from_users_semester_is_accepted():
    db = _FakeDB(_store())
    client = _client(USER_ID, db)
    try:
        resp = _post(client, [_baseline(MATH, 1, 1)])
        assert resp.status_code == 200, resp.text
        rows = db.store["attendance_baselines"]
        assert len(rows) == 1
        assert rows[0]["user_id"] == USER_ID
        assert rows[0]["subject_id"] == MATH
        assert (rows[0]["conducted"], rows[0]["present"]) == (1, 1)
        assert rows[0]["as_of_date"] == CUTOFF_BY_BATCH["A2"]
    finally:
        _release()


def test_zero_count_baseline_for_own_subject_is_accepted():
    db = _FakeDB(_store())
    client = _client(USER_ID, db)
    try:
        resp = _post(client, [_baseline(MATH, 0, 0)])
        assert resp.status_code == 200, resp.text
        assert len(db.store["attendance_baselines"]) == 1
    finally:
        _release()


# ── 2. cross-semester subject ──────────────────────────────────


def test_cross_semester_subject_rejected_even_with_zero_counts():
    db = _FakeDB(_store())
    client = _client(USER_ID, db)
    try:
        resp = _post(client, [_baseline(OTHER_SEM_SUBJECT, 0, 0)])
        assert resp.status_code == 404, resp.text
        detail = resp.json()["detail"]
        assert "Subject not found" in detail
        assert OTHER_SEM_SUBJECT not in detail
        assert SEMESTER_5 not in detail
        assert db.store["attendance_baselines"] == []
    finally:
        _release()


def test_mixed_payload_with_cross_semester_subject_writes_nothing():
    store = _store()
    store["attendance_baselines"] = [{
        "id": "bl-math", "user_id": USER_ID, "subject_id": MATH,
        "conducted": 1, "present": 1, "as_of_date": "2026-09-10",
    }]
    db = _FakeDB(store)
    client = _client(USER_ID, db)
    try:
        resp = _post(client, [_baseline(MATH, 1, 1), _baseline(OTHER_SEM_SUBJECT, 0, 0)])
        assert resp.status_code == 404, resp.text
        assert store["attendance_baselines"] == [{
            "id": "bl-math", "user_id": USER_ID, "subject_id": MATH,
            "conducted": 1, "present": 1, "as_of_date": "2026-09-10",
        }]
    finally:
        _release()


# ── 3. non-existent subject ────────────────────────────────────


def test_nonexistent_subject_rejected():
    db = _FakeDB(_store())
    client = _client(USER_ID, db)
    try:
        resp = _post(client, [_baseline(UNKNOWN_SUBJECT, 0, 0)])
        assert resp.status_code == 404, resp.text
        assert db.store["attendance_baselines"] == []
    finally:
        _release()


# ── 4. other user's inaccessible data ───────────────────────────


def test_other_users_subject_is_rejected_safely():
    store = _store()
    store["attendance_baselines"] = [{
        "id": "bl-other", "user_id": OTHER_USER_ID, "subject_id": OTHER_SEM_SUBJECT,
        "conducted": 3, "present": 2, "as_of_date": "2026-09-10",
    }]
    db = _FakeDB(store)
    client = _client(USER_ID, db)
    try:
        resp = _post(client, [_baseline(OTHER_SEM_SUBJECT, 0, 0)])
        assert resp.status_code == 404, resp.text
        detail = resp.json()["detail"]
        assert not any(leaked in detail for leaked in (
            OTHER_SEM_SUBJECT, OTHER_USER_ID, SEMESTER_5, "other@example.com",
        ))
        assert store["attendance_baselines"] == [{
            "id": "bl-other", "user_id": OTHER_USER_ID, "subject_id": OTHER_SEM_SUBJECT,
            "conducted": 3, "present": 2, "as_of_date": "2026-09-10",
        }]
    finally:
        _release()


def test_other_semester_user_cannot_use_this_semesters_subject():
    store = _store()
    store["attendance_baselines"] = [{
        "id": "bl-other", "user_id": OTHER_USER_ID, "subject_id": OTHER_SEM_SUBJECT,
        "conducted": 3, "present": 2, "as_of_date": "2026-09-10",
    }]
    db = _FakeDB(store)
    client = _client(OTHER_USER_ID, db)
    try:
        resp = _post(client, [_baseline(MATH, 0, 0)])
        assert resp.status_code == 404, resp.text
        assert len(store["attendance_baselines"]) == 1
        assert store["attendance_baselines"][0]["subject_id"] == OTHER_SEM_SUBJECT
    finally:
        _release()


def test_user_without_semester_cannot_set_a_baseline():
    store = _store()
    store["users"][0]["semester_id"] = None
    db = _FakeDB(store)
    client = _client(USER_ID, db)
    try:
        resp = _post(client, [_baseline(MATH, 0, 0)])
        assert resp.status_code == 400, resp.text
        assert store["attendance_baselines"] == []
    finally:
        _release()


def test_missing_semester_fails_closed():
    store = _store()
    store["semester_config"] = [
        s for s in store["semester_config"] if s["id"] != SEMESTER_3
    ]
    db = _FakeDB(store)
    client = _client(USER_ID, db)
    try:
        resp = _post(client, [_baseline(MATH, 0, 0)])
        assert resp.status_code == 404, resp.text
        assert store["attendance_baselines"] == []
    finally:
        _release()


# ── 5. A1 / A2 / A3 cohort behaviour ───────────────────────────


@pytest.mark.parametrize("batch", ["A1", "A2", "A3"])
def test_cohort_specific_baselines_remain_correct(batch):
    db = _FakeDB(_store(batch))
    client = _client(USER_ID, db)
    try:
        counts = EXPECTED_COUNTS[batch]
        resp = _post(client, [
            _baseline(sid, counts[sid], counts[sid]) for sid in ALL_SUBJECTS
        ])
        assert resp.status_code == 200, resp.text
        stored = {b["subject_id"]: b["conducted"] for b in db.store["attendance_baselines"]}
        assert stored == counts
        assert all(b["as_of_date"] == CUTOFF_BY_BATCH[batch]
                   for b in db.store["attendance_baselines"])

        wrong_lab = next(sid for sid in (LAB_A1, LAB_A2, LAB_A3)
                         if sid != next(s for s, n in counts.items() if s.startswith("subj-lab") and n > 0))
        rejected = _post(client, [
            _baseline(sid, counts[sid], counts[sid]) for sid in ALL_SUBJECTS if sid != wrong_lab
        ] + [_baseline(wrong_lab, 1, 1)])
        assert rejected.status_code == 400, rejected.text
    finally:
        _release()


# ── 6. existing baseline upsert ────────────────────────────────


def test_existing_baseline_is_updated_in_place_only_for_matching_subject():
    store = _store()
    store["attendance_baselines"] = [
        {"id": "bl-math", "user_id": USER_ID, "subject_id": MATH,
         "conducted": 0, "present": 0, "as_of_date": "2026-09-10"},
        {"id": "bl-java", "user_id": USER_ID, "subject_id": JAVA,
         "conducted": 1, "present": 1, "as_of_date": "2026-09-10"},
    ]
    db = _FakeDB(store)
    client = _client(USER_ID, db)
    try:
        resp = _post(client, [_baseline(MATH, 1, 1)])
        assert resp.status_code == 200, resp.text
        by_id = {b["id"]: b for b in store["attendance_baselines"]}
        assert len(store["attendance_baselines"]) == 2
        assert by_id["bl-math"]["conducted"] == 1
        assert by_id["bl-math"]["present"] == 1
        assert by_id["bl-math"]["as_of_date"] == CUTOFF_BY_BATCH["A2"]
        assert by_id["bl-java"] == {
            "id": "bl-java", "user_id": USER_ID, "subject_id": JAVA,
            "conducted": 1, "present": 1, "as_of_date": "2026-09-10",
        }
    finally:
        _release()


# ── 7. coverage and cutoff rules ───────────────────────────────


def test_conducted_beyond_scheduled_still_rejected():
    db = _FakeDB(_store())
    client = _client(USER_ID, db)
    try:
        resp = _post(client, [_baseline(MATH, EXPECTED_COUNTS["A2"][MATH] + 1,
                                       EXPECTED_COUNTS["A2"][MATH] + 1)])
        assert resp.status_code == 400, resp.text
        assert "exceeds scheduled" in resp.json()["detail"]
        assert db.store["attendance_baselines"] == []
    finally:
        _release()


def test_record_inside_cutoff_still_blocks_baseline():
    store = _store()
    store["attendance_records"] = [{
        "id": "rec-1", "user_id": USER_ID, "subject_id": MATH,
        "date": "2026-09-14", "status": "present",
    }]
    db = _FakeDB(store)
    client = _client(USER_ID, db)
    try:
        resp = _post(client, [_baseline(MATH, 1, 1)])
        assert resp.status_code == 400, resp.text
        assert "record" in resp.json()["detail"].lower()
        assert store["attendance_baselines"] == []
    finally:
        _release()


def test_cutoff_excludes_todays_session():
    db = _FakeDB(_store())
    client = _client(USER_ID, db)
    try:
        resp = _post(client, [_baseline(MATH, 1, 1)])
        assert resp.status_code == 200, resp.text
        assert db.store["attendance_baselines"][0]["as_of_date"] < TODAY.isoformat()
        assert db.store["attendance_baselines"][0]["as_of_date"] == "2026-09-17"
    finally:
        _release()
