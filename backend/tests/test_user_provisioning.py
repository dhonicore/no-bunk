"""
NoBunk V2 — User Provisioning Tests

Regression tests for first-time Google users.

Root cause covered: no backend route ever INSERTed into `users`,
so a newly authenticated Google user (Supabase Auth UUID with no
seeded row) got 404 from GET /api/users/me, then 404 from
scheduled-counts and PATCH /me — a dead end by construction.

Fixed behavior:
- GET /api/users/me creates the row on first login (get-or-create).
- PATCH /api/users/me upserts (creates when missing).
- Existing rows are never modified except via explicit PATCH fields.
- New rows default semester_id to the latest semester so onboarding
  step 2 (scheduled counts) works immediately.
- Email/name are prefilled from JWT claims when available.
"""

from types import SimpleNamespace
from fastapi.testclient import TestClient

from app.core.auth import get_current_user_id
from app.core.database import get_user_db
from app.main import app
from app.routes.users import _provision_defaults


FRESH_USER = "33333333-3333-3333-3333-333333333333"
OTHER_USER = "44444444-4444-4444-4444-444444444444"
SEMESTER_ID = "a0000000-0000-0000-0000-000000000001"


class _FakeAPIError(Exception):
    """Duck-typed stand-in for postgrest.APIError (has .code and .message)."""

    def __init__(self, message, code="23505"):
        super().__init__(message)
        self.message = message
        self.code = code


class _FakeTable:
    """Minimal in-memory PostgREST stand-in: select/insert/update + eq/order."""

    def __init__(self, db, table):
        self._db = db
        self._table = table
        self._filters: dict = {}
        self._updates: dict | None = None
        self._insert_rows: list | None = None

    def select(self, *args):
        return self

    def eq(self, key, value):
        self._filters[key] = value
        return self

    def order(self, *args, **kwargs):
        return self

    def insert(self, rows):
        self._insert_rows = rows if isinstance(rows, list) else [rows]
        return self

    def update(self, data):
        self._updates = data
        return self

    def execute(self):
        rows = self._db.store.setdefault(self._table, [])
        if self._insert_rows is not None:
            if self._db.on_insert is not None:
                self._db.on_insert(self._insert_rows)
            if self._db.fail_insert:
                raise Exception("duplicate key value violates unique constraint")
            if self._table == "users":
                # Enforce users_email_key like Postgres (RLS-invisible rows
                # still conflict — this is what production does).
                for row in self._insert_rows:
                    for existing in rows:
                        if (existing.get("email") == row.get("email")
                                and existing.get("id") != row.get("id")):
                            raise _FakeAPIError(
                                'duplicate key value violates unique constraint "users_email_key"'
                            )
            rows.extend(self._insert_rows)
            return SimpleNamespace(data=[dict(r) for r in self._insert_rows])
        if self._updates is not None:
            matched = [r for r in rows if all(r.get(k) == v for k, v in self._filters.items())]
            for r in matched:
                r.update(self._updates)
            return SimpleNamespace(data=[dict(r) for r in matched])
        matched = [r for r in rows if all(r.get(k) == v for k, v in self._filters.items())]
        return SimpleNamespace(data=[dict(r) for r in matched])


class _FakeDB:
    """In-memory Supabase client stand-in with race-simulation hooks."""

    def __init__(self, store=None, on_insert=None, fail_insert=False):
        self.store: dict = store or {}
        self.on_insert = on_insert
        self.fail_insert = fail_insert

    def table(self, name):
        return _FakeTable(self, name)


def _seed_semester(store):
    store["semester_config"] = [{"id": SEMESTER_ID, "name": "3rd Semester ISE"}]


def _client_for(user_id, fake_db):
    app.dependency_overrides[get_current_user_id] = lambda: user_id
    app.dependency_overrides[get_user_db] = lambda: fake_db
    return TestClient(app)


def test_first_time_google_user_provisioned():
    """GET /me with no existing row creates it (id=sub, onboarded=false, semester set)."""
    fake_db = _FakeDB()
    _seed_semester(fake_db.store)
    try:
        client = _client_for(FRESH_USER, fake_db)
        resp = client.get("/api/users/me", headers={"Authorization": "Bearer x"})
        assert resp.status_code == 200, resp.text
        row = resp.json()
        assert row["id"] == FRESH_USER
        assert row["onboarded"] is False
        assert row["semester_id"] == SEMESTER_ID
        assert row["email"] == f"{FRESH_USER}@placeholder.invalid"
        print("  OK  First-time Google user provisioned on GET /me")
    finally:
        app.dependency_overrides.clear()


def test_second_login_no_duplicate():
    """Repeat GET /me returns the same row; store holds exactly one row."""
    fake_db = _FakeDB()
    _seed_semester(fake_db.store)
    try:
        client = _client_for(FRESH_USER, fake_db)
        first = client.get("/api/users/me", headers={"Authorization": "Bearer x"}).json()
        second = client.get("/api/users/me", headers={"Authorization": "Bearer x"}).json()
        assert first == second
        assert len(fake_db.store["users"]) == 1
        print("  OK  Repeat login returns same row, no duplicates")
    finally:
        app.dependency_overrides.clear()


