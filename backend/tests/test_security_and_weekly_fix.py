"""
NoBunk V2 — Regression tests for security cleanup + weekly timetable fix.

Tests added in this pass:
  1. Removed mutation routes return 404 (no POST/DELETE/PATCH on shared tables)
  2. Weekly timetable respects holidays, overrides, and blackout dates
     (tested via the engine directly, since the API endpoint is hardcoded
     to the current week)
  3. Weekly timetable API returns correct metadata fields

Usage:
    python -m pytest tests/test_security_and_weekly_fix.py -v
"""

from datetime import date, timedelta
from contextlib import ExitStack

from app.services import attendance as engine
from app.services.semester import SemesterContext


# ═══════════════════════════════════════════════════════════════
# FIXTURES (same as test_semester_engine.py — compact Section A)
# ═══════════════════════════════════════════════════════════════

SEM_START = date(2026, 9, 8)
SEM_END = date(2026, 12, 31)

ENTRIES = [
    {"section": "A", "batch": None, "day_of_week": 0, "subject_id": "math",
     "start_time": "10:20", "end_time": "11:20", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 0, "subject_id": "os",
     "start_time": "11:20", "end_time": "12:20", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": "A1", "day_of_week": 0, "subject_id": "pm_lab",
     "start_time": "08:00", "end_time": "10:00", "room": "Lab 101", "is_lab": True},
    {"section": "A", "batch": "A2", "day_of_week": 0, "subject_id": "dsa_lab",
     "start_time": "08:00", "end_time": "10:00", "room": "Lab 102", "is_lab": True},
    {"section": "A", "batch": "A3", "day_of_week": 0, "subject_id": "java_lab",
     "start_time": "08:00", "end_time": "10:00", "room": "Lab 103", "is_lab": True},
    {"section": "A", "batch": None, "day_of_week": 1, "subject_id": "os",
     "start_time": "08:00", "end_time": "09:00", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 1, "subject_id": "math",
     "start_time": "09:00", "end_time": "10:00", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 1, "subject_id": "ddco",
     "start_time": "11:20", "end_time": "12:20", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": "A2", "day_of_week": 1, "subject_id": "java_lab",
     "start_time": "14:00", "end_time": "16:00", "room": "Lab 102", "is_lab": True},
    {"section": "A", "batch": None, "day_of_week": 2, "subject_id": "math",
     "start_time": "08:00", "end_time": "09:00", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 2, "subject_id": "dsa",
     "start_time": "10:20", "end_time": "11:20", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 2, "subject_id": "ddco",
     "start_time": "11:20", "end_time": "12:20", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 3, "subject_id": "dsa",
     "start_time": "10:20", "end_time": "11:20", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": "A2", "day_of_week": 3, "subject_id": "pm_lab",
     "start_time": "08:00", "end_time": "10:00", "room": "Lab 102", "is_lab": True},
    {"section": "A", "batch": None, "day_of_week": 5, "subject_id": "math",
     "start_time": "08:00", "end_time": "09:00", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 5, "subject_id": "ddco",
     "start_time": "09:00", "end_time": "10:00", "room": "Room 301", "is_lab": False},
]

OVERRIDES = [
    {"override_date": date(2026, 9, 29), "override_type": "replace_day", "target_day_of_week": 5},
]

HOLIDAYS = [
    {"date": date(2026, 9, 14)},   # Monday — holiday for API weekly test
    {"date": date(2026, 10, 2)},   # Gandhi Jayanti (Friday)
]

EVENTS = [
    {"title": "IAT-1 (BE-I, III, V sem.)", "date": date(2026, 10, 27),
     "category": "iat", "notes": "End date: 2026-10-30"},
]

SUBJECTS = [
    {"id": "math", "name": "Math", "is_lab": False},
    {"id": "os", "name": "OS", "is_lab": False},
    {"id": "dsa", "name": "DSA", "is_lab": False},
    {"id": "ddco", "name": "DDCO", "is_lab": False},
    {"id": "dsa_lab", "name": "DSA Lab", "is_lab": True},
    {"id": "java_lab", "name": "Java Lab", "is_lab": True},
    {"id": "pm_lab", "name": "Project Management Lab", "is_lab": True},
]

BLACKOUTS = engine.expand_event_blackouts(EVENTS)

SUBJECT_MAP = {s["id"]: s["name"] for s in SUBJECTS}


