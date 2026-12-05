"""Regression: attendance writes must survive a pre-013 database.

Production was serving the 66e0468 backend against a database where
migration 013 (attendance_records.session_index) had not been applied.
Every POST/DELETE selected or inserted session_index, PostgREST returned
42703, the route raised an unhandled 500, and the browser saw a CORS
failure — the user-facing "Couldn't save attendance" report.

The aggregate path (session_index = 0, the only path the current UI uses)
must keep working on both schemas. Per-slot writes must fail closed with
an actionable 503 until 013 is applied.
"""

from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from postgrest.exceptions import APIError

from tests.test_baseline_cutoff import (
    SUBJ_MATH,
    USER_ID,
    _FakeDB,
    _FakeTable,
    _client,
    _release_client,
    _week1_store,
)


def _missing_column_error() -> APIError:
    return APIError({
        "code": "42703",
        "message": "column attendance_records.session_index does not exist",
        "details": None,
        "hint": None,
    })


class _Pre013Table(_FakeTable):
    """Fake PostgREST table that rejects any reference to session_index."""

    def __init__(self, db, table):
        super().__init__(db, table)
        self._selected = ""
        self._deleting = False
        self._ordering = None

    def select(self, *args, **kwargs):
        self._selected = str(args[0] if args else kwargs.get("columns", ""))
        if "session_index" in self._selected:
            raise _missing_column_error()
        return self

    def eq(self, key, value):
        if key == "session_index":
            raise _missing_column_error()
        return super().eq(key, value)

    def insert(self, rows):
        rows = rows if isinstance(rows, list) else [rows]
        if any("session_index" in row for row in rows):
            raise _missing_column_error()
        return super().insert(rows)

    def upsert(self, rows, on_conflict=None):
        rows = rows if isinstance(rows, list) else [rows]
        if any("session_index" in row for row in rows):
            raise _missing_column_error()
        return super().upsert(rows, on_conflict=on_conflict)

    def delete(self):
        self._deleting = True
        return self

    def order(self, *args, **kwargs):
        self._ordering = (args, kwargs)
        return self

    def execute(self):
        if self._deleting:
            rows = self._db.store.setdefault(self._table, [])
            matched = [
                r for r in rows
                if all(r.get(k) == v for k, v in self._filters.items())
                and all(r.get(k) in vals for k, vals in self._in_filters.items())
            ]
            for r in matched:
                rows.remove(r)
            return SimpleNamespace(data=[dict(r) for r in matched])
        result = super().execute()
        if self._ordering and self._table == "attendance_records":
            args, kwargs = self._ordering
            desc = bool(kwargs.get("desc"))
            key = args[0] if args else "date"
            result.data = sorted(result.data, key=lambda r: r.get(key, ""), reverse=desc)
        return result


class _Pre013DB(_FakeDB):
    def table(self, name):
        return _Pre013Table(self, name)


def _pre013_store() -> dict:
    store = _week1_store()
    store["attendance_records"] = []
    return store


def _post_record(client, subject_id=SUBJ_MATH, target="2026-09-15", status="present", **extra):
    return client.post(
        "/api/attendance/record",
        json={"subject_id": subject_id, "date": target, "status": status, **extra},
    )


def test_aggregate_insert_works_without_session_index_column():
    db = _Pre013DB(_pre013_store())
    try:
        client = _client(USER_ID, db)
        with patch("app.routes.attendance.today_local", return_value=date(2026, 9, 15)):
            resp = _post_record(client)
        assert resp.status_code == 200, resp.text
        rows = db.store["attendance_records"]
        assert len(rows) == 1
        assert rows[0]["status"] == "present"
        assert "session_index" not in rows[0]
        assert resp.json()["data"]["session_index"] == 0
    finally:
        _release_client()


def test_aggregate_update_works_without_session_index_column():
    store = _pre013_store()
    store["attendance_records"] = [{
        "id": "rec-1", "user_id": USER_ID, "subject_id": SUBJ_MATH,
        "date": "2026-09-15", "status": "present", "session_count": 1,
    }]
    db = _Pre013DB(store)
    try:
        client = _client(USER_ID, db)
        with patch("app.routes.attendance.today_local", return_value=date(2026, 9, 15)):
            resp = _post_record(client, status="absent")
        assert resp.status_code == 200, resp.text
        assert len(db.store["attendance_records"]) == 1
        assert db.store["attendance_records"][0]["status"] == "absent"
    finally:
        _release_client()


def test_aggregate_delete_works_without_session_index_column():
    store = _pre013_store()
    store["attendance_records"] = [{
        "id": "rec-1", "user_id": USER_ID, "subject_id": SUBJ_MATH,
        "date": "2026-09-15", "status": "present", "session_count": 1,
    }]
    db = _Pre013DB(store)
    try:
        client = _client(USER_ID, db)
        resp = client.delete(
            f"/api/attendance/record?subject_id={SUBJ_MATH}&date=2026-09-15"
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["deleted"] is True
        assert db.store["attendance_records"] == []
    finally:
        _release_client()


def test_slot_write_fails_closed_without_session_index_column():
    db = _Pre013DB(_pre013_store())
    try:
        client = _client(USER_ID, db)
        with patch("app.routes.attendance.today_local", return_value=date(2026, 9, 15)):
            resp = _post_record(client, session_index=1)
        assert resp.status_code == 503, resp.text
        assert "migration" in resp.json()["detail"].lower()
        assert db.store["attendance_records"] == []
    finally:
        _release_client()


def test_bulk_aggregate_works_without_session_index_column():
    db = _Pre013DB(_pre013_store())
    try:
        client = _client(USER_ID, db)
        with patch("app.routes.attendance.today_local", return_value=date(2026, 9, 15)):
            resp = client.post(
                "/api/attendance/record/bulk",
                json={"records": [
                    {"subject_id": SUBJ_MATH, "date": "2026-09-15", "status": "present"},
                    {"subject_id": SUBJ_MATH, "date": "2026-09-10", "status": "absent"},
                ]},
            )
        assert resp.status_code == 200, resp.text
        assert resp.json()["created"] == 2
        assert all("session_index" not in r for r in db.store["attendance_records"])
    finally:
        _release_client()


def test_bulk_slot_fails_closed_without_session_index_column():
    db = _Pre013DB(_pre013_store())
    try:
        client = _client(USER_ID, db)
        with patch("app.routes.attendance.today_local", return_value=date(2026, 9, 15)):
            resp = client.post(
                "/api/attendance/record/bulk",
                json={"records": [
                    {"subject_id": SUBJ_MATH, "date": "2026-09-15", "status": "present", "session_index": 1},
                ]},
            )
        assert resp.status_code == 503, resp.text
        assert db.store["attendance_records"] == []
    finally:
        _release_client()


def test_record_reads_tolerate_missing_session_index_column():
    store = _pre013_store()
    store["attendance_records"] = [{
        "id": "rec-1", "user_id": USER_ID, "subject_id": SUBJ_MATH,
        "date": "2026-09-15", "status": "present", "session_count": 1,
    }]
    db = _Pre013DB(store)
    try:
        client = _client(USER_ID, db)
        all_records = client.get("/api/attendance/records")
        assert all_records.status_code == 200, all_records.text
        assert all_records.json()["records"][0]["session_index"] == 0

        today = client.get("/api/attendance/records/today?target_date=2026-09-15")
        assert today.status_code == 200, today.text
        assert today.json()["records"][0]["session_index"] == 0
    finally:
        _release_client()
