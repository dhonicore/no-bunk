"""
NoBunk V2 — RLS Authorization Tests (Two-User Isolation)

Tests the complete security boundary between two authenticated users.

How it works:
  The backend creates a per-request Supabase client with the user's JWT.
  Supabase evaluates auth.uid() from the JWT sub claim.
  RLS policies (migration 005) check auth.uid() = row owner.

  We simulate the full stack: JWT → auth dependency → user-scoped client
  → mock Supabase with per-user data isolation → verify data boundary.

Test matrix:
  1. User A can access User A's own data
  2. User A cannot read User B's data
  3. User A cannot insert/update data belonging to User B
  4. User B cannot access User A's data
  5. Unauthenticated requests remain rejected
  6. Shared tables (subjects, timetable, events, etc.) work for all users

Usage:
    python -m tests.test_rls
"""

import jwt
import time
import pytest
from unittest.mock import patch, MagicMock, call
from fastapi import FastAPI, Depends, HTTPException
from fastapi.testclient import TestClient
from app.core.auth import get_current_user_id
from app.core.database import get_user_db, get_db
from tests.jwt_helpers import JWKSKeyServer

# ── Test fixtures ─────────────────────────────────────────────

TEST_SECRET = "test-only-secret-not-used-by-the-app"
TEST_SUPABASE_URL = "https://test.supabase.co"
TEST_ISSUER = f"{TEST_SUPABASE_URL}/auth/v1"
TEST_AUDIENCE = "authenticated"
USER_A = "11111111-1111-1111-1111-111111111111"
USER_B = "22222222-2222-2222-2222-222222222222"

_KEY_SERVER: JWKSKeyServer | None = None


@pytest.fixture(autouse=True)
def _es256_keys(monkeypatch):
    """Serve real ES256 signing keys for every test in this module."""
    global TEST_SUPABASE_URL, TEST_ISSUER, _KEY_SERVER
    from app.core.auth import reset_jwks_cache
    from app.core.config import get_settings

    reset_jwks_cache()
    with JWKSKeyServer() as server:
        _KEY_SERVER = server
        TEST_SUPABASE_URL = server.base_url
        TEST_ISSUER = server.issuer
        monkeypatch.delenv("SUPABASE_JWT_SECRET", raising=False)
        monkeypatch.setenv("SUPABASE_URL", server.base_url)
        monkeypatch.setenv("SUPABASE_KEY", "test-anon-key")
        get_settings.cache_clear()
        yield
        _KEY_SERVER = None
    get_settings.cache_clear()
    reset_jwks_cache()


def _make_token(sub: str = USER_A, exp: int | None = None, **kwargs) -> str:
    return _KEY_SERVER.token(sub, exp=exp, **kwargs)


def _setup_settings(monkeypatch):
    # The autouse fixture already configured URL/settings; keep this helper
    # for call-site compatibility and ensure a clean JWKS cache.
    monkeypatch.setenv("SUPABASE_URL", TEST_SUPABASE_URL)
    monkeypatch.setenv("SUPABASE_KEY", "test-anon-key")
    from app.core.config import get_settings
    get_settings.cache_clear()
    from app.core.auth import reset_jwks_cache
    reset_jwks_cache()