def _resolve(day: date, batch: str = "A2") -> list:
    """Resolve schedule for a single date using the engine (same path as API)."""
    return engine.resolve_today_schedule(
        target_date=day,
        base_day_of_week=day.weekday(),
        entries=ENTRIES,
        holidays=HOLIDAYS,
        overrides=OVERRIDES,
        section="A",
        batch=batch,
        subject_map=SUBJECT_MAP,
        blackout_dates=BLACKOUTS,
    )


# ═══════════════════════════════════════════════════════════════
# API CLIENT (for tests that need the full HTTP stack)
# ═══════════════════════════════════════════════════════════════


class _MemTable:
    def __init__(self, rows):
        self._rows = rows
        self._filters: dict = {}

    def select(self, *args):
        return self

    def eq(self, key, value):
        self._filters[key] = value
        return self

    def order(self, *args, **kwargs):
        return self

    def execute(self):
        from types import SimpleNamespace
        matched = [dict(r) for r in self._rows
                   if all(r.get(k) == v for k, v in self._filters.items())]
        return SimpleNamespace(data=matched)


class _MemDB:
    def __init__(self, store):
        self.store = store

    def table(self, name):
        return _MemTable(self.store.get(name, []))


def _make_store():
    return {
        "users": [{"id": "user-1", "email": "u@x.y", "name": "U",
                    "section": "A", "batch": "A2", "attendance_target": 85,
                    "onboarded": True, "semester_id": "sem-1"}],
        "semester_config": [{"id": "sem-1", "start_date": "2026-09-08",
                              "end_date": "2026-12-31"}],
        "subjects": [{"id": s["id"], "name": s["name"], "is_lab": s["is_lab"],
                       "semester_id": "sem-1"} for s in SUBJECTS],
        "timetable_entries": [dict(e, semester_id="sem-1") for e in ENTRIES],
        "holidays": [{"date": h["date"].isoformat(), "semester_id": "sem-1"} for h in HOLIDAYS],
        "timetable_overrides": [
            {"override_date": o["override_date"].isoformat(),
             "override_type": o["override_type"],
             "target_day_of_week": o["target_day_of_week"],
             "semester_id": "sem-1"}
            for o in OVERRIDES
        ],
        "events": [{"title": e["title"], "date": e["date"].isoformat(),
                     "category": e["category"], "notes": e["notes"],
                     "semester_id": "sem-1"} for e in EVENTS],
        "phases": [],
        "attendance_baselines": [],
        "attendance_records": [],
    }


def _api_client(user_id: str = "user-1"):
    from fastapi.testclient import TestClient
    from app.core.auth import get_current_user_id
    from app.core.database import get_user_db
    from app.main import app
    from app.services.semester import invalidate_semester_cache
    from unittest.mock import patch

    invalidate_semester_cache()
    fake = _MemDB(_make_store())
    app.dependency_overrides[get_current_user_id] = lambda: user_id
    app.dependency_overrides[get_user_db] = lambda: fake

    route_modules = [
        "app.routes.overrides.get_db",
        "app.routes.events.get_db",
        "app.routes.holidays.get_db",
        "app.routes.subjects.get_db",
        "app.routes.phases.get_db",
        "app.routes.semesters.get_db",
        "app.routes.timetable.get_db",
        "app.routes.upcoming.get_db",
    ]

    stack = ExitStack()
    for mod_path in route_modules:
        stack.enter_context(patch(mod_path, return_value=fake))

    try:
        yield TestClient(app)
    finally:
        stack.close()
        invalidate_semester_cache()
        app.dependency_overrides.clear()


def _client():
    gen = _api_client()
    client = next(gen)
    return client, gen


# ═══════════════════════════════════════════════════════════════
# 1. REMOVED MUTATION ROUTES → 404
# ═══════════════════════════════════════════════════════════════


def test_post_overrides_returns_404():
    client, gen = _client()
    try:
        resp = client.post("/api/overrides", json={
            "semester_id": "sem-1", "override_date": "2026-10-01",
            "override_type": "replace_day", "target_day_of_week": 5,
        })
        assert resp.status_code == 404, f"Expected 404, got {resp.status_code}"
        print("  OK  POST /api/overrides → 404 (removed)")
    finally:
        try: next(gen)
        except StopIteration: pass


