"""
NoBunk V2 — Baseline coverage cutoff (attendance_baselines.as_of_date).

Regression tests for the double-counting bug: a baseline created at onboarding
covers attendance THROUGH as_of_date (inclusive), so records only count when

    record.date > baseline.as_of_date

  1. counts side    — compose_totals / count_records_after_cutoffs
  2. write side     — _check_baseline_overlap (record POST must be rejected
                      inside the covered window, including legacy NULL rows)
  3. cutoff         — baseline_as_of_date (last completed class day)
  4. agreement      — POST /api/attendance/baseline stores that same cutoff,
                      and GET /api/onboarding/scheduled-counts reports counts
                      through it, so the client's `conducted` always validates
  5. backfill       — resolve_backfill_cutoff (deterministic or review, never
                      guessed) + run_backfill dry-run/apply

Offline: FakeDB only, no network. Usage:
    python -m pytest tests/test_baseline_cutoff.py -v
"""

from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core.auth import get_current_user_id
from app.core.database import get_user_db
from app.main import app
from app.services.semester import (
    SemesterContext,
    baseline_as_of_date,
    baseline_cutoffs,
    compose_totals,
    count_records_after_cutoffs,
    invalidate_semester_cache,
)

# ═══════════════════════════════════════════════════════════════
# FIXTURES
# ═══════════════════════════════════════════════════════════════

SEMESTER_ID = "a1000000-0000-0000-0000-000000000001"
USER_ID = "d329fdab-b52a-4fd4-b606-52566b441b92"
SEM_START = date(2026, 9, 8)
SEM_END = date(2026, 12, 31)

SUBJ_MATH = "subj-math-001"
SUBJ_JAVA = "subj-java-001"
SUBJ_DDCO = "subj-ddco-001"
SUBJ_LAB = "subj-dsalab-001"

# Section A, batch A2. Week 1 = Tue 08 → Sat 12 (Mon 14 is a holiday):
#   Tue 08 math · Wed 09 math · Thu 10 math · Fri 11 java x2 · Sat 12 ddco
ENTRIES = [
    {"id": "e-mon-math", "semester_id": SEMESTER_ID, "section": "A", "batch": None,
     "day_of_week": 0, "subject_id": SUBJ_MATH, "start_time": "10:20", "end_time": "11:20", "is_lab": False},
    {"id": "e-mon-lab", "semester_id": SEMESTER_ID, "section": "A", "batch": "A2",
     "day_of_week": 0, "subject_id": SUBJ_LAB, "start_time": "08:00", "end_time": "10:00", "is_lab": True},
    {"id": "e-tue-math", "semester_id": SEMESTER_ID, "section": "A", "batch": None,
     "day_of_week": 1, "subject_id": SUBJ_MATH, "start_time": "09:00", "end_time": "10:00", "is_lab": False},
    {"id": "e-wed-math", "semester_id": SEMESTER_ID, "section": "A", "batch": None,
     "day_of_week": 2, "subject_id": SUBJ_MATH, "start_time": "08:00", "end_time": "09:00", "is_lab": False},
    {"id": "e-thu-math", "semester_id": SEMESTER_ID, "section": "A", "batch": None,
     "day_of_week": 3, "subject_id": SUBJ_MATH, "start_time": "10:20", "end_time": "11:20", "is_lab": False},
    # Friday = two Java sessions (they collapse to ONE attendance row).
    {"id": "e-fri-java-1", "semester_id": SEMESTER_ID, "section": "A", "batch": None,
     "day_of_week": 4, "subject_id": SUBJ_JAVA, "start_time": "08:00", "end_time": "09:00", "is_lab": False},
    {"id": "e-fri-java-2", "semester_id": SEMESTER_ID, "section": "A", "batch": None,
     "day_of_week": 4, "subject_id": SUBJ_JAVA, "start_time": "11:20", "end_time": "12:20", "is_lab": False},
    {"id": "e-sat-ddco", "semester_id": SEMESTER_ID, "section": "A", "batch": None,
     "day_of_week": 5, "subject_id": SUBJ_DDCO, "start_time": "09:00", "end_time": "10:00", "is_lab": False},
]

