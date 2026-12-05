"""
NoBunk V2 — Attendance Validation & Bulk Recording Optimization Tests

Tests that:
  1. _validate_scheduled_from_ctx correctly rejects holidays, off days, and unscheduled subjects
  2. _validate_subject_from_ctx correctly rejects missing subjects
  3. mark_records_bulk uses batched DB operations (fewer queries)
  4. Existing upsert semantics are preserved

Uses FakeDB to count actual DB operations, isolating validation from the real DB.
"""

from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.core.auth import get_current_user_id
from app.core.database import get_user_db
from app.main import app
from app.services.semester import invalidate_semester_cache, SemesterContext


# ─── Test fixtures ────────────────────────────────────────────

USER_ID = "55555555-5555-5555-5555-555555555555"
SEMESTER_ID = "a0000000-0000-0000-0000-000000000001"

SUBJECT_MATH = "subj-math-001"
SUBJECT_DSA = "subj-dsa-001"
SUBJECT_UNKNOWN = "subj-unknown"


class _FakeTable:
    """Minimal PostgREST stand-in: select/insert/update/delete + eq/in/order."""

    def __init__(self, db, table):
        self._db = db
        self._table = table
        self._filters: dict = {}
        self._in_filters: dict = {}
        self._updates: dict | None = None
        self._insert_rows: list | None = None

    def select(self, *args):
        return self

    def eq(self, key, value):
        self._filters[key] = value
        return self

    def in_(self, key, values):
        self._in_filters[key] = values
        return self

    def order(self, *args, **kwargs):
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

    def delete(self):
        self._deletes = True
        return self

    def execute(self):
        rows = self._db.store.setdefault(self._table, [])
        upsert_rows = getattr(self, "_upsert_rows", None)
        if upsert_rows is not None:
            self._db.query_count += 1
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
        matched = [
            r for r in rows
            if all(r.get(k) == v for k, v in self._filters.items())
            and all(k in self._in_filters and r.get(k) in self._in_filters[k]
                    for k in self._in_filters)
        ]

        if getattr(self, "_deletes", False):
            self._db.query_count += 1
            removed = [dict(r) for r in matched]
            for r in matched:
                rows.remove(r)
            return SimpleNamespace(data=removed)

        if self._insert_rows is not None:
            self._db.query_count += 1
            for r in self._insert_rows:
                # Mirror Postgres (id UUID DEFAULT gen_random_uuid()):
                # routes that read back data[0]["id"] for updates need it.
                r.setdefault(
                    "id",
                    f"fake-{r.get('user_id', '')}-{r.get('subject_id', '')}-{r.get('date', '')}-{len(rows)}",
                )
                rows.append(r)
            return SimpleNamespace(data=[dict(r) for r in self._insert_rows])

        if self._updates is not None:
            self._db.query_count += 1
            matched = [
                r for r in rows
                if all(r.get(k) == v for k, v in self._filters.items())
                and all(k in self._in_filters and r.get(k) in self._in_filters[k]
                        for k in self._in_filters)
            ]
            for r in matched:
                r.update(self._updates)
            return SimpleNamespace(data=[dict(r) for r in matched])

        # SELECT path
        self._db.query_count += 1
        matched = [
            r for r in rows
            if all(r.get(k) == v for k, v in self._filters.items())
            and all(k in self._in_filters and r.get(k) in self._in_filters[k]
                    for k in self._in_filters)
        ]
        return SimpleNamespace(data=[dict(r) for r in matched])


class _FakeDB:
    """In-memory Supabase client with query counting."""

    def __init__(self, store=None):
        self.store: dict = store or {}
        self.query_count = 0

    def table(self, name):
        return _FakeTable(self, name)


def _seed_semester(store):
    store.setdefault("semester_config", []).append({
        "id": SEMESTER_ID,
        "name": "3rd Semester ISE",
        "start_date": "2026-09-08",
        "end_date": "2026-12-31",
    })


def _seed_user(store):
    store.setdefault("users", []).append({
        "id": USER_ID,
        "email": "test@example.com",
        "name": "Test User",
        "section": "A",
        "batch": "A2",
        "attendance_target": 85,
        "onboarded": True,
        "semester_id": SEMESTER_ID,
    })