def test_delete_override_returns_404():
    client, gen = _client()
    try:
        resp = client.delete("/api/overrides/some-id")
        assert resp.status_code == 404, f"Expected 404, got {resp.status_code}"
        print("  OK  DELETE /api/overrides/{id} → 404 (removed)")
    finally:
        try: next(gen)
        except StopIteration: pass


def test_post_events_returns_404():
    client, gen = _client()
    try:
        resp = client.post("/api/events", json={
            "semester_id": "sem-1", "title": "Test",
            "date": "2026-10-01", "category": "general",
        })
        assert resp.status_code == 404, f"Expected 404, got {resp.status_code}"
        print("  OK  POST /api/events → 404 (removed)")
    finally:
        try: next(gen)
        except StopIteration: pass


def test_delete_event_returns_404():
    client, gen = _client()
    try:
        resp = client.delete("/api/events/some-id")
        assert resp.status_code == 404, f"Expected 404, got {resp.status_code}"
        print("  OK  DELETE /api/events/{id} → 404 (removed)")
    finally:
        try: next(gen)
        except StopIteration: pass


def test_post_holidays_returns_404():
    client, gen = _client()
    try:
        resp = client.post("/api/holidays", json={
            "semester_id": "sem-1", "date": "2026-10-01", "name": "Test",
        })
        assert resp.status_code == 404, f"Expected 404, got {resp.status_code}"
        print("  OK  POST /api/holidays → 404 (removed)")
    finally:
        try: next(gen)
        except StopIteration: pass


def test_delete_holiday_returns_404():
    client, gen = _client()
    try:
        resp = client.delete("/api/holidays/some-id")
        assert resp.status_code == 404, f"Expected 404, got {resp.status_code}"
        print("  OK  DELETE /api/holidays/{id} → 404 (removed)")
    finally:
        try: next(gen)
        except StopIteration: pass


def test_post_subjects_returns_404():
    client, gen = _client()
    try:
        resp = client.post("/api/subjects", json={
            "semester_id": "sem-1", "name": "Test", "is_lab": False,
        })
        assert resp.status_code == 404, f"Expected 404, got {resp.status_code}"
        print("  OK  POST /api/subjects → 404 (removed)")
    finally:
        try: next(gen)
        except StopIteration: pass


def test_delete_subject_returns_404():
    client, gen = _client()
    try:
        resp = client.delete("/api/subjects/some-id")
        assert resp.status_code == 404, f"Expected 404, got {resp.status_code}"
        print("  OK  DELETE /api/subjects/{id} → 404 (removed)")
    finally:
        try: next(gen)
        except StopIteration: pass


def test_post_semesters_returns_404():
    client, gen = _client()
    try:
        resp = client.post("/api/semesters", json={
            "name": "Test", "start_date": "2026-09-01", "end_date": "2026-12-31",
        })
        assert resp.status_code in (404, 405), f"Expected 404 or 405, got {resp.status_code}"
        print("  OK  POST /api/semesters → 405 (removed)")
    finally:
        try: next(gen)
        except StopIteration: pass


def test_post_phases_returns_404():
    client, gen = _client()
    try:
        resp = client.post("/api/phases", json={
            "semester_id": "sem-1", "name": "Test",
            "start_date": "2026-09-01", "end_date": "2026-12-31", "target_pct": 85,
        })
        assert resp.status_code == 404, f"Expected 404, got {resp.status_code}"
        print("  OK  POST /api/phases → 404 (removed)")
    finally:
        try: next(gen)
        except StopIteration: pass


def test_patch_phase_returns_404():
    client, gen = _client()
    try:
        resp = client.patch("/api/phases/some-id", json={"name": "Updated"})
        assert resp.status_code == 404, f"Expected 404, got {resp.status_code}"
        print("  OK  PATCH /api/phases/{id} → 404 (removed)")
    finally:
        try: next(gen)
        except StopIteration: pass


def test_delete_phase_returns_404():
    client, gen = _client()
    try:
        resp = client.delete("/api/phases/some-id")
        assert resp.status_code == 404, f"Expected 404, got {resp.status_code}"
        print("  OK  DELETE /api/phases/{id} → 404 (removed)")
    finally:
        try: next(gen)
        except StopIteration: pass


