"""P1 backend batch: no behavior changes, fewer queries.

1. Dashboard reuses resolve_targets (no _fetch_phase duplicate).
2. Baseline save + baseline-overlap checks are batched via in_().
3. expand_event_blackouts runs once per context load, not per day.
4. GET /api/home collapses dashboard/today/semester/upcoming + yesterday nudge.
"""

from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.core.auth import get_current_user_id
from app.core.database import get_user_db
from app.main import app
from app.services.semester import invalidate_semester_cache


SEM = "sem-1"
USER = "user-1"
TODAY = date(2026, 9, 23)  # Wednesday (dow=2, matches fixture entries)


class _CountingTable:
    def __init__(self, db, name):
        self._db = db
        self._table = name
        self._filters: dict = {}
        self._in_filters: dict = {}
        self._ranges: list = []
        self._insert_rows = None
        self._updates = None

    def select(self, *a, **kw):
        self._db.seen.append(("select", self._table))
        return self

    def eq(self, k, v):
        self._filters[k] = v
        return self

    def in_(self, k, vals):
        self._in_filters[k] = set(vals)
        self._db.seen.append(("in_", self._table, k, tuple(sorted(vals))))
        return self

    def lte(self, k, v):
        self._ranges.append((k, "lte", v))
        return self

    def gte(self, k, v):
        self._ranges.append((k, "gte", v))
        return self

    def order(self, *a, **kw):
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

    def _matched(self, rows):
        out = []
        for r in rows:
            if not all(r.get(k) == v for k, v in self._filters.items()):
                continue
            if not all(r.get(k) in vals for k, vals in self._in_filters.items()):
                continue
            ok = True
            for k, op, v in self._ranges:
                actual = r.get(k, "")
                if op == "lte" and actual > v:
                    ok = False
                if op == "gte" and actual < v:
                    ok = False
            if ok:
                out.append(r)
        return out

    def execute(self):
        self._db.calls.append(self._table)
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
                    new_row.setdefault("id", f"fake-{len(rows)}")
                    rows.append(new_row)
            return SimpleNamespace(data=[dict(r) for r in upsert_rows])
        if self._insert_rows is not None:
            for r in self._insert_rows:
                r.setdefault("id", f"fake-{len(rows)}")
                rows.append(dict(r))
            return SimpleNamespace(data=[dict(r) for r in self._insert_rows])
        matched = self._matched(rows)
        if self._updates is not None:
            for r in matched:
                r.update(self._updates)
            return SimpleNamespace(data=[dict(r) for r in matched])
        return SimpleNamespace(data=[dict(r) for r in matched])


class _CountingDB:
    def __init__(self, store):
        self.store = store
        self.calls: list = []
        self.seen: list = []

    def table(self, name):
        return _CountingTable(self, name)


def _store():
    return {
        "semester_config": [{
            "id": SEM, "start_date": "2026-09-08", "end_date": "2026-12-31",
        }],
        "users": [{
            "id": USER, "email": "u@example.com", "name": "U",
            "section": "A", "batch": "A2", "attendance_target": 85,
            "onboarded": True, "semester_id": SEM,
        }],
        "subjects": [
            {"id": "math", "semester_id": SEM, "name": "Math", "is_lab": False},
            {"id": "java", "semester_id": SEM, "name": "Java", "is_lab": False},
        ],
        "timetable_entries": [
            {"semester_id": SEM, "section": "A", "batch": None, "day_of_week": 2,
             "subject_id": "math", "subject_name": "Math",
             "start_time": "09:00", "end_time": "10:00",
             "room": "R1", "is_lab": False},
            {"semester_id": SEM, "section": "A", "batch": None, "day_of_week": 2,
             "subject_id": "java", "subject_name": "Java",
             "start_time": "10:00", "end_time": "11:00",
             "room": "R1", "is_lab": False},
        ],
        "holidays": [],
        "timetable_overrides": [],
        "events": [],
        "phases": [{
            "name": "IAT 1", "start_date": "2026-09-08",
            "end_date": "2026-09-30", "target_pct": 75,
        }],
        "attendance_baselines": [],
        "attendance_records": [],
    }