class RLSMockClient:
    """Simulates Supabase RLS at the application level.

    Stores per-user data and enforces auth.uid() = row owner
    on user-scoped tables.  Shared tables are readable by all.
    """

    def __init__(self, auth_token: str | None):
        self._auth_token = auth_token
        self._user_id = self._extract_uid(auth_token) if auth_token else None
        # Per-user data stores
        self._data = {
            "users": {
                USER_A: [{"id": USER_A, "email": "a@test.com", "name": "User A", "section": "A", "batch": "A1", "semester_id": "sem-1"}],
                USER_B: [{"id": USER_B, "email": "b@test.com", "name": "User B", "section": "A", "batch": "A2", "semester_id": "sem-1"}],
            },
            "attendance_records": {
                USER_A: [{"id": "rec-a1", "user_id": USER_A, "subject_id": "subj-1", "date": "2026-09-15", "status": "present"}],
                USER_B: [{"id": "rec-b1", "user_id": USER_B, "subject_id": "subj-1", "date": "2026-09-15", "status": "absent"}],
            },
            "attendance_baselines": {
                USER_A: [{"id": "bl-a1", "user_id": USER_A, "subject_id": "subj-1", "conducted": 10, "present": 8}],
                USER_B: [{"id": "bl-b1", "user_id": USER_B, "subject_id": "subj-1", "conducted": 10, "present": 7}],
            },
            # Shared tables — visible to all authenticated users
            "subjects": [{"id": "subj-1", "name": "DSA", "is_lab": False, "semester_id": "sem-1"}],
            "semester_config": [{"id": "sem-1", "name": "3rd Sem ISE", "start_date": "2026-09-08", "end_date": "2026-12-31"}],
            "timetable_entries": [{"id": "tt-1", "semester_id": "sem-1", "section": "A", "day_of_week": 0, "subject_id": "subj-1"}],
            "holidays": [{"id": "hol-1", "semester_id": "sem-1", "date": "2026-09-17", "name": "Ganesh Chaturthi"}],
            "events": [{"id": "ev-1", "semester_id": "sem-1", "title": "IAT 1", "date": "2026-10-01", "category": "iat"}],
            "phases": [{"id": "ph-1", "semester_id": "sem-1", "name": "IAT 1", "start_date": "2026-09-08", "end_date": "2026-09-30", "target_pct": 85}],
            "timetable_overrides": [],
        }
        # Track all calls for assertion
        self.calls = []

    @staticmethod
    def _extract_uid(token: str) -> str | None:
        # Test double only: the real auth dependency has already verified
        # the signature before the token reaches PostgREST. The mock just
        # needs the subject to emulate auth.uid() for RLS.
        try:
            payload = jwt.decode(token, options={"verify_signature": False})
            return payload.get("sub")
        except Exception:
            return None

    def table(self, table_name: str):
        self.calls.append(("table", table_name))
        return _TableProxy(self, table_name)


class _TableProxy:
    """Simulates PostgREST query builder with RLS enforcement."""

    def __init__(self, client: RLSMockClient, table: str):
        self._client = client
        self._table = table
        self._filters = {}
        self._select_cols = None
        self._order_col = None
        self._order_desc = False
        self._insert_data = None
        self._update_data = None
        self._is_delete = False

    def select(self, cols: str = "*"):
        self._select_cols = cols
        return self

    def eq(self, col: str, val):
        self._filters[col] = val
        return self

    def order(self, col: str, desc: bool = False):
        self._order_col = col
        self._order_desc = desc
        return self

    def limit(self, *a, **kw):
        return self

    def insert(self, data):
        self._insert_data = data
        return self

    def update(self, data):
        self._update_data = data
        return self

    def delete(self):
        self._is_delete = True
        return self

    def execute(self):
        c = self._client
        t = self._table

        # ── INSERT ──
        if self._insert_data is not None:
            rows = self._insert_data if isinstance(self._insert_data, list) else [self._insert_data]
            result_data = []
            for row in rows:
                # RLS CHECK: auth.uid() must match user_id
                uid_col = "user_id" if "user_id" in row else "id"
                if t in ("users", "attendance_records", "attendance_baselines"):
                    if c._user_id is None:
                        raise HTTPException(status_code=403, detail="RLS: anonymous role cannot insert into user-scoped table")
                    if row.get(uid_col) != c._user_id:
                        raise HTTPException(status_code=403, detail=f"RLS: new row violates row-level security policy (auth.uid()={c._user_id} ≠ {uid_col}={row.get(uid_col)})")
                # Insert into store
                store = c._data.setdefault(t, [])
                if isinstance(store, dict):
                    store[c._user_id] = store.get(c._user_id, [])
                    if isinstance(store[c._user_id], list):
                        store[c._user_id].append(row)
                else:
                    store.append(row)
                result_data.append(row)
            return MagicMock(data=result_data)

        # ── UPDATE ──
        if self._update_data is not None:
            store = c._data.get(t, {})
            if isinstance(store, dict):
                rows = store.get(c._user_id, [])
                updated = []
                for row in rows:
                    if all(row.get(k) == v for k, v in self._filters.items()):
                        row.update(self._update_data)
                        updated.append(row)
                return MagicMock(data=updated)
            return MagicMock(data=[])

        # ── DELETE ──
        if self._is_delete:
            store = c._data.get(t, {})
            if isinstance(store, dict):
                rows = store.get(c._user_id, [])
                remaining = [r for r in rows if not all(r.get(k) == v for k, v in self._filters.items())]
                store[c._user_id] = remaining
            return MagicMock(data=[])

        # ── SELECT ──
        if t in ("users", "attendance_records", "attendance_baselines"):
            # RLS USING: auth.uid() = owner column
            if c._user_id is None:
                return MagicMock(data=[])  # anon sees nothing
            store = c._data.get(t, {})
            if isinstance(store, dict):
                rows = store.get(c._user_id, [])
            else:
                rows = [r for r in store if r.get("user_id") == c._user_id]
        else:
            # Shared table: visible to all
            store = c._data.get(t, [])
            if isinstance(store, dict):
                rows = []
                for uid_rows in store.values():
                    rows.extend(uid_rows)
            else:
                rows = list(store)

        # Apply filters
        filtered = [r for r in rows if all(r.get(k) == v for k, v in self._filters.items())]

        # Apply ordering
        if self._order_col:
            filtered.sort(key=lambda r: r.get(self._order_col, ""), reverse=self._order_desc)

        return MagicMock(data=filtered)


