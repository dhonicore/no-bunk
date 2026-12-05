"""Schema capability/readiness regressions (migration 013 compatibility)."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.schema import reset_schema_cache
from app.main import app


class _APIError(Exception):
    def __init__(self, message, code):
        super().__init__(message)
        self.message = message
        self.code = code


class _Table:
    def __init__(self, db, name):
        self._db = db
        self._name = name
        self._column = None
        self._filters = {}

    def select(self, column):
        self._column = column
        return self

    def eq(self, key, value):
        self._filters[key] = value
        return self

    def limit(self, *args):
        return self

    def execute(self):
        if self._db.down:
            raise httpx.ConnectError("database unavailable")
        if (self._name, self._column) not in self._db.columns:
            raise _APIError(
                f"column {self._name}.{self._column} does not exist", code="42703"
            )
        if self._name == "schema_capabilities":
            capability = self._filters.get("capability")
            if capability in self._db.capabilities:
                return SimpleNamespace(data=[{"capability": capability}])
            return SimpleNamespace(data=[])
        return SimpleNamespace(data=[])


class _DB:
    def __init__(self, columns, down=False, capabilities=None):
        self.columns = set(columns)
        self.down = down
        self.capabilities = set(capabilities or ())

    def table(self, name):
        return _Table(self, name)


BASE_COLUMNS = {
    ("users", "semester_id"),
    ("attendance_baselines", "as_of_date"),
    ("attendance_records", "session_count"),
    ("schema_capabilities", "capability"),
}


@pytest.fixture(autouse=True)
def _reset():
    reset_schema_cache()
    yield
    reset_schema_cache()


def _client(monkeypatch, db):
    monkeypatch.setattr("app.main.get_db", lambda: db)
    return TestClient(app)


def test_ready_when_013_and_014_present(monkeypatch):
    db = _DB(
        BASE_COLUMNS | {("attendance_records", "session_index")},
        capabilities={"database_boundary_rules"},
    )
    resp = _client(monkeypatch, db).get("/api/ready")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "ready"
    assert body["schema_version"] == 14
    assert body["capabilities"]["per_slot_attendance"] is True
    assert body["capabilities"]["database_boundary_rules"] is True


def test_degraded_before_013(monkeypatch):
    db = _DB(BASE_COLUMNS, capabilities={"database_boundary_rules"})
    resp = _client(monkeypatch, db).get("/api/ready")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["capabilities"]["aggregate_attendance"] is True
    assert body["capabilities"]["per_slot_attendance"] is False


def test_degraded_before_014(monkeypatch):
    db = _DB(BASE_COLUMNS | {("attendance_records", "session_index")})
    resp = _client(monkeypatch, db).get("/api/ready")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["schema_version"] == 13
    assert body["capabilities"]["per_slot_attendance"] is True
    assert body["capabilities"]["database_boundary_rules"] is False


def test_not_ready_when_required_column_missing(monkeypatch):
    db = _DB(BASE_COLUMNS - {("attendance_records", "session_count")})
    resp = _client(monkeypatch, db).get("/api/ready")
    assert resp.status_code == 503, resp.text
    assert resp.json()["status"] == "not_ready"


def test_not_ready_when_database_unreachable(monkeypatch):
    db = _DB(BASE_COLUMNS, down=True)
    resp = _client(monkeypatch, db).get("/api/ready")
    assert resp.status_code == 503, resp.text
    assert resp.json()["database"] == "unavailable"


def test_health_stays_liveness_only(monkeypatch):
    # /api/health must not depend on the database.
    db = _DB(BASE_COLUMNS, down=True)
    resp = _client(monkeypatch, db).get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