def test_patch_missing_user_creates():
    """PATCH /me on a missing user creates the row with updates applied."""
    fake_db = _FakeDB()
    _seed_semester(fake_db.store)
    try:
        client = _client_for(FRESH_USER, fake_db)
        resp = client.patch(
            "/api/users/me",
            json={"name": "New User", "section": "A", "batch": "A1"},
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 200, resp.text
        row = resp.json()["user"]
        assert row["id"] == FRESH_USER
        assert row["name"] == "New User"
        assert row["batch"] == "A1"
        assert len(fake_db.store["users"]) == 1
        print("  OK  PATCH /me upserts a missing user")
    finally:
        app.dependency_overrides.clear()


def test_patch_existing_user_no_overwrite():
    """PATCH on an existing user changes only sent fields."""
    fake_db = _FakeDB()
    _seed_semester(fake_db.store)
    fake_db.store["users"] = [{
        "id": FRESH_USER,
        "email": "real@example.com",
        "name": "Original",
        "section": "A",
        "batch": "A2",
        "attendance_target": 85,
        "onboarded": True,
        "semester_id": SEMESTER_ID,
    }]
    try:
        client = _client_for(FRESH_USER, fake_db)
        resp = client.patch(
            "/api/users/me",
            json={"name": "Renamed"},
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 200, resp.text
        row = resp.json()["user"]
        assert row["name"] == "Renamed"
        assert row["email"] == "real@example.com"
        assert row["batch"] == "A2"
        assert row["attendance_target"] == 85
        assert row["onboarded"] is True
        assert row["semester_id"] == SEMESTER_ID
        print("  OK  PATCH touches only sent fields, nothing else overwritten")
    finally:
        app.dependency_overrides.clear()


def test_provision_prefills_email_and_name_from_claims():
    """JWT email / user_metadata.name prefill the new row."""
    fake_db = _FakeDB()
    _seed_semester(fake_db.store)
    claims = {"email": "frodo@shire.gg", "user_metadata": {"name": "Frodo"}}
    row = _provision_defaults(OTHER_USER, claims, fake_db)
    assert row["id"] == OTHER_USER
    assert row["email"] == "frodo@shire.gg"
    assert row["name"] == "Frodo"
    assert row["semester_id"] == SEMESTER_ID
    print("  OK  Claims prefill email and name")


def test_provision_placeholder_email_unique_per_user():
    """Missing email claim falls back to a per-user unique placeholder."""
    fake_db = _FakeDB()
    a = _provision_defaults(FRESH_USER, {}, fake_db)
    b = _provision_defaults(OTHER_USER, {}, fake_db)
    assert a["email"] != b["email"]
    assert FRESH_USER in a["email"] and OTHER_USER in b["email"]
    print("  OK  Placeholder emails are unique per user")


def test_provision_without_semesters_leaves_null():
    """No semesters in DB → semester_id stays None (endpoints keep old behavior)."""
    fake_db = _FakeDB()
    row = _provision_defaults(FRESH_USER, {}, fake_db)
    assert row["semester_id"] is None
    print("  OK  No semesters → semester_id None")


def test_concurrent_provision_returns_single_row():
    """INSERT race (concurrent request wins) → re-read returns the row, no 500."""
    fake_db = _FakeDB()
    _seed_semester(fake_db.store)

    def concurrent_insert(rows):
        # Simulate the other request's INSERT landing first
        fake_db.store.setdefault("users", []).append({
            "id": FRESH_USER,
            "email": "racer@example.com",
            "name": "Racer",
        })

    fake_db.on_insert = concurrent_insert
    fake_db.fail_insert = True  # our INSERT then hits the unique constraint
    try:
        client = _client_for(FRESH_USER, fake_db)
        resp = client.get("/api/users/me", headers={"Authorization": "Bearer x"})
        assert resp.status_code == 200, resp.text
        assert resp.json()["id"] == FRESH_USER
        assert len(fake_db.store["users"]) == 1
        print("  OK  INSERT race resolves to the single existing row")
    finally:
        app.dependency_overrides.clear()


def test_different_users_isolated():
    """Two fresh users each get their own row."""
    fake_db = _FakeDB()
    _seed_semester(fake_db.store)
    try:
        client_a = _client_for(FRESH_USER, fake_db)
        row_a = client_a.get("/api/users/me", headers={"Authorization": "Bearer x"}).json()
        app.dependency_overrides.clear()
        client_b = _client_for(OTHER_USER, fake_db)
        row_b = client_b.get("/api/users/me", headers={"Authorization": "Bearer x"}).json()
        assert row_a["id"] == FRESH_USER
        assert row_b["id"] == OTHER_USER
        assert len(fake_db.store["users"]) == 2
        print("  OK  Different fresh users get isolated rows")
    finally:
        app.dependency_overrides.clear()


def test_unauthenticated_me_rejected():
    """GET /me without a token is still 401."""
    client = TestClient(app)
    resp = client.get("/api/users/me")
    assert resp.status_code == 401
    print("  OK  Unauthenticated GET /me still 401")


def test_email_collision_mismatched_id_returns_409():
    """Stale same-email row (different id) → 409, no duplicate, stale untouched.

    Mirrors production: dev-seed row (id=b0000000-...) holds the Google
    email while the JWT sub is a fresh Supabase UUID. Under RLS the stale
    row is invisible, so the unique constraint is the conflict signal.
    """
    import time
    import jwt as pyjwt

    # Real auth dependency (not overridden) so claims flow from a real JWT
    import os
    os.environ["SUPABASE_JWT_SECRET"] = "test-secret-32bytes-long-enough!!"
    os.environ["SUPABASE_URL"] = "https://test.supabase.co"
    from app.core.config import get_settings
    get_settings.cache_clear()
    from app.core.auth import reset_jwks_cache
    reset_jwks_cache()

    STALE_ID = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    NEW_SUB = "cccccccc-cccc-cccc-cccc-cccccccccccc"
    EMAIL = "dhoni@cmrit.ac.in"
    fake_db = _FakeDB()
    fake_db.store["users"] = [{
        "id": STALE_ID, "email": EMAIL, "name": "Stale Seed",
        "section": "A", "batch": "A2", "attendance_target": 85,
        "onboarded": True, "semester_id": SEMESTER_ID,
    }]
    try:
        app.dependency_overrides[get_user_db] = lambda: fake_db
        token = pyjwt.encode(
            {
                "sub": NEW_SUB,
                "email": EMAIL,
                "user_metadata": {"name": "Dhoni"},
                "iss": "https://test.supabase.co/auth/v1",
                "aud": "authenticated",
                "exp": int(time.time()) + 3600,
            },
            "test-secret-32bytes-long-enough!!",
            algorithm="HS256",
        )
        client = TestClient(app)
        resp = client.get("/api/users/me", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 409, resp.text
        assert "already registered" in resp.json()["detail"]
        # No duplicate created, stale row byte-identical
        assert len(fake_db.store["users"]) == 1
        assert fake_db.store["users"][0]["id"] == STALE_ID
        assert fake_db.store["users"][0]["onboarded"] is True
        print("  OK  Email collision → 409, no duplicate, stale row untouched")
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()


def test_is_email_conflict_detection():
    """_is_email_conflict only fires for email unique violations."""
    from app.routes.users import _is_email_conflict

    email_err = _FakeAPIError(
        'duplicate key value violates unique constraint "users_email_key"'
    )
    assert _is_email_conflict(email_err) is True

    pkey_err = Exception(
        'duplicate key value violates unique constraint "users_pkey"'
    )
    assert _is_email_conflict(pkey_err) is False

    generic = Exception("connection reset by peer")
    assert _is_email_conflict(generic) is False
    print("  OK  Email-conflict detection is precise (pkey/network pass through)")


def test_scheduled_counts_provisions_missing_user():
    """Onboarding scheduled-counts auto-provisions instead of 404."""
    fake_db = _FakeDB()
    fake_db.store["semester_config"] = [
        {"id": SEMESTER_ID, "name": "3rd Sem", "start_date": "2026-09-08"}
    ]
    fake_db.store["subjects"] = []
    try:
        client = _client_for(FRESH_USER, fake_db)
        resp = client.get(
            "/api/onboarding/scheduled-counts?section=A&batch=A3",
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["subjects"] == []
        assert len(fake_db.store["users"]) == 1
        assert fake_db.store["users"][0]["id"] == FRESH_USER
        print("  OK  scheduled-counts provisions missing user, no 404")
    finally:
        app.dependency_overrides.clear()


def test_dashboard_provisions_missing_user():
    """Dashboard auto-provisions instead of 404."""
    fake_db = _FakeDB()
    _seed_semester(fake_db.store)
    try:
        client = _client_for(FRESH_USER, fake_db)
        resp = client.get("/api/dashboard", headers={"Authorization": "Bearer x"})
        assert resp.status_code == 200, resp.text
        assert resp.json()["total_subjects"] == 0
        assert len(fake_db.store["users"]) == 1
        print("  OK  Dashboard provisions missing user, no 404")
    finally:
        app.dependency_overrides.clear()


def test_timetable_today_provisions_missing_user():
    """Timetable today auto-provisions instead of 404."""
    fake_db = _FakeDB()
    _seed_semester(fake_db.store)
    try:
        client = _client_for(FRESH_USER, fake_db)
        resp = client.get("/api/timetable/today", headers={"Authorization": "Bearer x"})
        assert resp.status_code == 200, resp.text
        assert len(fake_db.store["users"]) == 1
        print("  OK  Timetable today provisions missing user, no 404")
    finally:
        app.dependency_overrides.clear()


def test_validate_user_provisions():
    """attendance._validate_user ensures the row instead of 404."""
    from app.routes.attendance import _validate_user

    fake_db = _FakeDB()
    _seed_semester(fake_db.store)
    user = _validate_user(fake_db, FRESH_USER, {"email": "a@x.y"})
    assert user["id"] == FRESH_USER
    assert user["email"] == "a@x.y"
    assert len(fake_db.store["users"]) == 1
    print("  OK  _validate_user provisions instead of 404")