# ══════════════════════════════════════════════════════════════
# SECTION 1: JWT forwarding creates correct per-user clients
# ══════════════════════════════════════════════════════════════


def test_get_user_db_creates_client_with_jwt(monkeypatch):
    """get_user_db creates a Supabase client with the user's JWT in Authorization header."""
    _setup_settings(monkeypatch)

    captured = {}

    def fake_create_client(url, key, options=None):
        captured["url"] = url
        captured["key"] = key
        captured["options"] = options
        mock_client = MagicMock()
        mock_client.table.return_value.select.return_value.execute.return_value = MagicMock(data=[])
        return mock_client

    app = FastAPI()

    @app.get("/test")
    def route(user_id: str = Depends(get_current_user_id), db=Depends(get_user_db)):
        return {"user_id": user_id}

    token = _make_token(sub=USER_A)
    with patch("app.core.database.create_client", side_effect=fake_create_client):
        client = TestClient(app)
        resp = client.get("/test", headers={"Authorization": f"Bearer {token}"})

    assert resp.status_code == 200
    assert captured["url"] == TEST_SUPABASE_URL
    assert captured["key"] == "test-anon-key"
    assert captured["options"].headers["Authorization"] == f"Bearer {token}"
    assert "apikey" not in captured["options"].headers
    print("  OK  get_user_db creates client with user's JWT")


def test_different_users_get_different_clients(monkeypatch):
    """Each user gets a separate Supabase client with their own JWT."""
    _setup_settings(monkeypatch)

    auth_headers = []

    def fake_create_client(url, key, options=None):
        auth_headers.append(options.headers.get("Authorization"))
        mock = MagicMock()
        mock.table.return_value.select.return_value.execute.return_value = MagicMock(data=[])
        return mock

    app = FastAPI()

    @app.get("/test")
    def route(user_id: str = Depends(get_current_user_id), db=Depends(get_user_db)):
        return {"user_id": user_id}

    token_a = _make_token(sub=USER_A)
    token_b = _make_token(sub=USER_B)

    with patch("app.core.database.create_client", side_effect=fake_create_client):
        client = TestClient(app)
        client.get("/test", headers={"Authorization": f"Bearer {token_a}"})
        client.get("/test", headers={"Authorization": f"Bearer {token_b}"})

    assert len(auth_headers) == 2
    assert auth_headers[0] == f"Bearer {token_a}"
    assert auth_headers[1] == f"Bearer {token_b}"
    assert auth_headers[0] != auth_headers[1]
    print("  OK  Different users → different Supabase clients with different JWTs")


# ══════════════════════════════════════════════════════════════
# SECTION 2: Two-user data isolation (simulated RLS)
# ══════════════════════════════════════════════════════════════


def _build_isolation_app():
    """Build a test app with user-scoped SELECT on users, records, baselines."""
    app = FastAPI()

    @app.get("/api/users/me")
    def get_me(user_id: str = Depends(get_current_user_id), db=Depends(get_user_db)):
        result = db.table("users").select("*").eq("id", user_id).execute()
        return {"data": result.data}

    @app.get("/api/attendance/records")
    def get_records(user_id: str = Depends(get_current_user_id), db=Depends(get_user_db)):
        result = db.table("attendance_records").select("*").eq("user_id", user_id).execute()
        return {"data": result.data}

    @app.get("/api/attendance/baselines")
    def get_baselines(user_id: str = Depends(get_current_user_id), db=Depends(get_user_db)):
        result = db.table("attendance_baselines").select("*").eq("user_id", user_id).execute()
        return {"data": result.data}

    return app