SUBJECTS = [
    {"id": SUBJ_MATH, "semester_id": SEMESTER_ID, "name": "Math", "is_lab": False},
    {"id": SUBJ_JAVA, "semester_id": SEMESTER_ID, "name": "Java", "is_lab": False},
    {"id": SUBJ_DDCO, "semester_id": SEMESTER_ID, "name": "DDCO", "is_lab": False},
    {"id": SUBJ_LAB, "semester_id": SEMESTER_ID, "name": "DSA Lab", "is_lab": True},
]

HOLIDAYS = [{"date": date(2026, 9, 14), "semester_id": SEMESTER_ID}]  # Varasiddhi Vinayaka Chaturthi

# Scheduled counts through 2026-09-12 (semester start 09-08 → last class day).
WEEK1_COUNTS = {SUBJ_MATH: 3, SUBJ_JAVA: 2, SUBJ_DDCO: 1, SUBJ_LAB: 0}


def _ctx() -> SemesterContext:
    return SemesterContext(
        semester_id=SEMESTER_ID,
        start_date=SEM_START,
        end_date=SEM_END,
        entries=ENTRIES,
        holidays=HOLIDAYS,
        overrides=[],
        events=[],
        blackout_dates=set(),
        subjects=SUBJECTS,
        subject_map={s["id"]: s["name"] for s in SUBJECTS},
    )


class _FakeTable:
    """Minimal PostgREST stand-in: select/eq/insert/update + execute."""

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
        if self._updates is not None:
            matched = [r for r in rows if all(r.get(k) == v for k, v in self._filters.items())
                       and all(r.get(k) in vals for k, vals in self._in_filters.items())]
            for r in matched:
                r.update(self._updates)
            return SimpleNamespace(data=[dict(r) for r in matched])
        matched = [r for r in rows if all(r.get(k) == v for k, v in self._filters.items())
                   and all(r.get(k) in vals for k, vals in self._in_filters.items())]
        return SimpleNamespace(data=[dict(r) for r in matched])


class _FakeDB:
    def __init__(self, store=None):
        self.store: dict = store or {}

    def table(self, name):
        return _FakeTable(self, name)


def _week1_store() -> dict:
    """Store mirroring the fixtures above (semester + user + subjects)."""
    return {
        "semester_config": [{
            "id": SEMESTER_ID,
            "name": "3rd Semester ISE",
            "start_date": SEM_START.isoformat(),
            "end_date": SEM_END.isoformat(),
        }],
        "users": [{
            "id": USER_ID,
            "email": "student@example.com",
            "name": "Test Student",
            "section": "A",
            "batch": "A2",
            "attendance_target": 85,
            "onboarded": False,
            "semester_id": SEMESTER_ID,
        }],
        "subjects": [dict(s) for s in SUBJECTS],
        "timetable_entries": [dict(e) for e in ENTRIES],
        "holidays": [{"id": "hol-1", "date": "2026-09-14", "semester_id": SEMESTER_ID}],
        "timetable_overrides": [],
        "events": [],
        "attendance_baselines": [],
        "attendance_records": [],
        "baseline_as_of_review": [],
    }


def _client(user_id: str, fake_db: _FakeDB):
    app.dependency_overrides[get_current_user_id] = lambda: user_id
    app.dependency_overrides[get_user_db] = lambda: fake_db
    return TestClient(app)


def _release_client():
    app.dependency_overrides.pop(get_current_user_id, None)
    app.dependency_overrides.pop(get_user_db, None)


# ═══════════════════════════════════════════════════════════════
# 1. COUNTS SIDE — totals must apply the per-subject cutoff
# ═══════════════════════════════════════════════════════════════


