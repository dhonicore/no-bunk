"""P0 regression tests for the audit's top-3 items.

1. GET /api/timetable/semester/{id} must not depend on the embedded
   `subjects(name)` PostgREST join (prod 500 when the schema cache misses
   the FK). It does two plain reads and merges names in Python.
2. Deploy SHA is available via authenticated GET /api/version and the
   frontend build constant, while public GET /api/health stays minimal.
3. PATCH /api/users/me with an invalid attendance_target returns 422
   instead of silently coercing to 85.
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.main import app
from app.models.user import UserPatch


# ── Fake Supabase client ──────────────────────────────────────────

class _FakeTable:
    def __init__(self, db, name):
        self.db = db
        self.name = name

    def select(self, *a, **kw):
        # Record the projection so tests can assert no embedded join is used.
        self.db.seen_selects.append((self.name, a[0] if a else ""))
        return self

    def eq(self, k, v):
        return self

    def order(self, *a, **kw):
        return self

    def limit(self, *a, **kw):
        return self

    def execute(self):
        return SimpleNamespace(data=[dict(r) for r in self.db.store.get(self.name, [])])


class _FakeDB:
    def __init__(self, store):
        self.store = store
        self.seen_selects: list = []

    def table(self, name):
        return _FakeTable(self, name)


def _timetable_store():
    return {
        "timetable_entries": [
            {
                "id": "tt-1", "semester_id": "sem-1", "section": "A",
                "batch": None, "day_of_week": 0, "subject_id": "subj-1",
                "start_time": "09:00", "end_time": "10:00",
                "room": "R1", "is_lab": False,
            },
            {
                "id": "tt-2", "semester_id": "sem-1", "section": "A",
                "batch": None, "day_of_week": 1, "subject_id": "subj-missing",
                "start_time": "09:00", "end_time": "10:00",
                "room": "R1", "is_lab": False,
            },
        ],
        "subjects": [
            {"id": "subj-1", "name": "DSA"},
        ],
    }


# ── 1. timetable/semester no longer needs the FK join ─────────────

def test_timetable_semester_merges_names_without_embedded_join():
    fake = _FakeDB(_timetable_store())
    with patch("app.routes.timetable.get_db", return_value=fake):
        client = TestClient(app)
        resp = client.get("/api/timetable/semester/sem-1")
    assert resp.status_code == 200, resp.text
    entries = resp.json()["entries"]
    assert len(entries) == 2
    # Known subject resolves to its name, preserving the old embedded shape.
    by_id = {e["id"]: e for e in entries}
    assert by_id["tt-1"]["subjects"] == {"name": "DSA"}
    assert by_id["tt-1"]["subject_name"] == "DSA"
    # Unknown subject degrades to None instead of 500.
    assert by_id["tt-2"]["subjects"] is None
    assert by_id["tt-2"]["subject_name"] is None
    # No query may use the embedded subjects(name) join.
    for _table, projection in fake.seen_selects:
        assert "subjects(" not in projection, f"embedded join leaked: {projection!r}"
    print("  OK  /api/timetable/semester merges names without embedded join")


def test_timetable_semester_db_failure_is_500_not_crash():
    class _FailDB:
        def table(self, name):
            raise RuntimeError("db down")

    with patch("app.routes.timetable.get_db", return_value=_FailDB()):
        client = TestClient(app)
        resp = client.get("/api/timetable/semester/sem-1")
    assert resp.status_code == 500
    print("  OK  /api/timetable/semester DB failure → 500 JSON, no traceback leak")


# ── 2. deploy SHA verification without leaking via /api/health ────

def test_health_stays_minimal_but_version_exposes_sha_to_authed():
    from app.main import create_app

    client = TestClient(create_app())
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}

    # Unauthenticated /api/version must not disclose the SHA.
    resp_unauth = client.get("/api/version")
    assert resp_unauth.status_code in (401, 403), resp_unauth.text

    # Authenticated callers get the pinned build SHA for deploy verification.
    from app.core.auth import get_current_user_id

    authed = create_app()
    authed.dependency_overrides[get_current_user_id] = lambda: "user-1"
    try:
        authed_client = TestClient(authed)
        resp_auth = authed_client.get("/api/version")
        assert resp_auth.status_code == 200, resp_auth.text
        body = resp_auth.json()
        assert "sha" in body and isinstance(body["sha"], str) and body["sha"]
        assert "version" in body
    finally:
        authed.dependency_overrides.clear()
    print("  OK  /api/health minimal; /api/version exposes SHA behind auth")


# ── 3. invalid attendance_target → 422 ────────────────────────────

def test_user_patch_invalid_target_raises():
    with pytest.raises(ValidationError):
        UserPatch(attendance_target=99)
    with pytest.raises(ValidationError):
        UserPatch(attendance_target=0)
    # Valid targets still pass through untouched.
    assert UserPatch(attendance_target=75).attendance_target == 75
    assert UserPatch(attendance_target=80).attendance_target == 80
    assert UserPatch(attendance_target=85).attendance_target == 85
    assert UserPatch().attendance_target is None
    print("  OK  UserPatch rejects non-{75,80,85} targets with ValidationError")


def test_patch_me_invalid_target_is_422():
    from app.core.auth import get_current_user_id
    from app.core.database import get_user_db

    class _UsersTable:
        def select(self, *a, **kw):
            return self

        def eq(self, *a, **kw):
            return self

        def execute(self):
            return SimpleNamespace(data=[])

        def update(self, *a, **kw):
            return self

    class _UsersDB:
        def table(self, name):
            return _UsersTable()

    authed = app
    authed.dependency_overrides[get_current_user_id] = lambda: "user-1"
    authed.dependency_overrides[get_user_db] = lambda: _UsersDB()
    try:
        client = TestClient(authed)
        resp = client.patch(
            "/api/users/me",
            json={"attendance_target": 99},
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 422, resp.text
    finally:
        authed.dependency_overrides.pop(get_current_user_id, None)
        authed.dependency_overrides.pop(get_user_db, None)
    print("  OK  PATCH /api/users/me {target:99} → 422")