def _build_insert_app():
    """Build a test app that INSERTs into user-scoped tables."""
    app = FastAPI()

    @app.post("/api/attendance/record")
    def insert_record(user_id: str = Depends(get_current_user_id), db=Depends(get_user_db)):
        result = db.table("attendance_records").insert({
            "user_id": user_id,
            "subject_id": "subj-1",
            "date": "2026-09-20",
            "status": "present",
        }).execute()
        return {"data": result.data}

    @app.post("/api/attendance/baseline")
    def insert_baseline(user_id: str = Depends(get_current_user_id), db=Depends(get_user_db)):
        result = db.table("attendance_baselines").insert({
            "user_id": user_id,
            "subject_id": "subj-1",
            "conducted": 5,
            "present": 4,
        }).execute()
        return {"data": result.data}

    @app.post("/api/users")
    def insert_user(user_id: str = Depends(get_current_user_id), db=Depends(get_user_db)):
        result = db.table("users").insert({
            "id": user_id,
            "email": f"{user_id}@test.com",
            "name": "New User",
        }).execute()
        return {"data": result.data}

    return app


def _build_update_app():
    """Build a test app that UPDATEs user-scoped tables."""
    app = FastAPI()

    @app.patch("/api/users/me")
    def update_me(user_id: str = Depends(get_current_user_id), db=Depends(get_user_db)):
        result = db.table("users").update({"name": "Updated"}).eq("id", user_id).execute()
        return {"data": result.data}

    @app.patch("/api/attendance/baselines/{baseline_id}")
    def update_baseline(baseline_id: str, user_id: str = Depends(get_current_user_id), db=Depends(get_user_db)):
        result = db.table("attendance_baselines").update({"present": 99}).eq("user_id", user_id).eq("id", baseline_id).execute()
        return {"data": result.data}

    return app


def _build_delete_app():
    """Build a test app that DELETEs from user-scoped tables."""
    app = FastAPI()

    @app.delete("/api/attendance/records/{record_id}")
    def delete_record(record_id: str, user_id: str = Depends(get_current_user_id), db=Depends(get_user_db)):
        result = db.table("attendance_records").delete().eq("user_id", user_id).eq("id", record_id).execute()
        return {"data": result.data}

    return app


def _build_shared_app():
    """Build a test app for shared tables (subjects, events, etc.)."""
    app = FastAPI()

    @app.get("/api/subjects")
    def get_subjects(user_id: str = Depends(get_current_user_id), db=Depends(get_user_db)):
        result = db.table("subjects").select("*").eq("semester_id", "sem-1").execute()
        return {"data": result.data}

    @app.get("/api/events")
    def get_events(user_id: str = Depends(get_current_user_id), db=Depends(get_user_db)):
        result = db.table("events").select("*").eq("semester_id", "sem-1").execute()
        return {"data": result.data}

    @app.get("/api/holidays")
    def get_holidays(user_id: str = Depends(get_current_user_id), db=Depends(get_user_db)):
        result = db.table("holidays").select("*").eq("semester_id", "sem-1").execute()
        return {"data": result.data}

    return app


def _make_rls_client_factory(token_a: str, token_b: str):
    """Return a create_client mock that creates RLSMockClient per user."""
    def fake_create_client(url, key, options=None):
        auth_header = options.headers.get("Authorization", "") if options else ""
        token = auth_header.replace("Bearer ", "") if auth_header.startswith("Bearer ") else None
        return RLSMockClient(token)
    return fake_create_client


# ── 2a. User A can read their own data ───────────────────────


def test_user_a_reads_own_users(monkeypatch):
    """User A can SELECT their own row from users."""
    _setup_settings(monkeypatch)
    token_a = _make_token(sub=USER_A)

    with patch("app.core.database.create_client", side_effect=_make_rls_client_factory(token_a, None)):
        client = TestClient(_build_isolation_app())
        resp = client.get("/api/users/me", headers={"Authorization": f"Bearer {token_a}"})

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert len(data) == 1
    assert data[0]["id"] == USER_A
    assert data[0]["name"] == "User A"
    print("  OK  User A can SELECT own row from users")