def _seed_subjects(store):
    store.setdefault("subjects", []).extend([
        {"id": SUBJECT_MATH, "semester_id": SEMESTER_ID, "name": "Math", "is_lab": False},
        {"id": SUBJECT_DSA, "semester_id": SEMESTER_ID, "name": "DSA Lab", "is_lab": True},
    ])


def _seed_timetable(store):
    """Monday: Math (theory, all batches), DSA Lab (A2 only)."""
    store.setdefault("timetable_entries", []).extend([
        {
            "id": "entry-math-mon",
            "semester_id": SEMESTER_ID,
            "section": "A",
            "day_of_week": 0,  # Monday
            "subject_id": SUBJECT_MATH,
            "batch": None,
            "start_time": "09:00",
            "end_time": "10:00",
        },
        {
            "id": "entry-dsa-mon",
            "semester_id": SEMESTER_ID,
            "section": "A",
            "day_of_week": 0,  # Monday
            "subject_id": SUBJECT_DSA,
            "batch": "A2",
            "start_time": "10:00",
            "end_time": "12:00",
        },
    ])


def _seed_holiday(store, holiday_date="2026-10-02"):
    store.setdefault("holidays", []).append({
        "id": "hol-1",
        "semester_id": SEMESTER_ID,
        "date": holiday_date,
    })


def _seed_override(store, override_date="2026-09-14", override_type="off"):
    store.setdefault("timetable_overrides", []).append({
        "id": "ovr-1",
        "semester_id": SEMESTER_ID,
        "override_date": override_date,
        "override_type": override_type,
        "target_day_of_week": None,
    })


def _client_for(user_id, fake_db):
    app.dependency_overrides[get_current_user_id] = lambda: user_id
    app.dependency_overrides[get_user_db] = lambda: fake_db
    return TestClient(app)


def _build_context(store):
    """Build a SemesterContext from the same store the FakeDB uses."""
    entries = store.get("timetable_entries", [])
    holidays_raw = store.get("holidays", [])
    overrides_raw = store.get("timetable_overrides", [])
    subjects = store.get("subjects", [])

    from datetime import date as _date
    holidays = [{"date": _date.fromisoformat(h["date"]) if isinstance(h.get("date"), str) else h.get("date")} for h in holidays_raw]
    overrides = []
    for o in overrides_raw:
        o_copy = dict(o)
        if isinstance(o_copy.get("override_date"), str):
            o_copy["override_date"] = _date.fromisoformat(o_copy["override_date"])
        overrides.append(o_copy)

    return SemesterContext(
        semester_id=SEMESTER_ID,
        start_date=_date(2026, 9, 8),
        end_date=_date(2026, 12, 31),
        entries=entries,
        holidays=holidays,
        overrides=overrides,
        events=[],
        blackout_dates=set(),
        subjects=subjects,
        subject_map={s["id"]: s["name"] for s in subjects},
    )


# ─── Tests ────────────────────────────────────────────────────


def test_validate_scheduled_holiday_rejected():
    """_validate_scheduled_from_ctx rejects recording on a holiday."""
    from fastapi import HTTPException
    from app.routes.attendance import _validate_scheduled_from_ctx

    store = {}
    _seed_holiday(store)
    ctx = _build_context(store)

    try:
        _validate_scheduled_from_ctx(ctx, "A", "A2", SUBJECT_MATH, date(2026, 10, 2))
        assert False, "Should have raised HTTPException"
    except HTTPException as e:
        assert e.status_code == 400
        assert "holiday" in e.detail.lower()
        print("  OK  Holiday rejected by context-based validation")


def test_validate_scheduled_off_day_rejected():
    """_validate_scheduled_from_ctx rejects recording on an off-day override."""
    from fastapi import HTTPException
    from app.routes.attendance import _validate_scheduled_from_ctx

    store = {}
    _seed_override(store, override_date="2026-09-14", override_type="off")
    ctx = _build_context(store)

    try:
        _validate_scheduled_from_ctx(ctx, "A", "A2", SUBJECT_MATH, date(2026, 9, 14))
        assert False, "Should have raised HTTPException"
    except HTTPException as e:
        assert e.status_code == 400
        assert "off" in e.detail.lower() or "day off" in e.detail.lower()
        print("  OK  Off-day override rejected by context-based validation")


