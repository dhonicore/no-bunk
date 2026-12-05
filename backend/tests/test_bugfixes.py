"""
Regressions for the audit fixes:

- record validation uses the schedule engine (blackouts / cancel_subject),
  and rejects future / out-of-semester dates;
- override precedence is by type, not row order;
- recovery_needed compares exactly, not via the rounded display percentage;
- bulk updates on baseline-covered dates behave like single updates;
- baseline re-submission refuses to silently drop covered records;
- concurrent unique-violation on INSERT is treated as an upsert;
- "today" is the institution's timezone;
- shared config tables are SELECT-only for public roles.

Offline: FakeDB only, no network.
"""

from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.auth import get_current_user_id
from app.core.database import get_user_db
from app.main import app
from app.models.attendance import AttendanceRecordCreate
from app.models.user import UserPatch
from app.routes.attendance import (
    _validate_scheduled_from_ctx,
    mark_record,
    mark_records_bulk,
    set_baseline,
)
from app.services.attendance import effective_day_of_week, recovery_needed
from app.services.semester import SemesterContext, count_records_after_cutoffs, invalidate_semester_cache
from app.models.attendance import AttendanceRecordBulk, AttendanceBaselineBulk, AttendanceBaselineCreate

SEM = "a1000000-0000-0000-0000-000000000001"
USER = "d329fdab-b52a-4fd4-b606-52566b441b92"
MATH = "subj-math-001"

ENTRIES = [{
    "id": "e-mon-math", "semester_id": SEM, "section": "A", "batch": None,
    "day_of_week": 0, "subject_id": MATH, "start_time": "09:00", "end_time": "10:00",
    "is_lab": False, "room": "R1",
}]
SUBJECTS = [{"id": MATH, "semester_id": SEM, "name": "Math", "is_lab": False}]


def _ctx(**overrides):
    kwargs = dict(
        semester_id=SEM,
        start_date=date(2026, 9, 8),
        end_date=date(2026, 12, 31),
        entries=ENTRIES,
        holidays=[],
        overrides=[],
        events=[],
        blackout_dates=set(),
        subjects=SUBJECTS,
        subject_map={MATH: "Math"},
    )
    kwargs.update(overrides)
    return SemesterContext(**kwargs)


# ── Validation path ────────────────────────────────────────────


def test_validate_rejects_future_date():
    with patch("app.routes.attendance.today_local", return_value=date(2026, 9, 14)), \
         pytest.raises(HTTPException) as exc:
        _validate_scheduled_from_ctx(_ctx(), "A", "A2", MATH, date(2026, 9, 21))
    assert exc.value.status_code == 400
    assert "future" in exc.value.detail.lower()


def test_validate_rejects_out_of_semester_date():
    with pytest.raises(HTTPException) as exc:
        _validate_scheduled_from_ctx(_ctx(), "A", "A2", MATH, date(2026, 9, 7))
    assert exc.value.status_code == 400
    assert "semester" in exc.value.detail.lower()


def test_validate_rejects_blackout_date():
    # 2026-09-14 is a Monday with a scheduled class — but it is blacked out.
    ctx = _ctx(blackout_dates={date(2026, 9, 14)})
    with pytest.raises(HTTPException) as exc:
        _validate_scheduled_from_ctx(ctx, "A", "A2", MATH, date(2026, 9, 14))
    assert exc.value.status_code == 400


def test_validate_rejects_cancelled_subject():
    ctx = _ctx(overrides=[{
        "override_date": date(2026, 9, 14),
        "override_type": "cancel_subject",
        "subject_id": MATH,
    }])
    with pytest.raises(HTTPException) as exc:
        _validate_scheduled_from_ctx(ctx, "A", "A2", MATH, date(2026, 9, 14))
    assert exc.value.status_code == 400


def test_override_order_does_not_drop_off():
    day = date(2026, 9, 25)
    overrides = [
        {"override_date": day, "override_type": "cancel_subject", "subject_id": MATH},
        {"override_date": day, "override_type": "off"},
    ]
    assert effective_day_of_week(day, 4, overrides) is None
    assert effective_day_of_week(day, 4, list(reversed(overrides))) is None


def test_replace_day_survives_earlier_custom():
    day = date(2026, 9, 25)
    overrides = [
        {"override_date": day, "override_type": "custom"},
        {"override_date": day, "override_type": "replace_day", "target_day_of_week": 5},
    ]
    assert effective_day_of_week(day, 4, overrides) == 5