def test_user_a_reads_own_records(monkeypatch):
    """User A can SELECT their own attendance_records."""
    _setup_settings(monkeypatch)
    token_a = _make_token(sub=USER_A)

    with patch("app.core.database.create_client", side_effect=_make_rls_client_factory(token_a, None)):
        client = TestClient(_build_isolation_app())
        resp = client.get("/api/attendance/records", headers={"Authorization": f"Bearer {token_a}"})

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert len(data) == 1
    assert data[0]["user_id"] == USER_A
    print("  OK  User A can SELECT own attendance_records")


def test_user_a_reads_own_baselines(monkeypatch):
    """User A can SELECT their own attendance_baselines."""
    _setup_settings(monkeypatch)
    token_a = _make_token(sub=USER_A)

    with patch("app.core.database.create_client", side_effect=_make_rls_client_factory(token_a, None)):
        client = TestClient(_build_isolation_app())
        resp = client.get("/api/attendance/baselines", headers={"Authorization": f"Bearer {token_a}"})

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert len(data) == 1
    assert data[0]["user_id"] == USER_A
    print("  OK  User A can SELECT own attendance_baselines")


# ── 2b. User A cannot read User B's data ─────────────────────


def test_user_a_cannot_read_user_b_users(monkeypatch):
    """User A SELECT on users returns only User A's row — User B's row is invisible."""
    _setup_settings(monkeypatch)
    token_a = _make_token(sub=USER_A)

    with patch("app.core.database.create_client", side_effect=_make_rls_client_factory(token_a, None)):
        client = TestClient(_build_isolation_app())
        resp = client.get("/api/users/me", headers={"Authorization": f"Bearer {token_a}"})

    assert resp.status_code == 200
    data = resp.json()["data"]
    # RLS: User A only sees their own row
    user_ids = [r["id"] for r in data]
    assert USER_B not in user_ids
    assert USER_A in user_ids
    print("  OK  User A cannot see User B's row in users")


def test_user_a_cannot_read_user_b_records(monkeypatch):
    """User A SELECT on attendance_records returns only User A's records."""
    _setup_settings(monkeypatch)
    token_a = _make_token(sub=USER_A)

    with patch("app.core.database.create_client", side_effect=_make_rls_client_factory(token_a, None)):
        client = TestClient(_build_isolation_app())
        resp = client.get("/api/attendance/records", headers={"Authorization": f"Bearer {token_a}"})

    assert resp.status_code == 200
    data = resp.json()["data"]
    user_ids = [r["user_id"] for r in data]
    assert USER_B not in user_ids
    assert all(uid == USER_A for uid in user_ids)
    print("  OK  User A cannot see User B's attendance_records")


def test_user_a_cannot_read_user_b_baselines(monkeypatch):
    """User A SELECT on attendance_baselines returns only User A's baselines."""
    _setup_settings(monkeypatch)
    token_a = _make_token(sub=USER_A)

    with patch("app.core.database.create_client", side_effect=_make_rls_client_factory(token_a, None)):
        client = TestClient(_build_isolation_app())
        resp = client.get("/api/attendance/baselines", headers={"Authorization": f"Bearer {token_a}"})

    assert resp.status_code == 200
    data = resp.json()["data"]
    user_ids = [r["user_id"] for r in data]
    assert USER_B not in user_ids
    assert all(uid == USER_A for uid in user_ids)
    print("  OK  User A cannot see User B's attendance_baselines")


# ── 2c. User A cannot INSERT/UPDATE data belonging to User B ─