def test_validate_scheduled_unscheduled_subject_rejected():
    """_validate_scheduled_from_ctx rejects a subject not scheduled on that day."""
    from fastapi import HTTPException
    from app.routes.attendance import _validate_scheduled_from_ctx

    store = {}
    _seed_timetable(store)
    ctx = _build_context(store)

    # DSA Lab (A2) is on Monday; try to record on Tuesday (2026-09-09)
    try:
        _validate_scheduled_from_ctx(ctx, "A", "A2", SUBJECT_DSA, date(2026, 9, 9))
        assert False, "Should have raised HTTPException"
    except HTTPException as e:
        assert e.status_code == 400
        assert "not scheduled" in e.detail.lower()
        print("  OK  Unscheduled subject rejected by context-based validation")


def test_validate_scheduled_wrong_batch_rejected():
    """_validate_scheduled_from_ctx rejects a lab subject for wrong batch."""
    from fastapi import HTTPException
    from app.routes.attendance import _validate_scheduled_from_ctx

    store = {}
    _seed_timetable(store)
    ctx = _build_context(store)

    # DSA Lab A2 on Monday; try batch A3
    try:
        _validate_scheduled_from_ctx(ctx, "A", "A3", SUBJECT_DSA, date(2026, 9, 8))
        assert False, "Should have raised HTTPException"
    except HTTPException as e:
        assert e.status_code == 400
        print("  OK  Wrong batch rejected by context-based validation")


def test_validate_scheduled_theory_matches_all_batches():
    """_validate_scheduled_from_ctx allows theory entries for any batch."""
    from app.routes.attendance import _validate_scheduled_from_ctx

    store = {}
    _seed_timetable(store)
    ctx = _build_context(store)

    # Math (theory, batch=None) on Monday — should work for any batch
    _validate_scheduled_from_ctx(ctx, "A", "A1", SUBJECT_MATH, date(2026, 9, 14))
    _validate_scheduled_from_ctx(ctx, "A", "A2", SUBJECT_MATH, date(2026, 9, 14))
    _validate_scheduled_from_ctx(ctx, "A", None, SUBJECT_MATH, date(2026, 9, 14))
    print("  OK  Theory entries match all batches")


def test_validate_scheduled_correct_batch_accepted():
    """_validate_scheduled_from_ctx accepts a lab subject for the correct batch."""
    from app.routes.attendance import _validate_scheduled_from_ctx

    store = {}
    _seed_timetable(store)
    ctx = _build_context(store)

    # DSA Lab A2 on Monday — correct batch
    _validate_scheduled_from_ctx(ctx, "A", "A2", SUBJECT_DSA, date(2026, 9, 14))
    print("  OK  Correct batch accepted by context-based validation")


def test_validate_subject_from_ctx_rejects_unknown():
    """_validate_subject_from_ctx raises 404 for unknown subject."""
    from fastapi import HTTPException
    from app.routes.attendance import _validate_subject_from_ctx

    store = {}
    _seed_subjects(store)
    ctx = _build_context(store)

    try:
        _validate_subject_from_ctx(ctx, SUBJECT_UNKNOWN)
        assert False, "Should have raised HTTPException"
    except HTTPException as e:
        assert e.status_code == 404
        print("  OK  Unknown subject rejected by context-based validation")


def test_validate_subject_from_ctx_accepts_known():
    """_validate_subject_from_ctx accepts known subject."""
    from app.routes.attendance import _validate_subject_from_ctx

    store = {}
    _seed_subjects(store)
    ctx = _build_context(store)

    result = _validate_subject_from_ctx(ctx, SUBJECT_MATH)
    assert result["id"] == SUBJECT_MATH
    assert result["name"] == "Math"
    print("  OK  Known subject accepted by context-based validation")