def test_records_inside_covered_window_are_not_counted():
    """record.date <= as_of_date is baseline coverage → excluded from totals."""
    baselines = [{"subject_id": SUBJ_MATH, "conducted": 20, "present": 18, "as_of_date": "2026-09-12"}]
    records = [
        {"subject_id": SUBJ_MATH, "status": "present", "date": "2026-09-10"},
        {"subject_id": SUBJ_MATH, "status": "absent", "date": "2026-09-12"},   # == cutoff
        {"subject_id": SUBJ_MATH, "status": "present", "date": "2026-09-15"},   # > cutoff
        {"subject_id": SUBJ_MATH, "status": "cancelled", "date": "2026-09-16"}, # cancelled never counts
    ]
    totals = count_records_after_cutoffs(records, baseline_cutoffs(baselines))
    assert totals[SUBJ_MATH] == {"conducted": 1, "present": 1}


def test_totals_are_baseline_plus_only_post_cutoff_records():
    """compose_totals: baseline window is never double counted."""
    baselines = [{"subject_id": SUBJ_MATH, "conducted": 20, "present": 18, "as_of_date": "2026-09-12"}]
    records = [
        {"subject_id": SUBJ_MATH, "status": "present", "date": "2026-09-10"},  # covered
        {"subject_id": SUBJ_MATH, "status": "present", "date": "2026-09-16"},
        {"subject_id": SUBJ_MATH, "status": "absent", "date": "2026-09-17"},
    ]
    totals = compose_totals([SUBJ_MATH], baselines, records)
    assert totals[SUBJ_MATH] == {"conducted": 22, "present": 19}


def test_subject_without_baseline_counts_every_record():
    """No baseline row → no cutoff → unchanged behaviour."""
    records = [{"subject_id": SUBJ_DDCO, "status": "present", "date": "2026-09-10"}]
    totals = count_records_after_cutoffs(records, baseline_cutoffs([]))
    assert totals[SUBJ_DDCO] == {"conducted": 1, "present": 1}


def test_legacy_null_as_of_counts_records_as_is_until_backfilled():
    """
    NULL as_of_date = unknown coverage. The read path must not invent a
    cutoff (it counts as-is); the write path refuses dates that cannot be
    safe — see _check_baseline_overlap tests. Backfill resolves the value.
    """
    baselines = [{"subject_id": SUBJ_MATH, "conducted": 20, "present": 18, "as_of_date": None}]
    cutoffs = baseline_cutoffs(baselines)
    assert cutoffs[SUBJ_MATH] is None
    records = [{"subject_id": SUBJ_MATH, "status": "present", "date": "2026-09-10"}]
    assert count_records_after_cutoffs(records, cutoffs)[SUBJ_MATH]["conducted"] == 1


def test_unparseable_record_date_fails_open():
    """Never lose data: a bad date still counts."""
    baselines = [{"subject_id": SUBJ_MATH, "as_of_date": "2026-09-12"}]
    records = [{"subject_id": SUBJ_MATH, "status": "present", "date": "not-a-date"}]
    assert count_records_after_cutoffs(records, baseline_cutoffs(baselines))[SUBJ_MATH]["conducted"] == 1


# ═══════════════════════════════════════════════════════════════
# 2. WRITE SIDE — recording inside the covered window must 400
# ═══════════════════════════════════════════════════════════════


def test_record_on_or_before_as_of_rejected():
    from app.routes.attendance import _check_baseline_overlap

    def check(target):
        store = {"attendance_baselines": [{
            "user_id": USER_ID, "subject_id": SUBJ_MATH,
            "as_of_date": "2026-09-12", "created_at": "2026-09-14T17:40:32.548165+00:00",
        }]}
        _check_baseline_overlap(_FakeDB(store), USER_ID, SUBJ_MATH, target)

    for covered in (date(2026, 9, 8), date(2026, 9, 12)):
        try:
            check(covered)
            raise AssertionError(f"{covered} is covered by as_of 2026-09-12 and must be rejected")
        except HTTPException as e:
            assert e.status_code == 400
            assert "already covered by your onboarding baseline" in e.detail

    check(date(2026, 9, 13))  # first editable day (as_of + 1) → allowed
    check(date(2026, 9, 15))  # later → allowed