def test_user_a_cannot_insert_record_as_user_b(monkeypatch):
    """INSERT with user_id = USER_B when authenticated as USER_A is rejected by RLS."""
    _setup_settings(monkeypatch)
    token_a = _make_token(sub=USER_A)

    def fake_create_client(url, key, options=None):
        auth_header = options.headers.get("Authorization", "") if options else ""
        token = auth_header.replace("Bearer ", "") if auth_header.startswith("Bearer ") else None
        mock = RLSMockClient(token)
        # Override the insert to try inserting as USER_B
        original_table = mock.table

        def intercepted_table(name):
            proxy = original_table(name)
            if name == "attendance_records":
                original_insert = proxy.insert

                def bad_insert(data):
                    # Force user_id to USER_B regardless of what the route sets
                    if isinstance(data, dict):
                        data["user_id"] = USER_B
                    return original_insert(data)

                proxy.insert = bad_insert
            return proxy

        mock.table = intercepted_table
        return mock

    app = FastAPI()

    @app.post("/api/attendance/record")
    def insert_record(user_id: str = Depends(get_current_user_id), db=Depends(get_user_db)):
        result = db.table("attendance_records").insert({
            "user_id": user_id,
            "subject_id": "subj-1",
            "date": "2026-09-20",
            "status": "present",
        }).execute()
        return {"data": result.data}

    with patch("app.core.database.create_client", side_effect=fake_create_client):
        client = TestClient(app)
        resp = client.post("/api/attendance/record", headers={"Authorization": f"Bearer {token_a}"})

    # The RLS mock should reject this (user_id mismatch)
    assert resp.status_code == 403  # RLS violation → 403 Forbidden
    print("  OK  User A cannot INSERT record with user_id = User B")


def test_user_a_cannot_insert_baseline_as_user_b(monkeypatch):
    """INSERT with user_id = USER_B when authenticated as USER_A is rejected by RLS."""
    _setup_settings(monkeypatch)
    token_a = _make_token(sub=USER_A)

    def fake_create_client(url, key, options=None):
        auth_header = options.headers.get("Authorization", "") if options else ""
        token = auth_header.replace("Bearer ", "") if auth_header.startswith("Bearer ") else None
        mock = RLSMockClient(token)
        original_table = mock.table

        def intercepted_table(name):
            proxy = original_table(name)
            if name == "attendance_baselines":
                original_insert = proxy.insert

                def bad_insert(data):
                    if isinstance(data, dict):
                        data["user_id"] = USER_B
                    return original_insert(data)

                proxy.insert = bad_insert
            return proxy

        mock.table = intercepted_table
        return mock

    app = FastAPI()

    @app.post("/api/attendance/baseline")
    def insert_baseline(user_id: str = Depends(get_current_user_id), db=Depends(get_user_db)):
        result = db.table("attendance_baselines").insert({
            "user_id": user_id,
            "subject_id": "subj-1",
            "conducted": 5,
            "present": 4,
        }).execute()
        return {"data": result.data}

    with patch("app.core.database.create_client", side_effect=fake_create_client):
        client = TestClient(app)
        resp = client.post("/api/attendance/baseline", headers={"Authorization": f"Bearer {token_a}"})

    assert resp.status_code == 403  # RLS violation → 403 Forbidden
    print("  OK  User A cannot INSERT baseline with user_id = User B")


# ── 2d. User B cannot access User A's data ───────────────────


def test_user_b_cannot_read_user_a_users(monkeypatch):
    """User B SELECT on users returns only User B's row — User A's row is invisible."""
    _setup_settings(monkeypatch)
    token_b = _make_token(sub=USER_B)

    with patch("app.core.database.create_client", side_effect=_make_rls_client_factory(None, token_b)):
        client = TestClient(_build_isolation_app())
        resp = client.get("/api/users/me", headers={"Authorization": f"Bearer {token_b}"})

    assert resp.status_code == 200
    data = resp.json()["data"]
    user_ids = [r["id"] for r in data]
    assert USER_A not in user_ids
    assert USER_B in user_ids
    print("  OK  User B cannot see User A's row in users")


def test_user_b_cannot_read_user_a_records(monkeypatch):
    """User B SELECT on attendance_records returns only User B's records."""
    _setup_settings(monkeypatch)
    token_b = _make_token(sub=USER_B)

    with patch("app.core.database.create_client", side_effect=_make_rls_client_factory(None, token_b)):
        client = TestClient(_build_isolation_app())
        resp = client.get("/api/attendance/records", headers={"Authorization": f"Bearer {token_b}"})

    assert resp.status_code == 200
    data = resp.json()["data"]
    user_ids = [r["user_id"] for r in data]
    assert USER_A not in user_ids
    assert all(uid == USER_B for uid in user_ids)
    print("  OK  User B cannot see User A's attendance_records")