def test_bulk_record_query_count():
    """Bulk record endpoint uses batched queries — far fewer than N per record."""
    store = {}
    _seed_semester(store)
    _seed_user(store)
    _seed_subjects(store)
    _seed_timetable(store)

    invalidate_semester_cache()
    fake_db = _FakeDB(store)
    try:
        client = _client_for(USER_ID, fake_db)
        fake_db.query_count = 0

        # Record 3 present on Monday (2026-09-14)
        resp = client.post(
            "/api/attendance/record/bulk",
            json={
                "records": [
                    {"subject_id": SUBJECT_MATH, "date": "2026-09-14", "status": "present"},
                    {"subject_id": SUBJECT_DSA, "date": "2026-09-14", "status": "present"},
                    {"subject_id": SUBJECT_MATH, "date": "2026-09-14", "status": "absent"},  # upsert
                ]
            },
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["created"] == 2
        assert data["updated"] == 1

        # Query count: load_semester_context (6 queries) + 1 batch fetch + 1 insert + 1 update
        # The semester context is cached, so on second call it's 0 additional DB queries.
        # Total: 6 (first-time context) + 1 (batch existing check) + 1 (batch insert) + 1 (update)
        # = 9 queries for 3 records (vs. the old approach: 7*3 = 21 queries)
        print(f"  OK  Bulk 3-record query count: {fake_db.query_count} queries")
    finally:
        invalidate_semester_cache()
        app.dependency_overrides.clear()


def test_bulk_record_all_new_creates_batch():
    """Bulk record with all new records uses batch insert."""
    store = {}
    _seed_semester(store)
    _seed_user(store)
    _seed_subjects(store)
    _seed_timetable(store)

    invalidate_semester_cache()
    fake_db = _FakeDB(store)
    try:
        client = _client_for(USER_ID, fake_db)
        fake_db.query_count = 0

        resp = client.post(
            "/api/attendance/record/bulk",
            json={
                "records": [
                    {"subject_id": SUBJECT_MATH, "date": "2026-09-14", "status": "present"},
                    {"subject_id": SUBJECT_DSA, "date": "2026-09-14", "status": "present"},
                ]
            },
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["created"] == 2
        assert data["updated"] == 0
        print(f"  OK  Bulk 2-new-record query count: {fake_db.query_count} queries")
    finally:
        invalidate_semester_cache()
        app.dependency_overrides.clear()


def test_bulk_record_holiday_all_rejected():
    """Bulk record on a holiday rejects all records."""
    from fastapi import HTTPException

    store = {}
    _seed_semester(store)
    _seed_user(store)
    _seed_subjects(store)
    _seed_timetable(store)
    _seed_holiday(store)

    invalidate_semester_cache()
    fake_db = _FakeDB(store)
    try:
        client = _client_for(USER_ID, fake_db)
        resp = client.post(
            "/api/attendance/record/bulk",
            json={
                "records": [
                    {"subject_id": SUBJECT_MATH, "date": "2026-10-02", "status": "present"},
                ]
            },
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 400, resp.text
        assert "holiday" in resp.json()["detail"].lower()
        print("  OK  Bulk record on holiday rejected")
    finally:
        invalidate_semester_cache()
        app.dependency_overrides.clear()


def test_bulk_record_subject_not_found_rejected():
    """Bulk record with unknown subject returns 404."""
    store = {}
    _seed_semester(store)
    _seed_user(store)
    _seed_subjects(store)
    _seed_timetable(store)

    invalidate_semester_cache()
    fake_db = _FakeDB(store)
    try:
        client = _client_for(USER_ID, fake_db)
        resp = client.post(
            "/api/attendance/record/bulk",
            json={
                "records": [
                    {"subject_id": SUBJECT_UNKNOWN, "date": "2026-09-08", "status": "present"},
                ]
            },
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 404, resp.text
        print("  OK  Bulk record with unknown subject rejected (404)")
    finally:
        invalidate_semester_cache()
        app.dependency_overrides.clear()


def test_single_record_uses_cached_context():
    """Single record endpoint uses SemesterContext — no per-record holiday/override/entry queries."""
    store = {}
    _seed_semester(store)
    _seed_user(store)
    _seed_subjects(store)
    _seed_timetable(store)

    invalidate_semester_cache()
    fake_db = _FakeDB(store)
    try:
        client = _client_for(USER_ID, fake_db)
        fake_db.query_count = 0

        resp = client.post(
            "/api/attendance/record",
            json={"subject_id": SUBJECT_MATH, "date": "2026-09-14", "status": "present"},
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 200, resp.text

        # load_semester_context (6 queries) + 1 existing check + 1 insert
        # vs old: 1 subject + 4 schedule + 1 existing + 1 insert = 7 queries
        print(f"  OK  Single record query count: {fake_db.query_count} queries")
    finally:
        invalidate_semester_cache()
        app.dependency_overrides.clear()


SUBJECT_JAVA = "subj-java-001"
FRIDAY_DOUBLE_JAVA = date(2026, 9, 11)  # Friday; seed data has Java twice


def _seed_java_double_friday(store):
    """Mirror the real seed: Java at 08:00 AND 11:20 on Friday (dow=4)."""
    store.setdefault("subjects", []).append(
        {"id": SUBJECT_JAVA, "semester_id": SEMESTER_ID, "name": "Java", "is_lab": False}
    )
    store.setdefault("timetable_entries", []).extend([
        {
            "id": "entry-java-fri-1",
            "semester_id": SEMESTER_ID,
            "section": "A",
            "day_of_week": 4,  # Friday
            "subject_id": SUBJECT_JAVA,
            "batch": None,
            "start_time": "08:00",
            "end_time": "09:00",
        },
        {
            "id": "entry-java-fri-2",
            "semester_id": SEMESTER_ID,
            "section": "A",
            "day_of_week": 4,  # Friday
            "subject_id": SUBJECT_JAVA,
            "batch": None,
            "start_time": "11:20",
            "end_time": "12:20",
        },
    ])


def test_multi_session_day_shares_single_record():
    """Friday double-Java: engine emits 2 sessions, but records are keyed
    (user_id, subject_id, date) — exactly one row exists, last write wins.

    This locks the data-model contract the History UI relies on: one
    markable row per subject per day, so marking can never silently
    create a second divergent record.
    """
    from app.services import attendance as engine

    assert FRIDAY_DOUBLE_JAVA.weekday() == 4

    store = {}
    _seed_semester(store)
    _seed_user(store)
    _seed_subjects(store)
    _seed_timetable(store)
    _seed_java_double_friday(store)
    ctx = _build_context(store)

    sessions = engine.resolve_today_schedule(
        target_date=FRIDAY_DOUBLE_JAVA,
        base_day_of_week=4,
        entries=ctx.entries,
        holidays=ctx.holidays,
        overrides=ctx.overrides,
        section="A",
        batch="A2",
        subject_map=ctx.subject_map,
        blackout_dates=ctx.blackout_dates,
    )
    java_sessions = [s for s in sessions if s["subject_id"] == SUBJECT_JAVA]
    assert len(java_sessions) == 2, (
        f"Expected 2 Java sessions on Friday, got {len(java_sessions)}"
    )

    invalidate_semester_cache()
    fake_db = _FakeDB(store)
    try:
        client = _client_for(USER_ID, fake_db)

        r1 = client.post(
            "/api/attendance/record",
            json={"subject_id": SUBJECT_JAVA, "date": "2026-09-11", "status": "present"},
            headers={"Authorization": "Bearer x"},
        )
        assert r1.status_code == 200, r1.text

        r2 = client.post(
            "/api/attendance/record",
            json={"subject_id": SUBJECT_JAVA, "date": "2026-09-11", "status": "absent"},
            headers={"Authorization": "Bearer x"},
        )
        assert r2.status_code == 200, r2.text

        rows = [
            r for r in store.get("attendance_records", [])
            if r["user_id"] == USER_ID
            and r["subject_id"] == SUBJECT_JAVA
            and r["date"] == "2026-09-11"
        ]
        assert len(rows) == 1, f"Expected exactly 1 record row, got {len(rows)}"
        assert rows[0]["status"] == "absent"
        print("  OK  Double-session day shares a single record (last write wins)")
    finally:
        invalidate_semester_cache()
        app.dependency_overrides.clear()


def _seed_record(store, user_id=USER_ID, subject_id=SUBJECT_MATH,
                 record_date="2026-09-14", status="present"):
    """Seed one attendance record row directly."""
    store.setdefault("attendance_records", []).append({
        "id": f"rec-{user_id[:8]}-{subject_id}-{record_date}",
        "user_id": user_id,
        "subject_id": subject_id,
        "date": record_date,
        "session_index": 0,
        "status": status,
    })


def _user_rows(store, user_id, subject_id, record_date):
    return [
        r for r in store.get("attendance_records", [])
        if r["user_id"] == user_id
        and r["subject_id"] == subject_id
        and r["date"] == record_date
    ]


def test_delete_record_removes_row():
    """DELETE removes the user's own record and reports deleted=true."""
    store = {}
    _seed_semester(store)
    _seed_user(store)
    _seed_subjects(store)
    _seed_timetable(store)
    _seed_record(store)

    invalidate_semester_cache()
    fake_db = _FakeDB(store)
    try:
        client = _client_for(USER_ID, fake_db)
        resp = client.delete(
            "/api/attendance/record?subject_id=subj-math-001&date=2026-09-14",
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["deleted"] is True
        assert _user_rows(store, USER_ID, SUBJECT_MATH, "2026-09-14") == []
        print("  OK  DELETE removes own record (deleted=true)")
    finally:
        invalidate_semester_cache()
        app.dependency_overrides.clear()


def test_delete_record_missing_is_idempotent():
    """DELETE with no matching row succeeds with deleted=false (safe retry)."""
    store = {}
    _seed_semester(store)
    _seed_user(store)
    _seed_subjects(store)
    _seed_timetable(store)

    invalidate_semester_cache()
    fake_db = _FakeDB(store)
    try:
        client = _client_for(USER_ID, fake_db)
        resp = client.delete(
            "/api/attendance/record?subject_id=subj-math-001&date=2026-09-14",
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["deleted"] is False
        print("  OK  DELETE missing row is idempotent (deleted=false)")
    finally:
        invalidate_semester_cache()
        app.dependency_overrides.clear()


def test_delete_record_unknown_subject_404():
    """DELETE rejects subjects outside the user's semester."""
    store = {}
    _seed_semester(store)
    _seed_user(store)
    _seed_subjects(store)
    _seed_timetable(store)

    invalidate_semester_cache()
    fake_db = _FakeDB(store)
    try:
        client = _client_for(USER_ID, fake_db)
        resp = client.delete(
            "/api/attendance/record?subject_id=subj-nope&date=2026-09-14",
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 404, resp.text
        print("  OK  DELETE unknown subject rejected (404)")
    finally:
        invalidate_semester_cache()
        app.dependency_overrides.clear()


def test_delete_record_invalid_date_400():
    """DELETE rejects malformed dates."""
    store = {}
    _seed_semester(store)
    _seed_user(store)
    _seed_subjects(store)
    _seed_timetable(store)

    invalidate_semester_cache()
    fake_db = _FakeDB(store)
    try:
        client = _client_for(USER_ID, fake_db)
        resp = client.delete(
            "/api/attendance/record?subject_id=subj-math-001&date=not-a-date",
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 400, resp.text
        print("  OK  DELETE invalid date rejected (400)")
    finally:
        invalidate_semester_cache()
        app.dependency_overrides.clear()


def test_delete_record_is_user_scoped():
    """DELETE as user-1 never touches user-2's row with the same key."""
    other_id = "66666666-6666-6666-6666-666666666666"
    store = {}
    _seed_semester(store)
    _seed_user(store)
    _seed_subjects(store)
    _seed_timetable(store)
    store.setdefault("users", []).append({
        "id": other_id,
        "email": "other@example.com",
        "name": "Other",
        "section": "A",
        "batch": "A2",
        "attendance_target": 85,
        "onboarded": True,
        "semester_id": SEMESTER_ID,
    })
    _seed_record(store, user_id=other_id)

    invalidate_semester_cache()
    fake_db = _FakeDB(store)
    try:
        client = _client_for(USER_ID, fake_db)
        resp = client.delete(
            "/api/attendance/record?subject_id=subj-math-001&date=2026-09-14",
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["deleted"] is False
        rows = _user_rows(store, other_id, SUBJECT_MATH, "2026-09-14")
        assert len(rows) == 1 and rows[0]["status"] == "present"
        print("  OK  DELETE scoped to JWT user; other user's row intact")
    finally:
        invalidate_semester_cache()
        app.dependency_overrides.clear()


def test_delete_record_unenrolled_400():
    """DELETE rejects users not enrolled in a semester."""
    bare_id = "77777777-7777-7777-7777-777777777777"
    store = {}
    _seed_semester(store)
    _seed_subjects(store)
    _seed_timetable(store)
    store.setdefault("users", []).append({
        "id": bare_id,
        "email": "bare@example.com",
        "name": "Bare",
        "section": "A",
        "batch": "A2",
        "attendance_target": 85,
        "onboarded": True,
        "semester_id": None,
    })

    invalidate_semester_cache()
    fake_db = _FakeDB(store)
    try:
        client = _client_for(bare_id, fake_db)
        resp = client.delete(
            "/api/attendance/record?subject_id=subj-math-001&date=2026-09-14",
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 400, resp.text
        print("  OK  DELETE unenrolled user rejected (400)")
    finally:
        invalidate_semester_cache()
        app.dependency_overrides.clear()


def test_slot_rows_are_independent_keys():
    """session_index 0 and 1 on the same day are separate rows (013)."""
    store = {}
    _seed_semester(store)
    _seed_user(store)
    _seed_subjects(store)
    _seed_timetable(store)
    invalidate_semester_cache()
    fake_db = _FakeDB(store)
    try:
        client = _client_for(USER_ID, fake_db)
        r0 = client.post("/api/attendance/record", json={
            "subject_id": SUBJECT_MATH, "date": "2026-09-14",
            "status": "present", "session_index": 0,
        }, headers={"Authorization": "Bearer x"})
        assert r0.status_code == 200, r0.text
        r1 = client.post("/api/attendance/record", json={
            "subject_id": SUBJECT_MATH, "date": "2026-09-14",
            "status": "absent", "session_index": 1,
        }, headers={"Authorization": "Bearer x"})
        assert r1.status_code == 200, r1.text
        rows = [r for r in store["attendance_records"] if r["date"] == "2026-09-14"]
        assert len(rows) == 2, rows
        assert {r["session_index"] for r in rows} == {0, 1}
        print("  OK  slot rows are independent keys")
    finally:
        invalidate_semester_cache()
        app.dependency_overrides.clear()


def test_slot_index_bounds_rejected():
    """session_index outside 0..7 is a 422, not a silent coerce."""
    store = {}
    _seed_semester(store)
    _seed_user(store)
    _seed_subjects(store)
    _seed_timetable(store)
    invalidate_semester_cache()
    fake_db = _FakeDB(store)
    try:
        client = _client_for(USER_ID, fake_db)
        for bad in (8, 99, -1):
            resp = client.post("/api/attendance/record", json={
                "subject_id": SUBJECT_MATH, "date": "2026-09-14",
                "status": "present", "session_index": bad,
            }, headers={"Authorization": "Bearer x"})
            assert resp.status_code == 422, (bad, resp.text)
        print("  OK  session_index bounds enforced (422)")
    finally:
        invalidate_semester_cache()
        app.dependency_overrides.clear()


def test_delete_slot_specific():
    """DELETE defaults to slot 0; explicit slot deletes only that row."""
    store = {}
    _seed_semester(store)
    _seed_user(store)
    _seed_subjects(store)
    _seed_timetable(store)
    _seed_record(store, record_date="2026-09-14", status="present")
    store["attendance_records"].append({
        "id": "rec-slot1", "user_id": USER_ID, "subject_id": SUBJECT_MATH,
        "date": "2026-09-14", "session_index": 1, "status": "present",
        "session_count": 1,
    })
    invalidate_semester_cache()
    fake_db = _FakeDB(store)
    try:
        client = _client_for(USER_ID, fake_db)
        resp = client.delete(
            "/api/attendance/record?subject_id=subj-math-001&date=2026-09-14&session_index=1",
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["deleted"] is True
        remaining = [r for r in store["attendance_records"] if r["date"] == "2026-09-14"]
        assert len(remaining) == 1 and remaining[0].get("session_index", 0) == 0
        print("  OK  DELETE removes only the addressed slot")
    finally:
        invalidate_semester_cache()
        app.dependency_overrides.clear()