def _client(db):
    invalidate_semester_cache()
    app.dependency_overrides[get_current_user_id] = lambda: USER
    app.dependency_overrides[get_user_db] = lambda: db
    return TestClient(app)


def _release():
    app.dependency_overrides.clear()
    invalidate_semester_cache()


def test_dashboard_issues_single_phase_query():
    """Dashboard must not duplicate the phases query (duplicate fetch removed)."""
    import inspect
    from app.routes import dashboard as dash_mod
    src = inspect.getsource(dash_mod)
    assert "def _fetch_phase" not in src, "dashboard duplicate phase fetch must be deleted"
    assert "resolve_targets" in src

    db = _CountingDB(_store())
    client = _client(db)
    try:
        with patch("app.routes.dashboard.today_local", return_value=TODAY):
            resp = client.get("/api/dashboard", headers={"Authorization": "Bearer x"})
        assert resp.status_code == 200, resp.text
        phase_reads = [c for c in db.calls if c == "phases"]
        # One phases read via resolve_targets; previously 2 (phase + resolve).
        assert len(phase_reads) == 1, f"expected 1 phases query, got {len(phase_reads)}"
        print(f"  OK  dashboard phases queries: {len(phase_reads)} (was 2)")
    finally:
        _release()


def test_baseline_save_is_one_upsert():
    """N baselines → 1 upsert (was 1 existence SELECT + N updates)."""
    db = _CountingDB(_store())
    client = _client(db)
    try:
        with patch("app.routes.attendance.today_local", return_value=TODAY):
            resp = client.post("/api/attendance/baseline", json={"baselines": [
                {"subject_id": "math", "conducted": 1, "present": 1},
                {"subject_id": "java", "conducted": 2, "present": 2},
            ]}, headers={"Authorization": "Bearer x"})
        assert resp.status_code == 200, resp.text
        baseline_calls = [c for c in db.calls if c == "attendance_baselines"]
        assert len(baseline_calls) == 1, f"expected 1 upsert, got {baseline_calls}"
        assert {r["subject_id"] for r in db.store["attendance_baselines"]} == {"math", "java"}
        print("  OK  baseline save: 1 upsert (was 1 SELECT + N updates)")
    finally:
        _release()


def test_bulk_overlap_check_is_single_query():
    """Bulk record with 2 new subjects → 1 baselines query (was 2)."""
    store = _store()
    db = _CountingDB(store)
    client = _client(db)
    try:
        with patch("app.routes.attendance.today_local", return_value=TODAY):
            resp = client.post("/api/attendance/record/bulk", json={"records": [
                {"subject_id": "math", "date": TODAY.isoformat(), "status": "present"},
                {"subject_id": "java", "date": TODAY.isoformat(), "status": "absent"},
            ]}, headers={"Authorization": "Bearer x"})
        assert resp.status_code == 200, resp.text
        baseline_selects = [c for c in db.calls if c == "attendance_baselines"]
        assert len(baseline_selects) == 1, f"expected 1 overlap query, got {len(baseline_selects)}"
        print("  OK  bulk overlap check: 1 query (was N)")
    finally:
        _release()


def test_bulk_overlap_still_rejects_covered_date():
    """Batched overlap check preserves the exact 400 semantics."""
    store = _store()
    store["attendance_baselines"] = [{
        "id": "bl-1", "user_id": USER, "subject_id": "math",
        "conducted": 5, "present": 5, "as_of_date": TODAY.isoformat(),
    }]
    db = _CountingDB(store)
    client = _client(db)
    try:
        with patch("app.routes.attendance.today_local", return_value=TODAY):
            resp = client.post("/api/attendance/record/bulk", json={"records": [
                {"subject_id": "math", "date": TODAY.isoformat(), "status": "present"},
            ]}, headers={"Authorization": "Bearer x"})
        assert resp.status_code == 400, resp.text
        assert "already covered by your onboarding baseline" in resp.text
        print("  OK  batched overlap still 400s on covered dates")
    finally:
        _release()