# ── Engine / model fixes ───────────────────────────────────────


def test_recovery_needed_exact_not_rounded():
    # 96/113 = 84.96% displays as "85.0%" but still needs one more class.
    assert recovery_needed(96, 113, 85) == 1
    assert recovery_needed(85, 100, 85) == 0


def test_cancelled_status_rejected_from_client():
    with pytest.raises(ValidationError):
        AttendanceRecordCreate(subject_id=MATH, date=date(2026, 9, 14), status="cancelled")


def test_user_patch_cannot_change_semester():
    patched = UserPatch(semester_id="other-semester", onboarded=True, attendance_target=80)
    assert "semester_id" not in patched.model_dump()
    assert patched.model_dump()["onboarded"] is True


def test_today_local_uses_institution_timezone():
    from app.core import time as time_mod

    class _FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            # 18:30 UTC = 00:00 next day in Asia/Kolkata.
            return datetime(2026, 9, 29, 18, 30, tzinfo=timezone.utc).astimezone(tz)

    with patch.object(time_mod, "_datetime", _FixedDateTime):
        assert time_mod.today_local() == date(2026, 9, 30)


# ── Fake DB + API-level regressions ────────────────────────────


class _FakeTable:
    def __init__(self, db, name):
        self.db = db
        self.name = name
        self.filters = {}
        self.in_filters = {}
        self.insert_rows = None
        self.updates = None

    def select(self, *a, **kw):
        return self

    def eq(self, k, v):
        self.filters[k] = v
        return self

    def in_(self, k, values):
        self.in_filters[k] = set(values)
        return self

    def order(self, *a, **kw):
        return self

    def limit(self, *a, **kw):
        return self

    def insert(self, rows):
        self.insert_rows = rows if isinstance(rows, list) else [rows]
        return self

    def upsert(self, rows, on_conflict=None):
        self.upsert_rows = rows if isinstance(rows, list) else [rows]
        self.on_conflict = on_conflict
        return self

    def update(self, data):
        self.updates = data
        return self

    def _matched(self, rows):
        return [
            r for r in rows
            if all(r.get(k) == v for k, v in self.filters.items())
            and all(r.get(k) in vals for k, vals in self.in_filters.items())
        ]

    def execute(self):
        rows = self.db.store.setdefault(self.name, [])
        upsert_rows = getattr(self, "upsert_rows", None)
        if upsert_rows is not None:
            keys = [k.strip() for k in (getattr(self, "on_conflict", "") or "").split(",") if k.strip()]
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
        if self.insert_rows is not None:
            # Optional hook: simulate a concurrent INSERT that won the race.
            if self.db.conflict_on == self.name:
                err = Exception("duplicate key value violates unique constraint")
                err.code = "23505"
                raise err
            added = []
            for r in self.insert_rows:
                row = dict(r)
                row.setdefault("id", f"fake-{len(rows)}")
                rows.append(row)
                added.append(dict(row))
            return SimpleNamespace(data=added)
        matched = self._matched(rows)
        if (self.name == "attendance_records" and getattr(self.db, "hide_existing_once", False)
                and not self.insert_rows and not self.updates):
            self.db.hide_existing_once = False
            matched = []
        if self.updates is not None:
            for r in matched:
                r.update(self.updates)
        return SimpleNamespace(data=[dict(r) for r in matched])


class _FakeDB:
    def __init__(self, store=None, conflict_on=None):
        self.store = store or {}
        self.conflict_on = conflict_on

    def table(self, name):
        return _FakeTable(self, name)


def _store():
    return {
        "semester_config": [{
            "id": SEM, "name": "Sem", "start_date": "2026-09-08", "end_date": "2026-12-31",
        }],
        "users": [{
            "id": USER, "email": "s@example.com", "name": "S", "section": "A", "batch": "A2",
            "attendance_target": 85, "onboarded": True, "semester_id": SEM,
        }],
        "subjects": [dict(s) for s in SUBJECTS],
        "timetable_entries": [dict(e) for e in ENTRIES],
        "holidays": [],
        "timetable_overrides": [],
        "events": [],
        "attendance_baselines": [],
        "attendance_records": [],
    }


def _client(db):
    app.dependency_overrides[get_current_user_id] = lambda: USER
    app.dependency_overrides[get_user_db] = lambda: db
    return TestClient(app)