def test_legacy_null_as_of_blocks_only_dates_before_creation():
    """
    Legacy row (created 2026-09-14 IST): cannot cover its creation day or
    later, but backdated writes into the pre-creation window are rejected.
    """
    from app.routes.attendance import _check_baseline_overlap

    def check(target):
        store = {"attendance_baselines": [{
            "user_id": USER_ID, "subject_id": SUBJ_MATH,
            "as_of_date": None, "created_at": "2026-09-14T17:40:32.548165+00:00",
        }]}
        _check_baseline_overlap(_FakeDB(store), USER_ID, SUBJ_MATH, target)

    for blocked in (date(2026, 9, 8), date(2026, 9, 13)):
        try:
            check(blocked)
            raise AssertionError(f"{blocked} predates baseline creation and must be rejected")
        except HTTPException as e:
            assert e.status_code == 400
            assert "could double-count" in e.detail

    check(date(2026, 9, 14))  # creation day → allowed (today's marking)
    check(date(2026, 9, 16))  # later → allowed


def test_legacy_null_as_of_without_timestamps_fails_closed():
    from app.routes.attendance import _check_baseline_overlap

    store = {"attendance_baselines": [{
        "user_id": USER_ID, "subject_id": SUBJ_MATH, "as_of_date": None, "created_at": None,
    }]}
    try:
        _check_baseline_overlap(_FakeDB(store), USER_ID, SUBJ_MATH, date(2026, 9, 16))
        raise AssertionError("no coverage date and no timestamp → must fail closed")
    except HTTPException as e:
        assert e.status_code == 400
        assert "backfill" in e.detail


def test_overlap_check_fails_closed_on_db_error():
    """If coverage cannot be checked, the write must be rejected (503)."""
    from app.routes.attendance import _check_baseline_overlap

    class _BrokenDB:
        def table(self, name):
            raise RuntimeError("boom")

    try:
        _check_baseline_overlap(_BrokenDB(), USER_ID, SUBJ_MATH, date(2026, 9, 16))
        raise AssertionError("DB failure must not allow an unchecked insert")
    except HTTPException as e:
        assert e.status_code == 503
        assert "temporarily unavailable" in e.detail
        assert "boom" not in e.detail  # internals are not echoed to clients


def test_no_baseline_row_means_no_restriction():
    from app.routes.attendance import _check_baseline_overlap

    _check_baseline_overlap(_FakeDB({"attendance_baselines": []}), USER_ID, SUBJ_MATH, date(2026, 9, 8))


def test_record_post_rejected_when_baseline_lookup_fails():
    """A DB failure during validation must not insert an unchecked record."""
    class _BaselineFailureDB(_FakeDB):
        def table(self, name):
            if name == "attendance_baselines":
                raise RuntimeError("boom")
            return super().table(name)

    invalidate_semester_cache()
    fake_db = _BaselineFailureDB(_week1_store())
    try:
        client = _client(USER_ID, fake_db)
        with patch("app.routes.attendance.today_local", return_value=date(2026, 9, 15)):
            resp = client.post(
                "/api/attendance/record",
                json={"subject_id": SUBJ_MATH, "date": "2026-09-15", "status": "present"},
            )
        assert resp.status_code == 503, resp.text
        assert "temporarily unavailable" in resp.json()["detail"]
        assert fake_db.store["attendance_records"] == []
    finally:
        _release_client()


def test_covered_record_rejected_and_valid_record_is_upserted():
    """Covered dates 400; a valid date inserts once and a repeat is an upsert."""
    invalidate_semester_cache()
    store = _week1_store()
    store["attendance_baselines"] = [{
        "id": "bl-1", "user_id": USER_ID, "subject_id": SUBJ_MATH,
        "as_of_date": "2026-09-12", "created_at": "2026-09-14T17:40:32+00:00",
        "conducted": 3, "present": 3,
    }]
    fake_db = _FakeDB(store)
    try:
        client = _client(USER_ID, fake_db)
        with patch("app.routes.attendance.today_local", return_value=date(2026, 9, 15)):
            covered = client.post(
                "/api/attendance/record",
                json={"subject_id": SUBJ_MATH, "date": "2026-09-12", "status": "present"},
            )
            valid = client.post(
                "/api/attendance/record",
                json={"subject_id": SUBJ_MATH, "date": "2026-09-15", "status": "present"},
            )
            repeat = client.post(
                "/api/attendance/record",
                json={"subject_id": SUBJ_MATH, "date": "2026-09-15", "status": "absent"},
            )
        assert covered.status_code == 400
        assert valid.status_code == 200, valid.text
        assert repeat.status_code == 200, repeat.text
        assert len(fake_db.store["attendance_records"]) == 1
        assert fake_db.store["attendance_records"][0]["status"] == "absent"
    finally:
        _release_client()