def test_expand_blackouts_called_once_per_context():
    """SemesterContext build calls expand_event_blackouts exactly once."""
    from app.services import semester as sem_mod
    calls = []
    real = sem_mod.engine.expand_event_blackouts

    def _spy(events):
        calls.append(1)
        return real(events)

    store = _store()
    store["events"] = [
        {"title": "IAT", "date": "2026-10-01", "category": "iat", "notes": "End date: 2026-10-03"},
    ]
    db = _CountingDB(store)
    with patch.object(sem_mod.engine, "expand_event_blackouts", side_effect=_spy):
        invalidate_semester_cache()
        try:
            sem_mod.load_semester_context(db, SEM)
        finally:
            invalidate_semester_cache()
    assert len(calls) == 1, f"expected 1 expand call, got {len(calls)}"
    # Per-day loops reuse ctx.blackout_dates — no recompute.
    import inspect
    from app.routes import timetable as tt_mod, forecast as fc_mod
    for mod in (tt_mod, fc_mod):
        assert "expand_event_blackouts" not in inspect.getsource(mod)
    print("  OK  expand_event_blackouts: 1 per context load, 0 in day loops")


def test_home_collapses_fanout_and_folds_yesterday():
    """GET /api/home returns dashboard+today+semester+upcoming+pending flag."""
    store = _store()
    # Yesterday (Tue 2026-09-23) has no entry in this fixture → pending False.
    # Add a Tue entry + no record to flip pending True in the second half.
    db = _CountingDB(store)
    client = _client(db)
    try:
        with patch("app.routes.home.today_local", return_value=TODAY):
            resp = client.get("/api/home", headers={"Authorization": "Bearer x"})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        for key in ("dashboard", "today", "semester", "upcoming", "pending_yesterday"):
            assert key in body, f"missing {key}"
        assert body["today"]["date"] == TODAY.isoformat()
        assert len(body["upcoming"]["days"]) == 7
        assert body["pending_yesterday"] is False
        # The exact recovery flag must be present on every subject/class
        # shape the UI consumes, not just on can_bunk_next.
        for subject in body["dashboard"]["subjects"]:
            assert isinstance(subject["below_target"], bool), subject
        for cls in body["today"]["classes"]:
            assert isinstance(cls["below_target"], bool), cls
        for subject in body["semester"]["subjects"]:
            assert isinstance(subject["below_target"], bool), subject
        # One HTTP call replaces 5; DB budget is 3 (baselines+records+phases).
        assert db.calls.count("attendance_baselines") == 1
        assert db.calls.count("attendance_records") == 1
        assert db.calls.count("phases") == 1
        print("  OK  /api/home: 1 call, 3 DB queries, yesterday folded to bool")

        # Now give yesterday a scheduled class with no record → pending True.
        store2 = _store()
        tuesday = TODAY - timedelta(days=1)
        store2["timetable_entries"].append({
            "semester_id": SEM, "section": "A", "batch": None, "day_of_week": tuesday.weekday(),
            "subject_id": "math", "subject_name": "Math",
            "start_time": "09:00", "end_time": "10:00",
            "room": "R1", "is_lab": False,
        })
        db2 = _CountingDB(store2)
        client2 = _client(db2)
        with patch("app.routes.home.today_local", return_value=TODAY):
            resp2 = client2.get("/api/home", headers={"Authorization": "Bearer x"})
        assert resp2.status_code == 200, resp2.text
        assert resp2.json()["pending_yesterday"] is True
        print("  OK  /api/home pending_yesterday True when unmarked classes exist")

        # A baseline covering yesterday already counts that class. The nudge
        # must not send the user to a History row the write path rejects.
        store3 = _store()
        store3["timetable_entries"].append({
            "semester_id": SEM, "section": "A", "batch": None, "day_of_week": tuesday.weekday(),
            "subject_id": "math", "subject_name": "Math",
            "start_time": "09:00", "end_time": "10:00",
            "room": "R1", "is_lab": False,
        })
        store3["attendance_baselines"] = [{
            "user_id": USER, "subject_id": "math", "conducted": 4,
            "present": 3, "as_of_date": tuesday.isoformat(),
        }]
        db3 = _CountingDB(store3)
        client3 = _client(db3)
        with patch("app.routes.home.today_local", return_value=TODAY):
            resp3 = client3.get("/api/home", headers={"Authorization": "Bearer x"})
        assert resp3.status_code == 200, resp3.text
        assert resp3.json()["pending_yesterday"] is False
        print("  OK  /api/home nudge ignores baseline-covered yesterday")
    finally:
        _release()


