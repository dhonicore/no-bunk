"""
NoBunk V2 — Semester Schedule Engine + Forecast Tests.

Covers the product contract for the ONE authoritative engine
(app/services/attendance.py, bridged via app/services/semester.py):

  Math (pure, no AI, exact Fraction decisions):
   1. 18/20 @85 → bunk once is safe
   2. 18/20 → second consecutive bunk is unsafe
   3. 16/20 @85 → recovery is exactly 7
   4. 0/0 → no-data state, NOT danger
   6. Overall 18/20 + 8/10 = 26/30 (never average-of-percentages)
   7. Semester forecast: max future absences, exact

  Schedule (generated sessions, never weekday approximation):
   5.  2-hour lab = exactly ONE attendance session
   8.  Holidays generate no classes
   9.  06.10.2026 Tue → Wednesday timetable
   10. 29.09.2026 Tue → Saturday timetable
   11. 19.11.2026 Thu → Tuesday timetable
   12. 30.11.2026 Mon → Tuesday timetable
   13. IAT weeks → no normal attendance classes
   14. 09.12.2026 exhibition → no attendance classes
   15. Lab batches A1/A2/A3 resolve to the correct lab
   16. Remaining counts come from the generated schedule

All tests are offline (no DB). Fixtures mirror the real seed data
(migrations/002_dev_seed.sql + 003_timetable_seed.sql): the same
override dates, the same lab rotation, the same IAT/exhibition events.

Usage:
    python -m pytest tests/test_semester_engine.py -v
"""

import math
from datetime import date
from types import SimpleNamespace

import httpx

from app.core.errors import DependencyUnavailable
from app.services import attendance as engine
from app.services.semester import SemesterContext


# ═══════════════════════════════════════════════════════════════
# FIXTURES (mirror the real seed)
# ═══════════════════════════════════════════════════════════════

SEM_START = date(2026, 9, 8)
SEM_END = date(2026, 12, 31)

# Compact Section A timetable mirroring the seed's structure/times.
# subject ids: readable stand-ins for the real UUIDs.
ENTRIES = [
    # MONDAY (dow=0): Math, OS + lab rotation 08:00-10:00 (ONE row each)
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
    # TUESDAY (dow=1): OS, Math, DDCO + lab rotation 14:00-16:00
    {"section": "A", "batch": None, "day_of_week": 1, "subject_id": "os",
     "start_time": "08:00", "end_time": "09:00", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 1, "subject_id": "math",
     "start_time": "09:00", "end_time": "10:00", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 1, "subject_id": "ddco",
     "start_time": "11:20", "end_time": "12:20", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": "A1", "day_of_week": 1, "subject_id": "dsa_lab",
     "start_time": "14:00", "end_time": "16:00", "room": "Lab 101", "is_lab": True},
    {"section": "A", "batch": "A2", "day_of_week": 1, "subject_id": "java_lab",
     "start_time": "14:00", "end_time": "16:00", "room": "Lab 102", "is_lab": True},
    {"section": "A", "batch": "A3", "day_of_week": 1, "subject_id": "pm_lab",
     "start_time": "14:00", "end_time": "16:00", "room": "Lab 103", "is_lab": True},
    # WEDNESDAY (dow=2): Math, DSA, DDCO
    {"section": "A", "batch": None, "day_of_week": 2, "subject_id": "math",
     "start_time": "08:00", "end_time": "09:00", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 2, "subject_id": "dsa",
     "start_time": "10:20", "end_time": "11:20", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 2, "subject_id": "ddco",
     "start_time": "11:20", "end_time": "12:20", "room": "Room 301", "is_lab": False},
    # THURSDAY (dow=3): DSA + lab rotation 08:00-10:00
    {"section": "A", "batch": None, "day_of_week": 3, "subject_id": "dsa",
     "start_time": "10:20", "end_time": "11:20", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": "A1", "day_of_week": 3, "subject_id": "java_lab",
     "start_time": "08:00", "end_time": "10:00", "room": "Lab 101", "is_lab": True},
    {"section": "A", "batch": "A2", "day_of_week": 3, "subject_id": "pm_lab",
     "start_time": "08:00", "end_time": "10:00", "room": "Lab 102", "is_lab": True},
    {"section": "A", "batch": "A3", "day_of_week": 3, "subject_id": "dsa_lab",
     "start_time": "08:00", "end_time": "10:00", "room": "Lab 103", "is_lab": True},
    # SATURDAY (dow=5): Math, DDCO (Events/Project already excluded in seed)
    {"section": "A", "batch": None, "day_of_week": 5, "subject_id": "math",
     "start_time": "08:00", "end_time": "09:00", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 5, "subject_id": "ddco",
     "start_time": "09:00", "end_time": "10:00", "room": "Room 301", "is_lab": False},
]