def test_user_b_cannot_read_user_a_baselines(monkeypatch):
    """User B SELECT on attendance_baselines returns only User B's baselines."""
    _setup_settings(monkeypatch)
    token_b = _make_token(sub=USER_B)

    with patch("app.core.database.create_client", side_effect=_make_rls_client_factory(None, token_b)):
        client = TestClient(_build_isolation_app())
        resp = client.get("/api/attendance/baselines", headers={"Authorization": f"Bearer {token_b}"})

    assert resp.status_code == 200
    data = resp.json()["data"]
    user_ids = [r["user_id"] for r in data]
    assert USER_A not in user_ids
    assert all(uid == USER_B for uid in user_ids)
    print("  OK  User B cannot see User A's attendance_baselines")


# ── 2e. Unauthenticated requests remain rejected ────────────


def test_unauthenticated_rejected_on_all_scoped_routes(monkeypatch):
    """All user-scoped routes return 401 without Authorization header."""
    _setup_settings(monkeypatch)

    from app.main import app
    client = TestClient(app)

    endpoints = [
        ("GET", "/api/dashboard"),
        ("GET", "/api/users/me"),
        ("PATCH", "/api/users/me"),
        ("GET", "/api/attendance/baseline"),
        ("POST", "/api/attendance/baseline"),
        ("GET", "/api/attendance/records"),
        ("GET", "/api/attendance/records/today"),
        ("POST", "/api/attendance/record"),
        ("GET", "/api/onboarding/scheduled-counts"),
        ("GET", "/api/timetable/today"),
    ]

    for method, path in endpoints:
        if method == "GET":
            resp = client.get(path)
        elif method == "POST":
            resp = client.post(path, json={})
        elif method == "PATCH":
            resp = client.patch(path, json={})
        else:
            continue
        assert resp.status_code == 401, f"{method} {path} returned {resp.status_code}, expected 401"

    print(f"  OK  All {len(endpoints)} user-scoped endpoints reject unauthenticated requests (401)")


def test_expired_token_rejected(monkeypatch):
    """Expired JWT is rejected on all user-scoped routes."""
    _setup_settings(monkeypatch)

    from app.main import app
    client = TestClient(app)
    expired_token = _make_token(sub=USER_A, exp=int(time.time()) - 3600)

    endpoints = [
        ("GET", "/api/dashboard"),
        ("GET", "/api/users/me"),
        ("GET", "/api/attendance/baseline"),
    ]

    for method, path in endpoints:
        resp = client.get(path, headers={"Authorization": f"Bearer {expired_token}"})
        assert resp.status_code == 401, f"{method} {path} returned {resp.status_code}, expected 401"

    print(f"  OK  Expired JWT rejected on user-scoped endpoints")


def test_wrong_signing_key_rejected(monkeypatch):
    """Token signed by a rogue key (not in JWKS) is rejected everywhere."""
    _setup_settings(monkeypatch)

    from cryptography.hazmat.primitives.asymmetric import ec

    from app.main import app
    client = TestClient(app)
    rogue_key = ec.generate_private_key(ec.SECP256R1())
    bad_token = jwt.encode(
        {
            "sub": USER_A,
            "iss": TEST_ISSUER,
            "aud": TEST_AUDIENCE,
            "exp": int(time.time()) + 3600,
        },
        rogue_key,
        algorithm="ES256",
        headers={"kid": "test-es256-kid"},
    )

    resp = client.get("/api/dashboard", headers={"Authorization": f"Bearer {bad_token}"})
    assert resp.status_code == 401
    print("  OK  JWT signed by rogue key rejected (401)")


# ── 2f. Shared tables work for all users ─────────────────────


def test_shared_subjects_visible_to_user_a(monkeypatch):
    """subjects table is visible to User A (shared table, no RLS restriction)."""
    _setup_settings(monkeypatch)
    token_a = _make_token(sub=USER_A)

    with patch("app.core.database.create_client", side_effect=_make_rls_client_factory(token_a, None)):
        client = TestClient(_build_shared_app())
        resp = client.get("/api/subjects", headers={"Authorization": f"Bearer {token_a}"})

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert len(data) >= 1
    assert data[0]["name"] == "DSA"
    print("  OK  Shared subjects visible to User A")