def test_home_route_registered():
    client = TestClient(app)
    resp = client.get("/api/home")
    assert resp.status_code == 401, f"expected 401 (route match), got {resp.status_code}"
    print("  OK  /api/home registered")


def test_server_timing_header_present():
    client = TestClient(app)
    resp = client.get("/api/health")
    assert resp.status_code == 200
    timing = resp.headers.get("server-timing", "")
    assert "total;dur=" in timing, f"missing Server-Timing, got {timing!r}"
    print(f"  OK  Server-Timing present: {timing}")


def test_baseline_endpoint_exposes_coverage_cutoff():
    """History reads this existing endpoint to know which days are editable."""
    store = _store()
    store["attendance_baselines"] = [{
        "user_id": USER, "subject_id": "math", "conducted": 4,
        "present": 3, "as_of_date": "2026-09-22",
    }]
    db = _CountingDB(store)
    client = _client(db)
    try:
        resp = client.get(
            "/api/attendance/baseline",
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 200, resp.text
        baselines = resp.json()["baselines"]
        math = next(b for b in baselines if b["subject_id"] == "math")
        assert math["as_of_date"] == "2026-09-22"
        print("  OK  /api/attendance/baseline exposes as_of_date")
    finally:
        _release()


def test_record_rejects_baseline_covered_date_and_accepts_after_cutoff():
    """The write path's baseline rule is the root cause History must respect."""
    store = _store()
    store["attendance_baselines"] = [{
        "user_id": USER, "subject_id": "math", "conducted": 4,
        "present": 3, "as_of_date": "2026-09-22",
    }]
    db = _CountingDB(store)
    client = _client(db)
    try:
        with patch("app.routes.attendance.today_local", return_value=TODAY):
            covered = client.post(
                "/api/attendance/record",
                json={"subject_id": "math", "date": "2026-09-16", "status": "present"},
                headers={"Authorization": "Bearer x"},
            )
            assert covered.status_code == 400, covered.text
            assert "covered by your onboarding baseline" in covered.json()["detail"]

            after = client.post(
                "/api/attendance/record",
                json={"subject_id": "math", "date": "2026-09-23", "status": "present"},
                headers={"Authorization": "Bearer x"},
            )
            assert after.status_code == 200, after.text
            assert any(
                r.get("subject_id") == "math" and r.get("date") == "2026-09-23"
                for r in store["attendance_records"]
            )
        print("  OK  covered date rejected; post-cutoff date accepted")
    finally:
        _release()


def test_home_nudge_uses_legacy_created_cutoff():
    """Legacy NULL baselines use the same Asia/Kolkata creation-day rule."""
    tuesday = TODAY - timedelta(days=1)

    def home_with(created_at: str):
        store = _store()
        store["timetable_entries"].append({
            "semester_id": SEM, "section": "A", "batch": None,
            "day_of_week": tuesday.weekday(), "subject_id": "math",
            "subject_name": "Math", "start_time": "09:00",
            "end_time": "10:00", "room": "R1", "is_lab": False,
        })
        store["attendance_baselines"] = [{
            "user_id": USER, "subject_id": "math", "conducted": 4,
            "present": 3, "as_of_date": None, "created_at": created_at,
        }]
        client = _client(_CountingDB(store))
        with patch("app.routes.home.today_local", return_value=TODAY):
            return client.get("/api/home", headers={"Authorization": "Bearer x"})

    try:
        # 2026-09-23 00:00 UTC = 05:30 IST on the 23rd. Yesterday (22nd)
        # predates creation → covered → no nudge.
        covered = home_with("2026-09-23T00:00:00+00:00")
        assert covered.status_code == 200, covered.text
        assert covered.json()["pending_yesterday"] is False

        # 2026-09-21 00:00 UTC = 05:30 IST on the 21st. Yesterday (22nd)
        # is on/after creation → editable → nudge stays.
        editable = home_with("2026-09-21T00:00:00+00:00")
        assert editable.status_code == 200, editable.text
        assert editable.json()["pending_yesterday"] is True
        print("  OK  Home nudge uses legacy created_at cutoff")
    finally:
        _release()