def _release():
    app.dependency_overrides.pop(get_current_user_id, None)
    app.dependency_overrides.pop(get_user_db, None)


FIXED = patch("app.routes.attendance.today_local", return_value=date(2026, 9, 14))


def test_bulk_update_allowed_on_baseline_covered_date():
    db = _FakeDB(_store())
    db.store["attendance_baselines"].append({
        "id": "bl-1", "user_id": USER, "subject_id": MATH,
        "conducted": 1, "present": 1, "as_of_date": "2026-09-14",
    })
    db.store["attendance_records"].append({
        "id": "rec-1", "user_id": USER, "subject_id": MATH,
        "date": "2026-09-14", "session_index": 0, "status": "present",
    })
    client = _client(db)
    try:
        with FIXED:
            single = client.post("/api/attendance/record", json={
                "subject_id": MATH, "date": "2026-09-14", "status": "absent",
            })
            bulk = client.post("/api/attendance/record/bulk", json={"records": [{
                "subject_id": MATH, "date": "2026-09-14", "status": "present",
            }]})
        assert single.status_code == 200, single.text
        assert bulk.status_code == 200, bulk.text
        assert bulk.json()["updated"] == 1
    finally:
        _release()


def test_baseline_resubmit_rejects_covered_records():
    db = _FakeDB(_store())
    db.store["attendance_records"].append({
        "id": "rec-1", "user_id": USER, "subject_id": MATH,
        "date": "2026-09-10", "session_index": 0, "status": "present",
    })
    client = _client(db)
    try:
        with patch("app.routes.attendance.today_local", return_value=date(2026, 9, 16)):
            res = client.post("/api/attendance/baseline", json={"baselines": [{
                "subject_id": MATH, "conducted": 1, "present": 1,
            }]})
        assert res.status_code == 400, res.text
        assert "record" in res.json()["detail"].lower()
    finally:
        _release()


def test_insert_unique_conflict_becomes_upsert():
    db = _FakeDB(_store(), conflict_on="attendance_records")
    db.hide_existing_once = True
    db.store["attendance_records"].append({
        "id": "rec-1", "user_id": USER, "subject_id": MATH,
        "date": "2026-09-14", "session_index": 0, "status": "absent",
    })
    req = AttendanceRecordCreate(subject_id=MATH, date=date(2026, 9, 14), status="present")
    with patch("app.routes.attendance.today_local", return_value=date(2026, 9, 14)), \
         patch("app.routes.attendance._validate_scheduled_from_ctx"):
        result = mark_record(req, SimpleNamespace(state=SimpleNamespace()), USER, db)
    assert result["data"]["status"] == "absent"  # authoritative row re-read
    assert len(db.store["attendance_records"]) == 1


def test_double_session_mark_counts_twice_in_totals():
    totals = count_records_after_cutoffs(
        [{"subject_id": MATH, "date": "2026-09-14", "status": "present", "session_count": 2}],
        {},
        [MATH],
    )
    assert totals[MATH] == {"conducted": 2, "present": 2}
    # Legacy rows without the column keep their old weight.
    legacy = count_records_after_cutoffs(
        [{"subject_id": MATH, "date": "2026-09-14", "status": "present"}], {}, [MATH]
    )
    assert legacy[MATH] == {"conducted": 1, "present": 1}


def test_mark_stores_number_of_sessions_covered():
    two_sessions = [
        {**ENTRIES[0], "id": "e1", "start_time": "08:00", "end_time": "09:00"},
        {**ENTRIES[0], "id": "e2", "start_time": "11:20", "end_time": "12:20"},
    ]
    db = _FakeDB(_store())
    db.store["timetable_entries"] = two_sessions
    invalidate_semester_cache()
    with patch("app.routes.attendance.today_local", return_value=date(2026, 9, 14)):
        result = mark_record(
            AttendanceRecordCreate(subject_id=MATH, date=date(2026, 9, 14), status="present"),
            SimpleNamespace(state=SimpleNamespace()), USER, db,
        )
    assert result["data"]["session_count"] == 2


def test_blackout_title_ignores_non_blackout_events():
    from app.services.semester import blackout_title_for

    ctx = _ctx(events=[{
        "title": "Parents Meet", "date": date(2026, 9, 14),
        "category": "parents_meet", "notes": "",
    }])
    assert blackout_title_for(ctx, date(2026, 9, 14)) is None