def test_shared_subjects_visible_to_user_b(monkeypatch):
    """subjects table is visible to User B (shared table, no RLS restriction)."""
    _setup_settings(monkeypatch)
    token_b = _make_token(sub=USER_B)

    with patch("app.core.database.create_client", side_effect=_make_rls_client_factory(None, token_b)):
        client = TestClient(_build_shared_app())
        resp = client.get("/api/subjects", headers={"Authorization": f"Bearer {token_b}"})

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert len(data) >= 1
    assert data[0]["name"] == "DSA"
    print("  OK  Shared subjects visible to User B")


def test_shared_events_visible_to_both_users(monkeypatch):
    """events table is visible to both User A and User B."""
    _setup_settings(monkeypatch)
    token_a = _make_token(sub=USER_A)
    token_b = _make_token(sub=USER_B)

    with patch("app.core.database.create_client", side_effect=_make_rls_client_factory(token_a, token_b)):
        client = TestClient(_build_shared_app())
        resp_a = client.get("/api/events", headers={"Authorization": f"Bearer {token_a}"})
        resp_b = client.get("/api/events", headers={"Authorization": f"Bearer {token_b}"})

    assert resp_a.status_code == 200
    assert resp_b.status_code == 200
    assert resp_a.json()["data"] == resp_b.json()["data"]  # same shared data
    print("  OK  Shared events visible to both User A and User B")


def test_shared_holidays_visible_to_both_users(monkeypatch):
    """holidays table is visible to both User A and User B."""
    _setup_settings(monkeypatch)
    token_a = _make_token(sub=USER_A)
    token_b = _make_token(sub=USER_B)

    with patch("app.core.database.create_client", side_effect=_make_rls_client_factory(token_a, token_b)):
        client = TestClient(_build_shared_app())
        resp_a = client.get("/api/holidays", headers={"Authorization": f"Bearer {token_a}"})
        resp_b = client.get("/api/holidays", headers={"Authorization": f"Bearer {token_b}"})

    assert resp_a.status_code == 200
    assert resp_b.status_code == 200
    assert resp_a.json()["data"] == resp_b.json()["data"]
    print("  OK  Shared holidays visible to both User A and User B")


# ── 2g. Client-supplied user_id is ignored ───────────────────


def test_jwt_sub_wins_over_query_param(monkeypatch):
    """Even if client passes user_id=B in query params, JWT sub (A) is used."""
    _setup_settings(monkeypatch)
    token_a = _make_token(sub=USER_A)

    app = FastAPI()

    @app.get("/api/dashboard")
    def dashboard(user_id: str = Depends(get_current_user_id), db=Depends(get_user_db)):
        return {"user_id": user_id}

    with patch("app.core.database.create_client", side_effect=_make_rls_client_factory(token_a, None)):
        client = TestClient(app)
        resp = client.get(
            "/api/dashboard",
            headers={"Authorization": f"Bearer {token_a}"},
            params={"user_id": USER_B},  # try to impersonate
        )

    assert resp.status_code == 200
    assert resp.json()["user_id"] == USER_A  # JWT sub wins
    print("  OK  JWT sub wins over client-supplied user_id query param")


def test_jwt_sub_wins_over_body_param(monkeypatch):
    """Even if client passes user_id=B in request body, JWT sub (A) is used."""
    _setup_settings(monkeypatch)
    token_a = _make_token(sub=USER_A)

    app = FastAPI()

    @app.post("/api/attendance/record")
    def insert_record(
        user_id: str = Depends(get_current_user_id),
        db=Depends(get_user_db),
    ):
        # The route uses user_id from JWT, not from body
        return {"user_id": user_id}

    with patch("app.core.database.create_client", side_effect=_make_rls_client_factory(token_a, None)):
        client = TestClient(app)
        resp = client.post(
            "/api/attendance/record",
            headers={"Authorization": f"Bearer {token_a}"},
            json={"user_id": USER_B},  # try to impersonate via body
        )

    assert resp.status_code == 200
    assert resp.json()["user_id"] == USER_A  # JWT sub wins
    print("  OK  JWT sub wins over client-supplied user_id in request body")


# ══════════════════════════════════════════════════════════════
# MAIN
# ══════════════════════════════════════════════════════════════


def main():
    print("=" * 60)
    print("NoBunk V2 — RLS Two-User Isolation Tests")
    print("=" * 60)

    import pytest
    exit_code = pytest.main([__file__, "-v"])
    return exit_code


if __name__ == "__main__":
    main()
