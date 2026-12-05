"""Phase 1 regressions: a failed read must never look like empty data.

Each test fails exactly one database table and asserts the endpoint returns a
typed 503 (transient) or 500 (schema/permission) instead of a 200 payload with
zeroed or missing attendance. A separate test proves a legitimate empty result
still returns 200.
"""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.auth import get_current_user_id
from app.core.database import get_user_db
from app.core.errors import DependencyIncompatible, DependencyUnavailable
from app.main import app
from app.services.semester import (
    invalidate_semester_cache,
    load_attendance_totals,
    load_attendance_totals_and_today_status,
)
from app.services.target import resolve_targets

USER_ID = "11111111-1111-1111-1111-111111111111"
SEMESTER_ID = "a0000000-0000-0000-0000-000000000001"


class _Table:
    def __init__(self, db, name):
        self._db = db
        self._name = name
        self._filters: dict = {}
        self._ranges: list = []

    def select(self, *args):
        return self

    def eq(self, key, value):
        self._filters[key] = value
        return self

    def in_(self, key, values):
        self._filters[key] = set(values)
        return self

    def lte(self, key, value):
        self._ranges.append((key, "<=", value))
        return self

    def gte(self, key, value):
        self._ranges.append((key, ">=", value))
        return self

    def order(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def execute(self):
        if self._name in self._db.fail_tables:
            if self._db.fail_mode == "schema":
                raise _APIError("column does not exist", code="42703")
            raise httpx.ConnectError("database unavailable")
        rows = self._db.store.get(self._name, [])
        matched = []
        for row in rows:
            if not all(
                (row.get(k) in v) if isinstance(v, set) else (row.get(k) == v)
                for k, v in self._filters.items()
            ):
                continue
            ok = True
            for key, op, bound in self._ranges:
                value = row.get(key)
                if value is None:
                    ok = False
                elif op == "<=" and not str(value) <= str(bound):
                    ok = False
                elif op == ">=" and not str(value) >= str(bound):
                    ok = False
                if not ok:
                    break
            if ok:
                matched.append(dict(row))
        return SimpleNamespace(data=matched)


class _APIError(Exception):
    def __init__(self, message, code):
        super().__init__(message)
        self.message = message
        self.code = code


class _DB:
    def __init__(self, store, fail_tables=(), fail_mode="transient"):
        self.store = store
        self.fail_tables = set(fail_tables)
        self.fail_mode = fail_mode

    def table(self, name):
        return _Table(self, name)


def _store():
    return {
        "users": [{
            "id": USER_ID, "email": "u@example.com", "name": "U",
            "section": "A", "batch": "A2", "attendance_target": 85,
            "onboarded": True, "semester_id": SEMESTER_ID,
        }],
        "semester_config": [{
            "id": SEMESTER_ID, "name": "Sem",
            "start_date": "2026-09-08", "end_date": "2026-12-31",
        }],
        "subjects": [{
            "id": "subj-1", "semester_id": SEMESTER_ID,
            "name": "Math", "is_lab": False,
        }],
        "timetable_entries": [{
            "id": "tt-1", "semester_id": SEMESTER_ID, "section": "A",
            "batch": None, "day_of_week": 0, "subject_id": "subj-1",
            "start_time": "10:00", "end_time": "11:00", "room": "R1",
            "is_lab": False,
        }],
        "holidays": [],
        "timetable_overrides": [],
        "events": [],
        "phases": [{
            "semester_id": SEMESTER_ID, "name": "IAT 1",
            "start_date": "2026-09-08", "end_date": "2026-12-31",
            "target_pct": 75,
        }],
        "attendance_baselines": [{
            "subject_id": "subj-1", "conducted": 10, "present": 9,
            "as_of_date": "2026-09-30",
        }],
        "attendance_records": [],
    }


def _client(db):
    app.dependency_overrides[get_current_user_id] = lambda: USER_ID
    app.dependency_overrides[get_user_db] = lambda: db
    return TestClient(app)


@pytest.fixture(autouse=True)
def _clear_overrides():
    invalidate_semester_cache()
    yield
    app.dependency_overrides.clear()
    invalidate_semester_cache()


@pytest.mark.parametrize("table", ["attendance_baselines", "attendance_records"])
def test_service_totals_raise_on_each_failed_read(table):
    db = _DB(_store(), fail_tables={table})
    with pytest.raises(DependencyUnavailable):
        load_attendance_totals(db, USER_ID, ["subj-1"])
    with pytest.raises(DependencyUnavailable):
        load_attendance_totals_and_today_status(
            db, USER_ID, ["subj-1"], "2026-10-01"
        )


def test_target_resolution_raises_on_phase_failure():
    db = _DB(_store(), fail_tables={"phases"})
    with pytest.raises(DependencyUnavailable):
        resolve_targets(db, 85, SEMESTER_ID, __import__("datetime").date(2026, 10, 1))


@pytest.mark.parametrize("path", [
    "/api/home",
    "/api/dashboard",
    "/api/forecast/semester",
    "/api/forecast/today",
])
@pytest.mark.parametrize("table", [
    "attendance_baselines",
    "attendance_records",
    "phases",
    "semester_config",
    "timetable_entries",
    "holidays",
    "timetable_overrides",
    "events",
    "subjects",
])
def test_read_endpoints_fail_closed_on_each_table(path, table):
    db = _DB(_store(), fail_tables={table})
    resp = _client(db).get(path, headers={"Authorization": "Bearer x"})
    assert resp.status_code == 503, (path, table, resp.text)
    assert resp.json()["detail"] == (
        "A required service is temporarily unavailable. Please retry."
    )


def test_schema_mismatch_is_500_not_503():
    db = _DB(_store(), fail_tables={"attendance_records"}, fail_mode="schema")
    resp = _client(db).get("/api/home", headers={"Authorization": "Bearer x"})
    assert resp.status_code == 500, resp.text
    assert "temporarily misconfigured" in resp.json()["detail"]


def test_legitimate_empty_attendance_is_200():
    store = _store()
    store["attendance_baselines"] = []
    store["attendance_records"] = []
    resp = _client(_DB(store)).get("/api/home", headers={"Authorization": "Bearer x"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["dashboard"]["total_conducted"] == 0
    assert body["dashboard"]["subjects"][0]["total_conducted"] == 0


def test_semesters_endpoint_fails_closed(monkeypatch):
    db = _DB(_store(), fail_tables={"semester_config"})
    monkeypatch.setattr("app.routes.semesters.get_db", lambda: db)
    resp = _client(db).get("/api/semesters")
    assert resp.status_code == 503, resp.text
