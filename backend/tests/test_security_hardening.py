"""Security-hardening regressions: cohort validation, redacted errors, caps, races."""

from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.auth import get_current_user_id
from app.core.database import get_user_db
from app.main import app
from app.models.attendance import (
    AttendanceBaselineBulk,
    AttendanceRecordBulk,
    AttendanceRecordCreate,
)
from app.models.user import UserPatch
from app.routes import attendance as attendance_route
from app.routes.attendance import mark_record
from tests.test_user_provisioning import (
    FRESH_USER,
    SEMESTER_ID,
    _FakeDB,
    _client_for,
    _seed_semester,
)


class _Table:
    def __init__(self, db, name):
        self._db = db
        self._name = name
        self._op = None
        self._filters = {}
        self._payload = None

    def select(self, *args):
        self._op = "select"
        return self

    def update(self, data):
        self._op = "update"
        self._payload = data
        return self

    def insert(self, rows):
        self._op = "insert"
        self._payload = rows
        return self

    def eq(self, key, value):
        self._filters[key] = value
        return self

    def lte(self, key, value):
        self._filters.setdefault("__lte__", {})[key] = value
        return self

    def gte(self, key, value):
        self._filters.setdefault("__gte__", {})[key] = value
        return self

    def limit(self, *a, **kw):
        return self

    def _matches(self, row):
        if self._name == "users" and self._db.hide_on_select:
            return False
        lte = self._filters.get("__lte__", {})
        gte = self._filters.get("__gte__", {})
        plain = {k: v for k, v in self._filters.items()
                 if k not in ("__lte__", "__gte__")}
        return (all(row.get(k) == v for k, v in plain.items())
                and all(str(row.get(k)) <= str(v) for k, v in lte.items())
                and all(str(row.get(k)) >= str(v) for k, v in gte.items()))

    def execute(self):
        rows = self._db.store.setdefault(self._name, [])
        if self._op == "select":
            return SimpleNamespace(data=[dict(r) for r in rows if self._matches(r)])
        if self._op == "insert":
            payload = self._payload if isinstance(self._payload, list) else [self._payload]
            added = []
            for item in payload:
                row = dict(item)
                row.setdefault("id", f"generated-{len(rows)}")
                rows.append(row)
                added.append(dict(row))
            return SimpleNamespace(data=added)
        if self._op == "update":
            if self._db.update_error is not None:
                raise self._db.update_error
            matched = [r for r in rows if self._matches(r)]
            for row in matched:
                row.update(self._payload)
            if self._db.empty_update:
                if self._db.hide_after_update:
                    self._db.hide_on_select = True
                return SimpleNamespace(data=[])
            return SimpleNamespace(data=[dict(r) for r in matched])
        raise AssertionError(f"unexpected operation {self._op}")


class _DB:
    def __init__(self, store=None, update_error=None, empty_update=False, hide_after_update=False):
        self.store = store or {}
        self.update_error = update_error
        self.empty_update = empty_update
        self.hide_after_update = hide_after_update
        self.hide_on_select = False

    def table(self, name):
        return _Table(self, name)


def _user_store():
    return {
        "semester_config": [{"id": SEMESTER_ID, "name": "Sem", "start_date": "2026-09-08"}],
        "users": [{
            "id": FRESH_USER, "email": "u@example.com", "name": "Old",
            "section": "A", "batch": "A2", "attendance_target": 85,
            "onboarded": True, "semester_id": SEMESTER_ID,
        }],
    }


# ── Finding 1: PATCH cannot set cohort, name is bounded ─────────


def test_user_patch_model_shape():
    assert "section" not in UserPatch.model_fields
    assert "batch" not in UserPatch.model_fields
    assert UserPatch(name="A" * 16).name == "A" * 16
    with pytest.raises(ValidationError):
        UserPatch(name="")
    with pytest.raises(ValidationError):
        UserPatch(name="A" * 17)