# ═══════════════════════════════════════════════════════════════
# 3. CUTOFF — baseline_as_of_date = last completed class day
# ═══════════════════════════════════════════════════════════════


def test_baseline_as_of_date_on_holiday_after_week_one():
    """Onboarding on 2026-09-14 (holiday) covers through 2026-09-12."""
    assert baseline_as_of_date(_ctx(), "A", "A2", date(2026, 9, 14)) == date(2026, 9, 12)


def test_baseline_as_of_date_skips_sunday_and_holiday():
    assert baseline_as_of_date(_ctx(), "A", "A2", date(2026, 9, 15)) == date(2026, 9, 12)
    assert baseline_as_of_date(_ctx(), "A", "A2", date(2026, 9, 16)) == date(2026, 9, 15)


def test_baseline_as_of_date_before_any_session_covers_nothing():
    """On/before semester start → day before start (covers nothing)."""
    assert baseline_as_of_date(_ctx(), "A", "A2", date(2026, 9, 8)) == date(2026, 9, 7)
    assert baseline_as_of_date(_ctx(), "A", "A2", date(2026, 9, 1)) == date(2026, 9, 7)


def test_baseline_as_of_date_matches_past_counts_through_that_date():
    """The cutoff's scheduled counts are exactly what a baseline may claim."""
    ctx = _ctx()
    cutoff = baseline_as_of_date(ctx, "A", "A2", date(2026, 9, 14))
    assert cutoff == date(2026, 9, 12)
    assert ctx.past_counts("A", "A2", cutoff) == WEEK1_COUNTS


# ═══════════════════════════════════════════════════════════════
# 4. AGREEMENT — baseline POST stores the cutoff the client counted to
# ═══════════════════════════════════════════════════════════════


def test_set_baseline_stores_last_completed_session_as_cutoff():
    store = _week1_store()
    fake_db = _FakeDB(store)
    invalidate_semester_cache()
    client = _client(USER_ID, fake_db)
    try:
        with patch("app.routes.attendance.today_local", return_value=date(2026, 9, 14)):
            payload = {"baselines": [
                {"subject_id": sid, "conducted": n, "present": n}
                for sid, n in WEEK1_COUNTS.items() if n > 0
            ]}
            resp = client.post("/api/attendance/baseline", json=payload)
        assert resp.status_code == 200, resp.text
        rows = store["attendance_baselines"]
        assert rows and all(r["as_of_date"] == "2026-09-12" for r in rows), rows
    finally:
        _release_client()
        invalidate_semester_cache()


def test_set_baseline_rejects_counts_beyond_the_cutoff():
    """
    Old frontend sent counts through TODAY; on a class day that overstates
    coverage past the cutoff → 400 (this is why scheduled-counts reports
    counts_through — see the onboarding test below).
    """
    store = _week1_store()
    fake_db = _FakeDB(store)
    invalidate_semester_cache()
    client = _client(USER_ID, fake_db)
    try:
        with patch("app.routes.attendance.today_local", return_value=date(2026, 9, 15)):  # class day
            # counts through TODAY (2026-09-15) = math 4 > counts through cutoff
            payload = {"baselines": [
                {"subject_id": sid, "conducted": n, "present": n}
                for sid, n in WEEK1_COUNTS.items() if n > 0
            ]}
            payload["baselines"][0] = {"subject_id": SUBJ_MATH, "conducted": WEEK1_COUNTS[SUBJ_MATH] + 1,
                                       "present": WEEK1_COUNTS[SUBJ_MATH] + 1}
            resp = client.post("/api/attendance/baseline", json=payload)
        assert resp.status_code == 400, resp.text
        assert "exceeds scheduled" in resp.json()["detail"]
        assert store["attendance_baselines"] == []
    finally:
        _release_client()
        invalidate_semester_cache()