# Real override dates from 003_timetable_seed.sql.
OVERRIDES = [
    {"override_date": date(2026, 9, 29), "override_type": "replace_day", "target_day_of_week": 5},
    {"override_date": date(2026, 10, 6), "override_type": "replace_day", "target_day_of_week": 2},
    {"override_date": date(2026, 10, 19), "override_type": "replace_day", "target_day_of_week": 5},
    {"override_date": date(2026, 10, 22), "override_type": "replace_day", "target_day_of_week": 5},
    {"override_date": date(2026, 11, 19), "override_type": "replace_day", "target_day_of_week": 1},
    {"override_date": date(2026, 11, 30), "override_type": "replace_day", "target_day_of_week": 1},
    {"override_date": date(2026, 12, 9), "override_type": "replace_day", "target_day_of_week": 5},
]

HOLIDAYS = [
    {"date": date(2026, 9, 14)},   # Varasiddhi Vinayaka Chaturthi (Monday)
    {"date": date(2026, 10, 2)},   # Gandhi Jayanti (Friday)
    {"date": date(2026, 10, 3)},   # Holiday (Saturday)
]

# Real ISE events from 002_dev_seed.sql.
EVENTS = [
    {"title": "3rd Sem. Orientation – ISE Dept.", "date": date(2026, 9, 18),
     "category": "orientation", "notes": ""},
    {"title": "Parents Meet (3rd & 5th Sem.)", "date": date(2026, 9, 26),
     "category": "parents_meet", "notes": ""},
    {"title": "IAT-1 (BE-I, III, V sem.)", "date": date(2026, 10, 27),
     "category": "iat", "notes": "End date: 2026-10-30"},
    {"title": "IAT-2 (BE-I, III, V sem.)", "date": date(2026, 12, 21),
     "category": "iat", "notes": "End date: 2026-12-24"},
    {"title": "CX Test (BE-I, III, V Sem.)", "date": date(2026, 12, 26),
     "category": "exam", "notes": ""},
    {"title": "Dept. Level Mini Project Exhibition – III Sem", "date": date(2026, 12, 9),
     "category": "exhibition", "notes": ""},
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


def make_ctx() -> SemesterContext:
    return SemesterContext(
        semester_id="test-sem",
        start_date=SEM_START,
        end_date=SEM_END,
        entries=ENTRIES,
        holidays=HOLIDAYS,
        overrides=OVERRIDES,
        events=EVENTS,
        blackout_dates=BLACKOUTS,
        subjects=SUBJECTS,
        subject_map={s["id"]: s["name"] for s in SUBJECTS},
    )


def day_sessions(day: date, batch: str = "A2") -> list:
    """Sessions for one date via the engine (same path as the API)."""
    return engine.resolve_today_schedule(
        target_date=day,
        base_day_of_week=day.weekday(),
        entries=ENTRIES,
        holidays=HOLIDAYS,
        overrides=OVERRIDES,
        section="A",
        batch=batch,
        subject_map={s["id"]: s["name"] for s in SUBJECTS},
        blackout_dates=BLACKOUTS,
    )


# ═══════════════════════════════════════════════════════════════
# 1–4. NEXT-CLASS + RECOVERY + NO-DATA MATH
# ═══════════════════════════════════════════════════════════════


def test_1_bunk_once_safe_18_20():
    """18/20 @85: skipping once → 18/21 = 85.71% >= 85% → safe."""
    v = engine.can_bunk_next(18, 20, 85)
    assert v["has_data"] is True
    assert v["after_skip_percentage"] == 85.7
    assert v["can_bunk_today"] is True
    assert 18 / 21 * 100 >= 85
    print("  OK  1: 18/20 bunk once → 18/21 = 85.7% safe")


def test_2_second_consecutive_bunk_unsafe():
    """After one bunk (18/21), bunking again → 18/22 = 81.8% < 85%."""
    v = engine.can_bunk_next(18, 21, 85)
    assert v["after_skip_percentage"] == 81.8
    assert v["can_bunk_today"] is False
    assert 18 / 22 * 100 < 85
    print("  OK  2: 18/21 second bunk → 18/22 = 81.8% unsafe")


def test_3_recovery_16_20_is_7():
    """16/20 @85: 6 attends reach 22/26 = 84.6% (not enough), 7 reach 23/27."""
    assert engine.recovery_needed(16, 20, 85) == 7
    assert (16 + 6) / (20 + 6) * 100 < 85
    assert (16 + 7) / (20 + 7) * 100 >= 85
    print("  OK  3: 16/20 recovery = 7 consecutive attends")


def test_4_zero_zero_is_no_data_not_danger():
    """0/0: no-data verdict + forecast, never danger, never NaN."""
    v = engine.can_bunk_next(0, 0, 85)
    assert v["has_data"] is False
    assert v["can_bunk_today"] is False
    assert "No attendance" in v["reason"]

    fc = engine.semester_forecast(0, 0, 0, 85)
    assert fc["has_data"] is False
    assert fc["remaining_classes"] == 0
    assert fc["max_future_absences"] == 0
    assert not math.isnan(fc["best_final_percentage"])

    s = engine.subject_attendance(0, 0, 0, 0, 85)
    assert s["status"] != "danger"
    print("  OK  4: 0/0 is no-data, not danger")


# ═══════════════════════════════════════════════════════════════
# 5. LAB = ONE SESSION
# ═══════════════════════════════════════════════════════════════


def test_5_two_hour_lab_is_one_session():
    """Mon 08:00-10:00 single lab row resolves to exactly one session."""
    sessions = day_sessions(date(2026, 9, 21), batch="A2")  # a plain Monday
    labs = [s for s in sessions if s["subject_id"] == "dsa_lab"]
    assert len(labs) == 1, f"expected 1 lab session, got {len(labs)}"
    assert labs[0]["start_time"] == "08:00" and labs[0]["end_time"] == "10:00"

    counts = engine.count_sessions_by_subject(sessions)
    assert counts.get("dsa_lab", 0) == 1
    print("  OK  5: 2-hour lab block = exactly 1 attendance session")


# ═══════════════════════════════════════════════════════════════
# 6–7. OVERALL + FORECAST MATH
# ═══════════════════════════════════════════════════════════════


def test_6_overall_is_ratio_of_sums():
    """18/20 + 8/10 → 26/30 = 86.7%, NOT avg(90%, 80%) = 85%."""
    o = engine.overall_attendance([
        {"total_present": 18, "total_conducted": 20, "can_bunk": 1, "status": "borderline"},
        {"total_present": 8, "total_conducted": 10, "can_bunk": 0, "status": "danger"},
    ])
    assert o["total_present"] == 26
    assert o["total_conducted"] == 30
    assert o["overall_percentage"] == 86.7
    assert o["overall_percentage"] != 85.0

    of = engine.overall_forecast(26, 30, 10, 85)
    assert of["overall_percentage"] == 86.7
    assert of["total_remaining"] == 10
    # best = 36/40 = 90.0, worst = 26/40 = 65.0
    assert of["best_final_percentage"] == 90.0
    assert of["worst_final_percentage"] == 65.0
    print("  OK  6: overall 26/30 = 86.7% (sums, not average)")


def test_7_semester_forecast_exact():
    """P=18 C=20 R=30 T=85: budget=floor(48-42.5)=5, required=ceil(24.5)=25."""
    fc = engine.semester_forecast(18, 20, 30, 85)
    assert fc["remaining_classes"] == 30
    assert fc["max_future_absences"] == 5
    assert fc["required_remaining_attendance"] == 25
    assert fc["attainable"] is True
    assert fc["best_final_percentage"] == 96.0    # 48/50
    assert fc["worst_final_percentage"] == 36.0   # 18/50
    assert fc["final_percentage_if_using_budget"] == 86.0  # 43/50

    # Prove minimality both ways against the final fractions.
    assert (18 + 30 - 5) / (20 + 30) * 100 >= 85, "missing 5 must stay >= target"
    assert (18 + 30 - 6) / (20 + 30) * 100 < 85, "missing 6 must drop below target"
    print("  OK  7: forecast budget=5 required=25 best=96.0 worst=36.0")


def test_7b_forecast_unattainable_and_clamped():
    """Deep deficit: budget clamps to 0, required exceeds R → unattainable."""
    fc = engine.semester_forecast(0, 20, 5, 85)
    assert fc["max_future_absences"] == 0
    assert fc["required_remaining_attendance"] == 22  # ceil(21.25) — more than R=5
    assert fc["attainable"] is False
    assert fc["best_final_percentage"] == 20.0  # 5/25 even perfect is not enough

    # Strong buffer case: 20/20 + 5 remaining → budget 3
    # (22/25 = 88% ok, 21/25 = 84% not), nothing required.
    fc2 = engine.semester_forecast(20, 20, 5, 85)
    assert fc2["max_future_absences"] == 3
    assert fc2["required_remaining_attendance"] == 2  # 22/25 ok, 21/25 not
    assert fc2["attainable"] is True
    print("  OK  7b: forecast clamps + unattainable flag correct")


# ═══════════════════════════════════════════════════════════════
# 8–12. HOLIDAYS + DATE OVERRIDES
# ═══════════════════════════════════════════════════════════════


def test_8_holidays_generate_no_classes():
    """02.10.2026 (Fri, Gandhi Jayanti) and 14.09.2026 (Mon) → no sessions."""
    assert day_sessions(date(2026, 10, 2)) == []
    assert day_sessions(date(2026, 9, 14)) == []
    print("  OK  8: holidays generate no classes")


def test_9_oct6_tuesday_uses_wednesday_timetable():
    """06.10.2026 (Tue) → Wed timetable: Math, DSA, DDCO. No OS, no lab."""
    names = {s["subject_id"] for s in day_sessions(date(2026, 10, 6))}
    assert names == {"math", "dsa", "ddco"}, names
    print("  OK  9: 06.10 Tue runs Wednesday timetable")


def test_10_sep29_tuesday_uses_saturday_timetable():
    """29.09.2026 (Tue) → Sat timetable: Math + DDCO only."""
    names = {s["subject_id"] for s in day_sessions(date(2026, 9, 29))}
    assert names == {"math", "ddco"}, names
    print("  OK  10: 29.09 Tue runs Saturday timetable")


def test_11_nov19_thursday_uses_tuesday_timetable():
    """19.11.2026 (Thu) → Tue timetable incl. batch-correct lab."""
    names = {s["subject_id"] for s in day_sessions(date(2026, 11, 19), batch="A1")}
    assert names == {"os", "math", "ddco", "dsa_lab"}, names
    print("  OK  11: 19.11 Thu runs Tuesday timetable (A1 → DSA Lab)")


def test_12_nov30_monday_uses_tuesday_timetable():
    """30.11.2026 (Mon) → Tue timetable."""
    names = {s["subject_id"] for s in day_sessions(date(2026, 11, 30), batch="A2")}
    assert names == {"os", "math", "ddco", "java_lab"}, names
    print("  OK  12: 30.11 Mon runs Tuesday timetable (A2 → JAVA Lab)")


# ═══════════════════════════════════════════════════════════════
# 13–14. EXAM / EVENT BLACKOUTS
# ═══════════════════════════════════════════════════════════════


def test_13_iat_weeks_generate_no_classes():
    """IAT-1 (27–30 Oct) and IAT-2 (21–24 Dec): no normal sessions."""
    for day in (date(2026, 10, 27), date(2026, 10, 28), date(2026, 10, 29),
                date(2026, 10, 30), date(2026, 12, 21), date(2026, 12, 22),
                date(2026, 12, 23), date(2026, 12, 24)):
        assert day_sessions(day) == [], f"IAT date {day} must have no classes"
    # CX Test day is also blacked out.
    assert day_sessions(date(2026, 12, 26)) == []
    # Orientation day is informational only — not a blackout.
    # Note: returns [] here because the test fixture has no Fri (dow=4)
    # entries. The real seed DOES have Friday entries, so Sept 18 will
    # have normal classes in production. The blackout derivation test
    # (below) confirms Sept 18 is not in BLACKOUTS.
    assert day_sessions(date(2026, 9, 18)) == []
    print("  OK  13: IAT weeks + CX test → no classes; orientation not blacked out")


def test_13b_parents_meet_does_not_blackout():
    """26.09.2026 Parents Meet is informational only — Saturday runs."""
    names = {s["subject_id"] for s in day_sessions(date(2026, 9, 26))}
    assert names == {"math", "ddco"}, names
    print("  OK  13b: parents meet does not suppress classes")


def test_14_exhibition_generates_no_classes():
    """09.12.2026: exhibition blackout wins over the SAT-timetable override."""
    assert day_sessions(date(2026, 12, 9)) == []
    print("  OK  14: 09.12 exhibition → no attendance classes")


# ═══════════════════════════════════════════════════════════════
# 15. LAB BATCH RESOLUTION
# ═══════════════════════════════════════════════════════════════


def test_15_lab_batches_resolve_correctly():
    """Rotation: Mon A1=PM/A2=DSA/A3=Java; Tue A1=DSA/A2=Java/A3=PM;
    Thu A1=Java/A2=PM/A3=DSA."""
    mon = date(2026, 9, 21)   # plain Monday
    tue = date(2026, 9, 22)   # plain Tuesday
    thu = date(2026, 9, 24)   # plain Thursday

    def lab(day, batch):
        labs = [s for s in day_sessions(day, batch=batch) if s["is_lab"]]
        assert len(labs) == 1, f"{day} {batch}: expected 1 lab, got {len(labs)}"
        return labs[0]["subject_id"]

    assert lab(mon, "A1") == "pm_lab"
    assert lab(mon, "A2") == "dsa_lab"
    assert lab(mon, "A3") == "java_lab"
    assert lab(tue, "A1") == "dsa_lab"
    assert lab(tue, "A2") == "java_lab"
    assert lab(tue, "A3") == "pm_lab"
    assert lab(thu, "A1") == "java_lab"
    assert lab(thu, "A2") == "pm_lab"
    assert lab(thu, "A3") == "dsa_lab"
    print("  OK  15: A1/A2/A3 receive the correct lab at every rotation slot")


# ═══════════════════════════════════════════════════════════════
# 16. REMAINING COUNTS FROM THE GENERATED SCHEDULE
# ═══════════════════════════════════════════════════════════════


def test_16_remaining_counts_come_from_schedule():
    """Week of 28 Sep – 4 Oct: overrides + holidays change the counts a
    naive weekday-frequency estimate cannot see."""
    ctx = make_ctx()

    # Engine remaining AFTER 2026-09-27 through 2026-10-04.
    sessions = [
        s for s in ctx.sessions_between(date(2026, 9, 28), date(2026, 10, 4), "A", "A2")
    ]
    math_dates = sorted(s["date"] for s in sessions if s["subject_id"] == "math")
    # 28th Mon=Math, 29th Tue→SAT=Math, 30th Wed=Math, 1st Thu=no Math,
    # 2nd Fri=holiday, 3rd Sat=holiday, 4th Sun=no entries.
    assert math_dates == ["2026-09-28", "2026-09-29", "2026-09-30"], math_dates

    # Naive weekday estimate (recurring template × weekday occurrences,
    # blind to overrides/holidays): Mon1 + Tue1 + Wed1 + Sat1(Oct 3) = 4.
    assert len(math_dates) != 4, "engine must differ from the naive estimate here"

    # remaining_counts() agrees with the generated sessions exactly.
    counts = ctx.remaining_counts("A", "A2", date(2026, 9, 27))
    generated_full = ctx.remaining_sessions("A", "A2", date(2026, 9, 27))
    by_subject = engine.count_sessions_by_subject(generated_full)
    for sid, n in counts.items():
        assert n == by_subject.get(sid, 0), f"{sid}: count/ sessions mismatch"
    assert counts["math"] == sum(1 for s in generated_full if s["subject_id"] == "math")
    print(f"  OK  16: remaining Math={counts['math']} total future={len(generated_full)} "
          f"(generated, not weekday-estimated)")


def test_16b_range_generation_respects_semester_bounds():
    """Empty range → no sessions; full semester → sessions exist."""
    ctx = make_ctx()
    assert ctx.sessions_between(date(2026, 12, 31), date(2026, 9, 8), "A", "A2") == []
    full = ctx.sessions_between(SEM_START, SEM_END, "A", "A2")
    assert len(full) > 200, f"full semester should have hundreds of sessions, got {len(full)}"
    # Every session carries the schedule audit fields.
    for s in full:
        assert set(("date", "subject_id", "subject_name", "is_lab",
                    "start_time", "end_time")).issubset(s.keys())
    print(f"  OK  16b: full-semester generation yields {len(full)} sessions")


# ═══════════════════════════════════════════════════════════════
# BLACKOUT DERIVATION
# ═══════════════════════════════════════════════════════════════


def test_blackout_derivation_from_events():
    """IAT ranges expand; exam/exhibition black out one day;
    orientation/parents_meet/general are informational only."""
    assert date(2026, 10, 27) in BLACKOUTS
    assert date(2026, 10, 30) in BLACKOUTS
    assert date(2026, 10, 31) not in BLACKOUTS  # day after IAT-1
    assert date(2026, 12, 21) in BLACKOUTS and date(2026, 12, 24) in BLACKOUTS
    assert date(2026, 12, 26) in BLACKOUTS      # CX test
    assert date(2026, 12, 9) in BLACKOUTS       # exhibition
    assert date(2026, 9, 18) not in BLACKOUTS   # orientation: informational, not a blackout
    assert date(2026, 9, 26) not in BLACKOUTS   # parents meet: informational
    print("  OK  blackouts derived exactly from event categories")


# ═══════════════════════════════════════════════════════════════
# API CONTRACT (in-memory fake DB — no network)
# ═══════════════════════════════════════════════════════════════


class _MemTable:
    def __init__(self, rows):
        self._rows = rows
        self._filters: dict = {}
        self._ranges: list = []

    def select(self, *args):
        return self

    def eq(self, key, value):
        self._filters[key] = value
        return self

    # Date-range filters used by the phase lookup (lte start_date / gte
    # end_date). ISO strings compare correctly as plain strings.
    def lte(self, key, value):
        self._ranges.append((key, "<=", value))
        return self

    def gte(self, key, value):
        self._ranges.append((key, ">=", value))
        return self

    def order(self, *args, **kwargs):
        return self

    def limit(self, *a, **kw):
        return self

    def execute(self):
        from types import SimpleNamespace

        matched = []
        for r in self._rows:
            if not all(r.get(k) == v for k, v in self._filters.items()):
                continue
            in_range = True
            for key, op, bound in self._ranges:
                row_value = r.get(key)
                if row_value is None:
                    in_range = False
                elif op == "<=" and not row_value <= bound:
                    in_range = False
                elif op == ">=" and not row_value >= bound:
                    in_range = False
                if not in_range:
                    break
            if in_range:
                matched.append(dict(r))
        return SimpleNamespace(data=matched)


class _MemDB:
    def __init__(self, store):
        self.store = store

    def table(self, name):
        return _MemTable(self.store.get(name, []))


def _api_client(user_id: str = "user-1", phases=None, baselines=None):
    from fastapi.testclient import TestClient

    from app.core.auth import get_current_user_id
    from app.core.database import get_user_db
    from app.main import app

    store = {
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
        # Default: no active phase (status_target collapses onto the user
        # target). Tests that exercise the dual-target split pass their own.
        "phases": [dict(p) for p in (phases or [])],
        "attendance_baselines": [dict(b) for b in (baselines or [])],
        "attendance_records": [],
    }
    fake = _MemDB(store)
    app.dependency_overrides[get_current_user_id] = lambda: user_id
    app.dependency_overrides[get_user_db] = lambda: fake
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def _client(**kwargs):
    gen = _api_client(**kwargs)
    client = next(gen)
    return client, gen


def test_api_forecast_today_override_date():
    """GET /api/forecast/today on 29.09 shows SAT classes + override flag."""
    client, gen = _client()
    try:
        resp = client.get("/api/forecast/today?target_date=2026-09-29")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["date"] == "2026-09-29"
        assert body["is_override"] is True
        assert body["effective_day"] == "saturday"
        names = {c["subject_name"] for c in body["classes"]}
        assert names == {"Math", "DDCO"}, names
        for c in body["classes"]:
            assert {"subject_id", "current_percentage", "after_skip_percentage",
                    "can_bunk_today", "reason", "recorded_status"} <= set(c.keys())
        print("  OK  API today 29.09 → SAT timetable + verdicts")
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


def test_api_forecast_today_blackout():
    """GET /api/forecast/today on an IAT date → blackout, no classes."""
    client, gen = _client()
    try:
        resp = client.get("/api/forecast/today?target_date=2026-10-28")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["is_blackout"] is True
        assert body["classes"] == []
        assert "IAT" in (body["blackout_title"] or "")
        print("  OK  API today 28.10 → IAT blackout, no classes")
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


def test_api_forecast_semester_shape():
    """GET /api/forecast/semester exposes the full subject/overall contract."""
    client, gen = _client()
    try:
        resp = client.get("/api/forecast/semester")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["target"] == 85
        assert body["semester"]["start_date"] == "2026-09-08"
        assert body["semester"]["end_date"] == "2026-12-31"
        assert len(body["subjects"]) == len(SUBJECTS)
        required = {"subject_id", "name", "present", "conducted",
                    "current_percentage", "remaining_classes",
                    "max_future_absences", "required_remaining_attendance",
                    "best_final_percentage", "worst_final_percentage",
                    "final_percentage_if_using_budget", "can_bunk_today",
                    "after_skip_percentage", "next_class"}
        for s in body["subjects"]:
            assert required <= set(s.keys()), f"missing keys in {s.get('name')}"
            # Consistency: budget verdict matches the final-fraction definition.
            p, c, r, x = s["present"], s["conducted"], s["remaining_classes"], s["max_future_absences"]
            if c + r > 0 and r > 0:
                assert (p + r - x) / (c + r) * 100 >= 85 - 1e-9
                if x < r:
                    assert (p + r - x - 1) / (c + r) * 100 < 85 + 1e-9
        overall_keys = {"total_present", "total_conducted", "overall_percentage",
                        "total_remaining", "max_future_absences",
                        "best_final_percentage", "worst_final_percentage"}
        assert overall_keys <= set(body["overall"].keys())
        # Overall totals are sums, not averages.
        tot_p = sum(s["present"] for s in body["subjects"])
        tot_c = sum(s["conducted"] for s in body["subjects"])
        assert body["overall"]["total_present"] == tot_p
        assert body["overall"]["total_conducted"] == tot_c
        print("  OK  API semester forecast: full contract + budget consistency")
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


def test_api_dual_target_split():
    """Phase floor drives eligibility; the raw user target drives planning.

    One subject (Math) sits at 16/20 = 80% with a 75% phase floor and an
    85% user goal. The split is only observable when the two disagree, so
    every assertion below is chosen where a single-target answer would
    differ from the split answer.
    """
    client, gen = _client(
        # Deliberately wider than the semester so the active phase is
        # whatever "today" happens to be — this test must not depend
        # on the wall clock.
        phases=[{"name": "IAT 1", "start_date": "2020-01-01",
                 "end_date": "2099-12-31", "target_pct": 75,
                 "semester_id": "sem-1"}],
        baselines=[{"user_id": "user-1", "subject_id": "math",
                    "conducted": 20, "present": 16,
                    "as_of_date": "2026-09-08"}],
    )
    try:
        resp = client.get("/api/dashboard")
        assert resp.status_code == 200, resp.text
        body = resp.json()

        # `target` is unchanged (the user's stored preference) so existing
        # clients keep reading the number they expect.
        assert body["target"] == 85
        assert body["planning_target"] == 85
        assert body["status_target"] == 75
        assert body["phase"]["name"] == "IAT 1"
        assert body["phase"]["target_pct"] == 75

        math = next(s for s in body["subjects"] if s["subject_id"] == "math")
        assert math["percentage"] == 80.0
        # Eligibility follows the floor: 80 >= 75 is NOT below target.
        # Judged against 85 it would have been "danger".
        assert math["status"] == "borderline"
        # Planning follows the goal: no slack and 7 classes to recover at 85%.
        # Judged against 75 it would have been can_bunk=1, needs=0.
        assert math["can_bunk"] == 0
        assert math["needs"] == 7
        assert math["status_target"] == 75.0
        assert math["planning_target"] == 85.0

        # The semester forecast agrees on the same split.
        resp2 = client.get("/api/forecast/semester")
        assert resp2.status_code == 200, resp2.text
        body2 = resp2.json()
        assert body2["target"] == 85
        assert body2["planning_target"] == 85
        assert body2["status_target"] == 75
        print("  OK  API dual target: floor=75 status, goal=85 planning")
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


def test_api_timetable_week_and_today():
    """GET /api/timetable/week covers 7 days from the same entries;
    GET /api/timetable/today resolves overrides.

    The /week endpoint uses date.today() to determine the current week.
    We mock date.today() to 2026-09-19 (Saturday) so the week is Sep 14-20,
    which includes the Sep 14 holiday.
    """
    from unittest.mock import patch

    client, gen = _client()
    try:
        with patch("app.routes.timetable.today_local", return_value=date(2026, 9, 19)):

            week = client.get("/api/timetable/week")
            assert week.status_code == 200, week.text
            days = week.json()["days"]
            assert len(days) == 7
            monday = next(d for d in days if d["day_of_week"] == 0)
            names = {c["subject_name"] for c in monday["classes"]}
            # Sep 14 is a holiday → no classes (weekly fix now passes holidays).
            assert monday["is_holiday"] is True, f"Monday Sep 14 should be holiday"
            assert names == set(), f"Holiday Monday should have no classes, got {names}"
            tuesday = next(d for d in days if d["day_of_week"] == 1)
            tue_names = {c["subject_name"] for c in tuesday["classes"]}
            assert len(tue_names) > 0, f"Normal Tuesday should have classes"
            sunday = next(d for d in days if d["day_of_week"] == 6)
            assert sunday["classes"] == []

        today = client.get("/api/timetable/today?target_date=2026-10-06")
        assert today.status_code == 200, today.text
        assert today.json()["is_override"] is True
        assert today.json()["effective_day"] == "wednesday"
        print("  OK  API week (7 days, holiday + batch labs) + today override metadata")
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


# ════════════════════════════════════════════════════════════════════════
# REGRESSION TESTS: Holiday fetch reliability (fail-closed)
# ════════════════════════════════════════════════════════════════════════

class _FailingFakeTable:
    """A fake table that can be configured to fail on specific calls."""
    
    def __init__(self, db, name, fail_state: dict | None = None):
        self._db = db
        self._table = name
        self._fail_state = fail_state or {}
        self._filters = {}
        self._in_filters = {}
        self._updates = None
        self._insert_rows = None
        self._deletes = False

    def select(self, cols):
        self._cols = cols
        return self

    def eq(self, key, value):
        self._filters[key] = value
        return self

    def in_(self, key, values):
        self._in_filters[key] = values
        return self

    def insert(self, rows):
        self._insert_rows = rows if isinstance(rows, list) else [rows]
        return self

    def update(self, data):
        self._updates = data
        return self

    def delete(self):
        self._deletes = True
        return self

    def execute(self):
        # Use shared failure state across all table instances
        fail_on = self._fail_state.get("fail_on", set())
        fail_after = self._fail_state.get("fail_after", 0)
        
        if self._table in fail_on:
            # Increment shared call counter for this table
            counter_key = f"_call_count_{self._table}"
            current = self._fail_state.get(counter_key, 0) + 1
            self._fail_state[counter_key] = current
            if current <= fail_after:
                raise httpx.RequestError(f"Transient failure on {self._table} (attempt {current})")
        
        rows = self._db.store.setdefault(self._table, [])
        matched = [
            r for r in rows
            if all(r.get(k) == v for k, v in self._filters.items())
            and all(k in self._in_filters and r.get(k) in self._in_filters[k]
                    for k in self._in_filters)
        ]
        
        if getattr(self, "_deletes", False):
            removed = [dict(r) for r in matched]
            for r in matched:
                rows.remove(r)
            return SimpleNamespace(data=removed)
        
        if self._insert_rows is not None:
            for r in self._insert_rows:
                r.setdefault(
                    "id",
                    f"fake-{r.get('user_id', '')}-{r.get('subject_id', '')}-{r.get('date', '')}-{len(rows)}",
                )
                rows.append(r)
            return SimpleNamespace(data=[dict(r) for r in self._insert_rows])
        
        if self._updates is not None:
            for r in matched:
                r.update(self._updates)
            return SimpleNamespace(data=[dict(r) for r in matched])
        
        return SimpleNamespace(data=[dict(r) for r in matched])


class _FailingFakeDB:
    """In-memory Supabase client that can simulate transient failures."""
    
    def __init__(self, store=None, fail_on: set[str] | None = None, fail_after: int = 0):
        self.store: dict = store or {}
        self.query_count = 0
        self._fail_state = {"fail_on": fail_on or set(), "fail_after": fail_after}

    def table(self, name):
        self.query_count += 1
        return _FailingFakeTable(self, name, self._fail_state)


def _make_test_store():
    """Create a minimal test store with all required tables."""
    store = {}
    store["semester_config"] = [{"id": "test-sem", "start_date": "2026-09-08", "end_date": "2026-12-31"}]
    store["timetable_entries"] = [
        {"semester_id": "test-sem", "section": "A", "batch": None, "day_of_week": 0,
         "subject_id": "math", "start_time": "10:00", "end_time": "11:00"}
    ]
    store["holidays"] = [{"id": "h1", "semester_id": "test-sem", "date": "2026-10-02"}]
    store["timetable_overrides"] = []
    store["events"] = []
    store["subjects"] = [{"id": "math", "semester_id": "test-sem", "name": "Math", "is_lab": False}]
    return store


def test_fetch_holidays_success():
    """Test 1: A successful holiday query returns the expected parsed holiday dates."""
    from app.services.semester import _load_semester_context_from_db
    
    store = _make_test_store()
    db = _FailingFakeDB(store)
    
    ctx = _load_semester_context_from_db(db, "test-sem")
    
    assert len(ctx.holidays) == 1
    assert ctx.holidays[0]["date"] == date(2026, 10, 2)
    assert db.query_count >= 5  # semester_config + 5 parallel fetches


def test_fetch_holidays_transient_failure_then_success():
    """Test 2: If the first query raises an exception and the second succeeds,
    the query is attempted twice and the successful data is returned."""
    from app.services.semester import _load_semester_context_from_db
    
    store = _make_test_store()
    # Fail on first call to holidays table, succeed on second
    db = _FailingFakeDB(store, fail_on={"holidays"}, fail_after=1)
    
    ctx = _load_semester_context_from_db(db, "test-sem")
    
    assert len(ctx.holidays) == 1
    assert ctx.holidays[0]["date"] == date(2026, 10, 2)
    # The important thing: it succeeded and returned the holiday data after retry


def test_fetch_holidays_repeated_failure_propagates():
    """Test 3: If both attempts fail, the exception is propagated;
    _fetch_holidays() does NOT return []; the caller cannot mistake the failure for "zero holidays"."""
    from app.services.semester import _load_semester_context_from_db
    
    store = _make_test_store()
    # Fail on all calls to holidays table (both attempts)
    db = _FailingFakeDB(store, fail_on={"holidays"}, fail_after=2)
    
    try:
        _load_semester_context_from_db(db, "test-sem")
        assert False, "Expected exception to be raised"
    except DependencyUnavailable as e:
        assert isinstance(e.cause, httpx.RequestError)
        assert "Transient failure on holidays" in str(e.cause)


def test_semester_context_holiday_failure_propagates():
    """Test 4: Integration - a holiday-fetch failure cannot produce a valid-looking
    SemesterContext with holidays=[]; the exception propagates to the caller."""
    from app.services.semester import _load_semester_context_from_db
    
    store = _make_test_store()
    # Fail on holidays table
    db = _FailingFakeDB(store, fail_on={"holidays"}, fail_after=2)
    
    try:
        ctx = _load_semester_context_from_db(db, "test-sem")
        # If we get here, the context was created - check it doesn't have empty holidays
        # This should not happen with the fix
        assert False, f"Expected exception, but got context with holidays={ctx.holidays}"
    except DependencyUnavailable:
        # Expected - exception propagated as a typed dependency failure
        pass
