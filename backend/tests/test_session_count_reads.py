"""Regression: multi-session records must be READ with session_count.

The write path stores session_count=2 for a double-session day, but the
aggregation queries previously selected only (subject_id, status, date),
so every dashboard/forecast total silently undercounted.
"""

from types import SimpleNamespace

from app.services.semester import (
    load_attendance_totals,
    load_attendance_totals_and_today_status,
)

SID = "subj-java"


class _StrictTable:
    """Returns only the columns the caller selected (like PostgREST)."""

    def __init__(self, db, name):
        self._db = db
        self._name = name
        self._columns = None
        self._filters = {}

    def select(self, columns):
        self._columns = columns
        self._db.selected[self._name] = columns
        return self

    def eq(self, key, value):
        self._filters[key] = value
        return self

    def limit(self, *a, **kw):
        return self

    def execute(self):
        rows = self._db.store.get(self._name, [])
        rows = [r for r in rows if all(r.get(k) == v for k, v in self._filters.items())]
        if self._columns and self._columns != "*":
            cols = [c.strip() for c in self._columns.split(",")]
            rows = [{k: r.get(k) for k in cols if k in r} for r in rows]
        return SimpleNamespace(data=rows)


class _StrictDB:
    def __init__(self):
        self.selected = {}
        self.store = {
            "attendance_baselines": [],
            "attendance_records": [{
                "id": "r1", "user_id": "u1", "subject_id": SID,
                "date": "2026-09-15", "status": "present", "session_count": 2,
            }],
        }

    def table(self, name):
        return _StrictTable(self, name)


def test_load_attendance_totals_reads_session_count():
    db = _StrictDB()
    totals = load_attendance_totals(db, "u1", [SID])
    assert "session_count" in db.selected["attendance_records"]
    assert totals[SID] == {"present": 2, "conducted": 2}


def test_totals_and_today_status_reads_session_count():
    db = _StrictDB()
    totals, recorded = load_attendance_totals_and_today_status(db, "u1", [SID], "2026-09-15")
    assert "session_count" in db.selected["attendance_records"]
    assert totals[SID] == {"present": 2, "conducted": 2}
    assert recorded[SID] == "present"