def test_onboarding_scheduled_counts_stop_at_the_cutoff():
    """
    scheduled-counts must report counts THROUGH the cutoff (and say so), so
    the client's `conducted` equals the baseline's coverage.
    """
    store = _week1_store()
    fake_db = _FakeDB(store)
    invalidate_semester_cache()
    client = _client(USER_ID, fake_db)
    try:
        with patch("app.routes.onboarding.today_local", return_value=date(2026, 9, 15)):  # class day
            resp = client.get("/api/onboarding/scheduled-counts")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["counts_through"] == "2026-09-12"
        counts = {s["subject_id"]: s["scheduled_count"] for s in data["subjects"]}
        assert counts == WEEK1_COUNTS, counts
    finally:
        _release_client()
        invalidate_semester_cache()


# ═══════════════════════════════════════════════════════════════
# 5. BACKFILL — deterministic cutoff, or review (never guessed)
# ═══════════════════════════════════════════════════════════════


def test_backfill_resolves_unique_session_day():
    from app.services.baseline_backfill import resolve_backfill_cutoff

    scheduled_through = {
        date(2026, 9, 8): {SUBJ_MATH: 1},
        date(2026, 9, 9): {SUBJ_MATH: 2},
        date(2026, 9, 12): {SUBJ_MATH: 3},
    }
    assert resolve_backfill_cutoff({SUBJ_MATH: 3}, scheduled_through, SEM_START) == date(2026, 9, 12)
    assert resolve_backfill_cutoff({SUBJ_MATH: 1}, scheduled_through, SEM_START) == date(2026, 9, 8)


def test_backfill_zero_conducted_covers_nothing():
    from app.services.baseline_backfill import resolve_backfill_cutoff

    scheduled_through = {date(2026, 9, 8): {SUBJ_MATH: 1}}
    assert resolve_backfill_cutoff({SUBJ_MATH: 0}, scheduled_through, SEM_START) == date(2026, 9, 7)


def test_backfill_unreproducible_counts_go_to_review():
    from app.services.baseline_backfill import resolve_backfill_cutoff

    scheduled_through = {date(2026, 9, 12): {SUBJ_MATH: 3}}
    assert resolve_backfill_cutoff({SUBJ_MATH: 99}, scheduled_through, SEM_START) is None


def test_backfill_flat_counts_resolve_when_no_record_in_window():
    """
    Counts go flat after a subject's last session (Sep 10 → Sep 12 all show
    math=3), but those cutoffs exclude exactly the same records, so they are
    the same cutoff: the latest matching day wins.
    """
    from app.services.baseline_backfill import resolve_backfill_cutoff

    scheduled_through = {
        date(2026, 9, 8): {SUBJ_MATH: 1},
        date(2026, 9, 9): {SUBJ_MATH: 2},
        date(2026, 9, 10): {SUBJ_MATH: 3},
        date(2026, 9, 11): {SUBJ_MATH: 3, SUBJ_JAVA: 2},
        date(2026, 9, 12): {SUBJ_MATH: 3, SUBJ_JAVA: 2, SUBJ_DDCO: 1},
    }
    # No blocking dates given → multi-day match stays conservative (review).
    assert resolve_backfill_cutoff({SUBJ_MATH: 3}, scheduled_through, SEM_START) is None
    # With the record set (all records are on/before the first match): latest day.
    blocking = {date(2026, 9, 8), date(2026, 9, 9), date(2026, 9, 10)}
    assert resolve_backfill_cutoff(
        {SUBJ_MATH: 3}, scheduled_through, SEM_START, blocking_dates=blocking
    ) == date(2026, 9, 12)