def test_post_timetable_returns_404():
    client, gen = _client()
    try:
        resp = client.post("/api/timetable", json={
            "semester_id": "sem-1", "section": "A", "day_of_week": 0,
            "subject_id": "math", "start_time": "10:00", "end_time": "11:00",
        })
        assert resp.status_code == 404, f"Expected 404, got {resp.status_code}"
        print("  OK  POST /api/timetable → 404 (removed)")
    finally:
        try: next(gen)
        except StopIteration: pass


def test_post_timetable_bulk_returns_404():
    client, gen = _client()
    try:
        resp = client.post("/api/timetable/bulk", json={"entries": []})
        assert resp.status_code == 404, f"Expected 404, got {resp.status_code}"
        print("  OK  POST /api/timetable/bulk → 404 (removed)")
    finally:
        try: next(gen)
        except StopIteration: pass


def test_delete_timetable_entry_returns_404():
    client, gen = _client()
    try:
        resp = client.delete("/api/timetable/some-id")
        assert resp.status_code == 404, f"Expected 404, got {resp.status_code}"
        print("  OK  DELETE /api/timetable/{id} → 404 (removed)")
    finally:
        try: next(gen)
        except StopIteration: pass


# ═══════════════════════════════════════════════════════════════
# 2. READ ENDPOINTS STILL WORK (regression guard)
# ═══════════════════════════════════════════════════════════════


def test_get_overrides_still_works():
    client, gen = _client()
    try:
        resp = client.get("/api/overrides/semester/sem-1")
        assert resp.status_code == 200, f"Expected 200, got {resp.status_code}"
        assert "overrides" in resp.json()
        print("  OK  GET /api/overrides/semester/{id} still works")
    finally:
        try: next(gen)
        except StopIteration: pass


def test_get_events_still_works():
    client, gen = _client()
    try:
        resp = client.get("/api/events/semester/sem-1")
        assert resp.status_code == 200, f"Expected 200, got {resp.status_code}"
        assert "events" in resp.json()
        print("  OK  GET /api/events/semester/{id} still works")
    finally:
        try: next(gen)
        except StopIteration: pass


def test_get_holidays_still_works():
    client, gen = _client()
    try:
        resp = client.get("/api/holidays/semester/sem-1")
        assert resp.status_code == 200, f"Expected 200, got {resp.status_code}"
        assert "holidays" in resp.json()
        print("  OK  GET /api/holidays/semester/{id} still works")
    finally:
        try: next(gen)
        except StopIteration: pass


def test_get_subjects_still_works():
    client, gen = _client()
    try:
        resp = client.get("/api/subjects/semester/sem-1")
        assert resp.status_code == 200, f"Expected 200, got {resp.status_code}"
        assert "subjects" in resp.json()
        print("  OK  GET /api/subjects/semester/{id} still works")
    finally:
        try: next(gen)
        except StopIteration: pass


def test_get_semesters_still_works():
    client, gen = _client()
    try:
        resp = client.get("/api/semesters")
        assert resp.status_code == 200, f"Expected 200, got {resp.status_code}"
        assert "semesters" in resp.json()
        print("  OK  GET /api/semesters still works")
    finally:
        try: next(gen)
        except StopIteration: pass


def test_get_phases_still_works():
    client, gen = _client()
    try:
        resp = client.get("/api/phases/semester/sem-1")
        assert resp.status_code == 200, f"Expected 200, got {resp.status_code}"
        assert "phases" in resp.json()
        print("  OK  GET /api/phases/semester/{id} still works")
    finally:
        try: next(gen)
        except StopIteration: pass


def test_get_timetable_week_still_works():
    client, gen = _client()
    try:
        resp = client.get("/api/timetable/week")
        assert resp.status_code == 200, f"Expected 200, got {resp.status_code}"
        body = resp.json()
        assert "days" in body
        assert len(body["days"]) == 7
        print("  OK  GET /api/timetable/week still works")
    finally:
        try: next(gen)
        except StopIteration: pass


def test_get_timetable_week_has_metadata():
    """Weekly response includes is_holiday and is_override for every day."""
    client, gen = _client()
    try:
        resp = client.get("/api/timetable/week")
        assert resp.status_code == 200, resp.text
        for day in resp.json()["days"]:
            assert "is_holiday" in day, f"Day {day['day_of_week']} missing is_holiday"
            assert "is_override" in day, f"Day {day['day_of_week']} missing is_override"
        print("  OK  Weekly timetable: all 7 days include is_holiday + is_override metadata")
    finally:
        try: next(gen)
        except StopIteration: pass