def test_patch_cannot_bypass_cohort_validation():
    db = _FakeDB(_user_store())
    try:
        client = _client_for(FRESH_USER, db)
        resp = client.patch(
            "/api/users/me",
            json={"section": "Z", "batch": "A3", "name": "New"},
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 200, resp.text
        row = db.store["users"][0]
        assert row["section"] == "A"
        assert row["batch"] == "A2"
        assert row["name"] == "New"
    finally:
        app.dependency_overrides.clear()


def test_patch_cannot_flip_onboarded():
    store = _user_store()
    store["users"][0]["onboarded"] = False
    db = _FakeDB(store)
    try:
        client = _client_for(FRESH_USER, db)
        resp = client.patch(
            "/api/users/me",
            json={"onboarded": True},
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 200, resp.text
        row = db.store["users"][0]
        assert row["onboarded"] is False
    finally:
        app.dependency_overrides.clear()


def test_patch_name_length_enforced_over_http():
    db = _FakeDB(_user_store())
    try:
        client = _client_for(FRESH_USER, db)
        for name in ("", "A" * 17):
            resp = client.patch(
                "/api/users/me", json={"name": name},
                headers={"Authorization": "Bearer x"},
            )
            assert resp.status_code == 422, resp.text
        assert db.store["users"][0]["name"] == "Old"
    finally:
        app.dependency_overrides.clear()


# ── Finding 2: DB details are logged, never echoed ──────────────


def test_users_errors_are_generic(caplog):
    secret = "SECRET_DB_CONNECTION_DETAIL"
    db = _DB(store=_user_store(), update_error=RuntimeError(secret))
    try:
        app.dependency_overrides[get_current_user_id] = lambda: FRESH_USER
        app.dependency_overrides[get_user_db] = lambda: db
        client = TestClient(app)
        resp = client.patch(
            "/api/users/me", json={"name": "Bob"},
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 500, resp.text
        assert resp.json()["detail"] == "Failed to update user"
        assert secret not in resp.text
        # The raw DB message is never logged (it can contain connection
        # strings or row data); the exception type is enough to investigate.
        assert any("RuntimeError" in r.getMessage() for r in caplog.records)
        assert all(secret not in r.getMessage() for r in caplog.records)
    finally:
        app.dependency_overrides.clear()


def test_onboarding_cohort_error_is_generic(caplog):
    secret = "SECRET_COHORT_DETAIL"
    db = _DB(store=_user_store(), update_error=RuntimeError(secret))
    ctx = SimpleNamespace(entries=[{"section": "A", "batch": "A2"}])
    try:
        app.dependency_overrides[get_current_user_id] = lambda: FRESH_USER
        app.dependency_overrides[get_user_db] = lambda: db
        with patch("app.routes.onboarding.load_semester_context", return_value=ctx):
            resp = TestClient(app).post(
                "/api/onboarding/cohort",
                json={"section": "A", "batch": "A2"},
                headers={"Authorization": "Bearer x"},
            )
        assert resp.status_code == 500, resp.text
        assert resp.json()["detail"] == "Failed to save cohort"
        assert secret not in resp.text
        assert any("RuntimeError" in r.getMessage() for r in caplog.records)
        assert all(secret not in r.getMessage() for r in caplog.records)
    finally:
        app.dependency_overrides.clear()


# ── Finding 3: bounded bulk payloads, no partial writes ─────────


def test_bulk_models_cap_lengths():
    record = {"subject_id": "s1", "date": date(2026, 9, 14), "status": "present"}
    baseline = {"subject_id": "s1", "conducted": 1, "present": 1}
    assert len(AttendanceRecordBulk(records=[record] * 100).records) == 100
    assert len(AttendanceBaselineBulk(baselines=[baseline] * 100).baselines) == 100
    with pytest.raises(ValidationError):
        AttendanceRecordBulk(records=[record] * 101)
    with pytest.raises(ValidationError):
        AttendanceBaselineBulk(baselines=[baseline] * 101)


def test_oversized_bulk_requests_are_rejected_without_writes():
    db = _DB(store=_user_store())
    try:
        client = _client_for(FRESH_USER, db)
        records = [{"subject_id": "s1", "date": "2026-09-14", "status": "present"}] * 101
        resp = client.post(
            "/api/attendance/record/bulk", json={"records": records},
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 422, resp.text

        baselines = [{"subject_id": "s1", "conducted": 1, "present": 1}] * 101
        resp = client.post(
            "/api/attendance/baseline", json={"baselines": baselines},
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 422, resp.text
        assert db.store.get("attendance_records", []) == []
        assert db.store.get("attendance_baselines", []) == []
    finally:
        app.dependency_overrides.clear()


# ── Finding 4: consistent 404 and controlled 409 ────────────────


def test_mark_record_missing_semester_is_404():
    request = SimpleNamespace(state=SimpleNamespace())
    record = AttendanceRecordCreate(
        subject_id="s1", date=date(2026, 9, 14), status="present"
    )
    with patch.object(attendance_route, "_validate_user",
                      return_value={"id": "u", "semester_id": "missing"}), \
         patch.object(attendance_route, "load_semester_context",
                      side_effect=ValueError("no such semester")), \
         pytest.raises(HTTPException) as exc:
        mark_record(record, request, "u", _DB())
    assert exc.value.status_code == 404
    assert exc.value.detail == "Semester not found"


def test_mark_record_race_returns_409():
    conflict = Exception("duplicate key value violates unique constraint")
    conflict.code = "23505"

    class _RaceTable:
        def __init__(self):
            self.op = None

        def select(self, *args):
            self.op = "select"
            return self

        def update(self, data):
            self.op = "update"
            return self

        def insert(self, rows):
            self.op = "insert"
            return self

        def eq(self, key, value):
            return self

        def limit(self, *a, **kw):
            return self

        def execute(self):
            if self.op == "insert":
                raise conflict
            return SimpleNamespace(data=[])

    class _RaceDB:
        def table(self, name):
            return _RaceTable()

    request = SimpleNamespace(state=SimpleNamespace())
    record = AttendanceRecordCreate(
        subject_id="s1", date=date(2026, 9, 14), status="present"
    )
    with patch.object(attendance_route, "_validate_user",
                      return_value={"id": "u", "semester_id": "sem"}), \
         patch.object(attendance_route, "load_semester_context",
                      return_value=SimpleNamespace()), \
         patch.object(attendance_route, "_validate_subject_from_ctx",
                      return_value={"id": "s1"}), \
         patch.object(attendance_route, "_validate_scheduled_from_ctx", return_value=1), \
         pytest.raises(HTTPException) as exc:
        mark_record(record, request, "u", _RaceDB())
    assert exc.value.status_code == 409
    assert "retry" in exc.value.detail.lower()


# ── Finding 4: empty UPDATE results ──────────────────────────────


def test_empty_update_result_that_applied_is_success():
    db = _DB(store=_user_store(), empty_update=True)
    try:
        client = _client_for(FRESH_USER, db)
        resp = client.patch(
            "/api/users/me", json={"name": "Applied"},
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["user"]["name"] == "Applied"
        assert db.store["users"][0]["name"] == "Applied"
    finally:
        app.dependency_overrides.clear()


def test_empty_update_result_hidden_by_rls_returns_503():
    db = _DB(store=_user_store(), empty_update=True, hide_after_update=True)
    try:
        client = _client_for(FRESH_USER, db)
        resp = client.patch(
            "/api/users/me", json={"name": "Applied"},
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 503, resp.text
    finally:
        app.dependency_overrides.clear()


def test_cohort_empty_update_result_verifies_applied_values():
    db = _DB(store=_user_store(), empty_update=True)
    ctx = SimpleNamespace(entries=[{"section": "A", "batch": "A2"}])
    try:
        app.dependency_overrides[get_current_user_id] = lambda: FRESH_USER
        app.dependency_overrides[get_user_db] = lambda: db
        with patch("app.routes.onboarding.load_semester_context", return_value=ctx):
            resp = TestClient(app).post(
                "/api/onboarding/cohort",
                json={"section": "A", "batch": "A2"},
                headers={"Authorization": "Bearer x"},
            )
        assert resp.status_code == 200, resp.text
        assert resp.json() == {"section": "A", "batch": "A2"}
    finally:
        app.dependency_overrides.clear()


def test_cohort_empty_update_result_hidden_by_rls_returns_503():
    db = _DB(store=_user_store(), empty_update=True, hide_after_update=True)
    ctx = SimpleNamespace(entries=[{"section": "A", "batch": "A2"}])
    try:
        app.dependency_overrides[get_current_user_id] = lambda: FRESH_USER
        app.dependency_overrides[get_user_db] = lambda: db
        with patch("app.routes.onboarding.load_semester_context", return_value=ctx):
            resp = TestClient(app).post(
                "/api/onboarding/cohort",
                json={"section": "A", "batch": "A2"},
                headers={"Authorization": "Bearer x"},
            )
        assert resp.status_code == 503, resp.text
    finally:
        app.dependency_overrides.clear()


def test_email_conflict_detail_is_unchanged():
    from app.routes.users import _CONFLICT_DETAIL

    assert "already registered" in _CONFLICT_DETAIL