def test_backfill_record_between_matching_days_goes_to_review():
    """A record inside the matching window makes the choice real → review."""
    from app.services.baseline_backfill import resolve_backfill_cutoff

    scheduled_through = {
        date(2026, 9, 10): {SUBJ_MATH: 3},
        date(2026, 9, 12): {SUBJ_MATH: 3},
    }
    assert resolve_backfill_cutoff(
        {SUBJ_MATH: 3}, scheduled_through, SEM_START, blocking_dates={date(2026, 9, 11)}
    ) is None


def test_cumulative_session_counts_accumulate_per_session_day():
    from app.services.baseline_backfill import cumulative_session_counts

    counts = cumulative_session_counts(_ctx(), "A", "A2", SEM_START, date(2026, 9, 12))
    assert counts[date(2026, 9, 12)] == {SUBJ_MATH: 3, SUBJ_JAVA: 2, SUBJ_DDCO: 1}
    assert counts[date(2026, 9, 11)] == {SUBJ_MATH: 3, SUBJ_JAVA: 2}
    assert date(2026, 9, 13) not in counts  # no sessions on Sunday


def test_backfill_dry_run_classifies_without_writing():
    from app.services.baseline_backfill import run_backfill

    store = _week1_store()
    store["attendance_baselines"] = [
        {"id": "b-math", "user_id": USER_ID, "subject_id": SUBJ_MATH,
         "conducted": 3, "present": 3, "as_of_date": None,
         "created_at": "2026-09-14T17:40:32.548165+00:00"},
    ]
    fake_db = _FakeDB(store)
    invalidate_semester_cache()
    try:
        result = run_backfill(fake_db, apply=False)
        assert result["pending"] == 1
        assert result["applied"] == []
        assert result["updates"] == [{
            "baseline_id": "b-math", "user_id": USER_ID, "subject_id": SUBJ_MATH,
            "as_of_date": "2026-09-12", "created_at": "2026-09-14T17:40:32.548165+00:00",
        }]
        assert store["attendance_baselines"][0]["as_of_date"] is None  # dry run: untouched
        assert store["baseline_as_of_review"] == []
    finally:
        invalidate_semester_cache()


def test_backfill_apply_writes_cutoffs_and_queues_ambiguous_rows():
    from app.services.baseline_backfill import run_backfill

    store = _week1_store()
    store["attendance_baselines"] = [
        {"id": "b-math", "user_id": USER_ID, "subject_id": SUBJ_MATH,
         "conducted": 3, "present": 3, "as_of_date": None,
         "created_at": "2026-09-14T17:40:32.548165+00:00"},
        {"id": "b-java", "user_id": USER_ID, "subject_id": SUBJ_JAVA,
         "conducted": 99, "present": 0, "as_of_date": None,
         "created_at": "2026-09-14T17:40:32.548165+00:00"},
    ]
    fake_db = _FakeDB(store)
    invalidate_semester_cache()
    try:
        result = run_backfill(fake_db, apply=True)
        by_id = {r["id"]: r for r in store["attendance_baselines"]}
        assert by_id["b-math"]["as_of_date"] == "2026-09-12"   # written
        assert by_id["b-java"]["as_of_date"] is None            # never invented
        review_ids = [r["baseline_id"] for r in store["baseline_as_of_review"]]
        assert review_ids == ["b-java"]
        assert store["baseline_as_of_review"][0]["reason"]
        assert result["errors"] == []
    finally:
        invalidate_semester_cache()


# ═══════════════════════════════════════════════════════════════
# 6. CANONICAL EDIT WINDOW — frontend and backend share one rule
# ═══════════════════════════════════════════════════════════════