# ═══════════════════════════════════════════════════════════════
# 3. WEEKLY TIMETABLE FIX — ENGINE-LEVEL TESTS
#    (The API endpoint is hardcoded to the current week, so we test
#     the engine directly with known fixture dates.)
# ═══════════════════════════════════════════════════════════════


def test_engine_holiday_no_classes():
    """Holiday date → no sessions."""
    sessions = _resolve(date(2026, 10, 2))  # Gandhi Jayanti
    assert sessions == [], f"Holiday should produce no classes, got {sessions}"
    assert engine.is_holiday(date(2026, 10, 2), HOLIDAYS) is True
    print("  OK  Engine: holiday (Gandhi Jayanti) → no classes")


def test_engine_override_replaces_day():
    """Override date runs the replaced day's timetable."""
    # 2026-09-29 Tue → Saturday timetable (Math, DDCO)
    sessions = _resolve(date(2026, 9, 29))
    names = {s["subject_id"] for s in sessions}
    assert names == {"math", "ddco"}, f"Override Tue→Sat should give Math+DDCO, got {names}"
    effective = engine.effective_day_of_week(date(2026, 9, 29), 1, OVERRIDES)
    assert effective == 5, f"Effective dow should be 5 (Sat), got {effective}"
    print("  OK  Engine: override (Tue 29 Sep → Sat timetable) resolved correctly")


def test_engine_override_off_day_no_classes():
    """'off' override type → no classes."""
    off_overrides = [{"override_date": date(2026, 10, 1), "override_type": "off", "target_day_of_week": None}]
    sessions = engine.resolve_today_schedule(
        target_date=date(2026, 10, 1),
        base_day_of_week=2,  # Wednesday
        entries=ENTRIES,
        holidays=HOLIDAYS,
        overrides=off_overrides,
        section="A",
        batch="A2",
        subject_map=SUBJECT_MAP,
        blackout_dates=BLACKOUTS,
    )
    assert sessions == [], f"Off override should produce no classes, got {sessions}"
    print("  OK  Engine: off override → no classes")


def test_engine_blackout_no_classes():
    """Blackout date (IAT) → no normal attendance classes."""
    sessions = _resolve(date(2026, 10, 27))  # IAT-1
    assert sessions == [], f"Blackout should produce no classes, got {sessions}"
    print("  OK  Engine: blackout (IAT) → no classes")


def test_engine_normal_day_has_classes():
    """Plain weekday (no holiday/override/blackout) has expected classes."""
    # 2026-09-21 Monday — no holiday, no override, no blackout
    sessions = _resolve(date(2026, 9, 21))
    names = {s["subject_id"] for s in sessions}
    assert "math" in names, f"Monday should have math, got {names}"
    assert "os" in names, f"Monday should have os, got {names}"
    assert "dsa_lab" in names, f"A2 Monday should have dsa_lab, got {names}"
    print("  OK  Engine: normal Monday → Math + OS + DSA Lab")


def test_engine_sunday_no_entries():
    """Sunday has no timetable entries → no classes."""
    sessions = _resolve(date(2026, 9, 20))  # Sunday
    assert sessions == [], f"Sunday should have no classes, got {sessions}"
    print("  OK  Engine: Sunday → no classes")


def test_engine_override_and_holiday_independent():
    """Override resolves even when holidays are in the data."""
    # 2026-09-29 is NOT a holiday, it's an override. Both should work independently.
    assert engine.is_holiday(date(2026, 9, 29), HOLIDAYS) is False
    effective = engine.effective_day_of_week(date(2026, 9, 29), 1, OVERRIDES)
    assert effective == 5, "Override should resolve to Saturday"
    sessions = _resolve(date(2026, 9, 29))
    names = {s["subject_id"] for s in sessions}
    assert names == {"math", "ddco"}, f"Override should give Sat classes, got {names}"
    print("  OK  Engine: override + holidays are independent")


def test_engine_batch_isolation():
    """A1 and A2 see different labs on the same day."""
    a1 = _resolve(date(2026, 9, 21), batch="A1")
    a2 = _resolve(date(2026, 9, 21), batch="A2")
    a1_labs = {s["subject_id"] for s in a1 if s.get("is_lab")}
    a2_labs = {s["subject_id"] for s in a2 if s.get("is_lab")}
    assert a1_labs == {"pm_lab"}, f"A1 should see pm_lab, got {a1_labs}"
    assert a2_labs == {"dsa_lab"}, f"A2 should see dsa_lab, got {a2_labs}"
    print("  OK  Engine: A1 gets PM Lab, A2 gets DSA Lab on Monday")