def test_baseline_edit_window_inclusive_legacy_and_blocked():
    from app.services.semester import baseline_covers_date, baseline_edit_window

    inclusive = baseline_edit_window({
        "subject_id": SUBJ_MATH, "as_of_date": "2026-09-12",
    })
    assert inclusive == {
        "mode": "inclusive",
        "cutoff": "2026-09-12",
        "editable_from": "2026-09-13",
    }
    assert baseline_covers_date(
        {"subject_id": SUBJ_MATH, "as_of_date": "2026-09-12"}, date(2026, 9, 12)
    ) is True
    assert baseline_covers_date(
        {"subject_id": SUBJ_MATH, "as_of_date": "2026-09-12"}, date(2026, 9, 13)
    ) is False

    # 17:40 UTC = 23:10 IST on the same calendar day.
    legacy_same_day = baseline_edit_window({
        "subject_id": SUBJ_MATH, "as_of_date": None,
        "created_at": "2026-09-14T17:40:32.548165+00:00",
    })
    assert legacy_same_day == {
        "mode": "before_created",
        "cutoff": "2026-09-14",
        "editable_from": "2026-09-14",
    }
    assert baseline_covers_date(
        {"subject_id": SUBJ_MATH, "as_of_date": None,
         "created_at": "2026-09-14T17:40:32.548165+00:00"},
        date(2026, 9, 13),
    ) is True
    assert baseline_covers_date(
        {"subject_id": SUBJ_MATH, "as_of_date": None,
         "created_at": "2026-09-14T17:40:32.548165+00:00"},
        date(2026, 9, 14),
    ) is False

    # 20:00 UTC = 01:30 IST on the NEXT calendar day.
    legacy_next_day = baseline_edit_window({
        "subject_id": SUBJ_MATH, "as_of_date": None,
        "created_at": "2026-09-14T20:00:00+00:00",
    })
    assert legacy_next_day["cutoff"] == "2026-09-15"
    assert legacy_next_day["editable_from"] == "2026-09-15"
    assert baseline_covers_date(
        {"subject_id": SUBJ_MATH, "as_of_date": None,
         "created_at": "2026-09-14T20:00:00+00:00"},
        date(2026, 9, 14),
    ) is True
    assert baseline_covers_date(
        {"subject_id": SUBJ_MATH, "as_of_date": None,
         "created_at": "2026-09-14T20:00:00+00:00"},
        date(2026, 9, 15),
    ) is False

    blocked = baseline_edit_window({
        "subject_id": SUBJ_MATH, "as_of_date": None, "created_at": None,
    })
    assert blocked == {"mode": "blocked", "cutoff": None, "editable_from": None}
    assert baseline_covers_date(
        {"subject_id": SUBJ_MATH, "as_of_date": None, "created_at": None},
        date(2026, 9, 15),
    ) is True

    none = baseline_edit_window(None)
    assert none == {"mode": "none", "cutoff": None, "editable_from": None}
    assert baseline_covers_date(None, date(2026, 9, 15)) is False


def test_baseline_endpoint_exposes_canonical_edit_window():
    store = _week1_store()
    store["attendance_baselines"] = [
        {
            "id": "bl-math", "user_id": USER_ID, "subject_id": SUBJ_MATH,
            "conducted": 4, "present": 3, "as_of_date": "2026-09-12",
        },
        {
            "id": "bl-java", "user_id": USER_ID, "subject_id": SUBJ_JAVA,
            "conducted": 2, "present": 2, "as_of_date": None,
            "created_at": "2026-09-14T20:00:00+00:00",
        },
    ]
    client = _client(USER_ID, _FakeDB(store))
    try:
        resp = client.get(
            "/api/attendance/baseline",
            headers={"Authorization": "Bearer x"},
        )
        assert resp.status_code == 200, resp.text
        rows = {b["subject_id"]: b for b in resp.json()["baselines"]}
        assert rows[SUBJ_MATH]["edit_mode"] == "inclusive"
        assert rows[SUBJ_MATH]["edit_cutoff"] == "2026-09-12"
        assert rows[SUBJ_MATH]["editable_from"] == "2026-09-13"
        assert rows[SUBJ_JAVA]["edit_mode"] == "before_created"
        assert rows[SUBJ_JAVA]["edit_cutoff"] == "2026-09-15"
        assert rows[SUBJ_JAVA]["editable_from"] == "2026-09-15"
    finally:
        _release_client()