# ═══════════════════════════════════════════════════════════════
# 4. WEEKLY FIX VERIFICATION — API TEST
#    Verify the fix works through the API for the current week.
#    Today is 2026-09-19 (Sat), so the current week is Sep 14–20.
#    Monday Sep 14 is in HOLIDAYS, so with the fix it should show
#    no classes. Before the fix (holidays=[]), it would show classes.
# ═══════════════════════════════════════════════════════════════


def test_api_weekly_holiday_in_current_week():
    """API weekly endpoint: holiday in the current week shows no classes.

    The /week endpoint uses date.today() to determine the current week.
    We mock date.today() to 2026-09-19 (Saturday) so the week is Sep 14-20,
    which includes the Sep 14 holiday.
    """
    from unittest.mock import patch

    client, gen = _client()
    try:
        with patch("app.routes.timetable._date") as mock_date:
            mock_date.today.return_value = date(2026, 9, 19)
            mock_date.side_effect = lambda *args, **kw: date(*args, **kw)

            resp = client.get("/api/timetable/week")
            assert resp.status_code == 200, resp.text
            days = resp.json()["days"]
            # Monday (dow=0) is Sep 14 — a holiday in HOLIDAYS.
            monday = next(d for d in days if d["day_of_week"] == 0)
            assert monday["is_holiday"] is True, \
                f"Monday Sep 14 should be holiday, got is_holiday={monday['is_holiday']}"
            assert monday["classes"] == [], \
                f"Holiday Monday should have no classes, got {len(monday['classes'])} classes"
            print("  OK  API weekly: Monday (holiday) shows no classes + is_holiday=True")
    finally:
        try: next(gen)
        except StopIteration: pass


def test_api_weekly_normal_day_has_classes():
    """API weekly endpoint: non-holiday weekday has classes.

    Mock date.today() to 2026-09-19 (Saturday) so the week is Sep 14-20.
    Tuesday (dow=1) is Sep 15 — not a holiday.
    """
    from unittest.mock import patch

    client, gen = _client()
    try:
        with patch("app.routes.timetable._date") as mock_date:
            mock_date.today.return_value = date(2026, 9, 19)
            mock_date.side_effect = lambda *args, **kw: date(*args, **kw)

            resp = client.get("/api/timetable/week")
            assert resp.status_code == 200, resp.text
            days = resp.json()["days"]
            # Tuesday (dow=1) is Sep 15 — not a holiday.
            tuesday = next(d for d in days if d["day_of_week"] == 1)
            assert tuesday["is_holiday"] is False
            assert tuesday["is_override"] is False
            assert len(tuesday["classes"]) > 0, "Normal Tuesday should have classes"
            names = {c["subject_name"] for c in tuesday["classes"]}
            assert "Math" in names or "OS" in names, f"Tuesday should have Math/OS, got {names}"
            print("  OK  API weekly: normal Tuesday has classes")
    finally:
        try: next(gen)
        except StopIteration: pass


def test_api_weekly_sunday_empty():
    """API weekly endpoint: Sunday always has no classes.

    Mock date.today() to 2026-09-19 (Saturday) so the week is Sep 14-20.
    Sunday (dow=6) is Sep 20.
    """
    from unittest.mock import patch

    client, gen = _client()
    try:
        with patch("app.routes.timetable._date") as mock_date:
            mock_date.today.return_value = date(2026, 9, 19)
            mock_date.side_effect = lambda *args, **kw: date(*args, **kw)

            resp = client.get("/api/timetable/week")
            assert resp.status_code == 200, resp.text
            sunday = next(d for d in resp.json()["days"] if d["day_of_week"] == 6)
            assert sunday["classes"] == []
            assert sunday["is_holiday"] is False
            print("  OK  API weekly: Sunday empty")
    finally:
        try: next(gen)
        except StopIteration: pass


# ═══════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════


def main():
    print("=" * 60)
    print("NoBunk V2 — Security Cleanup + Weekly Timetable Fix Tests")
    print("=" * 60)

    import pytest
    exit_code = pytest.main([__file__, "-v"])
    return exit_code


if __name__ == "__main__":
    main()
