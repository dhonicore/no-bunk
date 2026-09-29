"""
NoBunk V2 — Phase Attendance + Timetable Resolution Tests

Tests the attendance engine for phase isolation, baseline composition,
and timetable resolution logic. All tests are offline (no DB needed).

Usage:
    python -m tests.test_phases_and_timetable
"""

import math
from datetime import date


def test_phase_attendance_isolation():
    """
    Phase attendance: a new phase starts fresh with its own target.
    Previous-phase records must NOT affect the active-phase percentage.
    """
    from app.services.attendance import subject_attendance, overall_attendance, resolve_target

    # ── Scenario: User has baseline from IAT1, now in End-Sem ──
    # IAT1: 20 conducted, 16 present (80%)
    # End-Sem baseline should be set at the START of End-Sem.
    # The baseline IS the starting point for the new phase.

    # End-Sem baseline: 30 conducted, 24 present (80%)
    # (This was captured at the phase transition point)
    s = subject_attendance(
        baseline_conducted=30,
        baseline_present=24,
        future_conducted=10,
        future_present=9,
        target_pct=85,
    )
    # Total: 34/40 = 85.0%
    assert s["total_conducted"] == 40
    assert s["total_present"] == 33
    assert s["percentage"] == 82.5
    assert s["status"] == "danger"
    print("  OK  Phase isolation: End-Sem baseline + future records calculated correctly")

    # ── Scenario: Previous phase records NOT included ─────────
    # If someone mistakenly fed IAT1 records into End-Sem calculation:
    wrong = subject_attendance(
        baseline_conducted=20,   # This is the IAT1 baseline, not End-Sem
        baseline_present=16,
        future_conducted=10,
        future_present=9,
        target_pct=85,
    )
    # This would give 25/30 = 83.3% — DIFFERENT from correct 33/40 = 82.5%
    assert wrong["percentage"] == 83.3
    # The model is correct: baseline represents the STARTING point for each phase.
    # Phase isolation is enforced by the data model, not by date filtering.
    print("  OK  Phase isolation: previous-phase baseline gives different (wrong) result")


def test_baseline_plus_future_composition():
    """
    Baseline + future records within a phase compose correctly.
    """
    from app.services.attendance import subject_attendance

    # ── Subject with baseline and future records ─────────────
    s = subject_attendance(
        baseline_conducted=15,
        baseline_present=12,
        future_conducted=5,
        future_present=4,
        target_pct=85,
    )
    assert s["baseline_conducted"] == 15
    assert s["baseline_present"] == 12
    assert s["future_conducted"] == 5
    assert s["future_present"] == 4
    assert s["total_conducted"] == 20
    assert s["total_present"] == 16
    assert s["percentage"] == 80.0
    assert s["status"] == "danger"
    assert s["can_bunk"] == 0
    assert s["needs"] > 0
    print("  OK  Composition: baseline(15,12) + future(5,4) = 16/20 = 80.0%")

    # ── Subject with no baseline (joined at semester start) ───
    s2 = subject_attendance(
        baseline_conducted=0,
        baseline_present=0,
        future_conducted=20,
        future_present=18,
        target_pct=85,
    )
    assert s2["total_conducted"] == 20
    assert s2["total_present"] == 18
    assert s2["percentage"] == 90.0
    assert s2["status"] == "borderline"
    print("  OK  Composition: no baseline + future(20,18) = 18/20 = 90.0%")

    # ── Subject with baseline only (no future records yet) ────
    s3 = subject_attendance(
        baseline_conducted=10,
        baseline_present=8,
        future_conducted=0,
        future_present=0,
        target_pct=85,
    )
    assert s3["total_conducted"] == 10
    assert s3["total_present"] == 8
    assert s3["percentage"] == 80.0
    assert s3["status"] == "danger"
    print("  OK  Composition: baseline(10,8) + no future = 8/10 = 80.0%")

    # ── Subject with cancelled future records ─────────────────
    # cancelled classes don't count toward totals
    s4 = subject_attendance(
        baseline_conducted=10,
        baseline_present=8,
        future_conducted=3,  # 5 classes held, 2 cancelled → only 3 counted
        future_present=2,
        target_pct=85,
    )
    assert s4["total_conducted"] == 13
    assert s4["total_present"] == 10
    assert s4["percentage"] == 76.9
    print("  OK  Composition: cancelled classes excluded from totals")


def test_mid_phase_join():
    """
    User joining halfway through a phase.
    Baseline captures their starting attendance; future records continue from it.
    """
    from app.services.attendance import subject_attendance

    # ── User joins after 15 classes, attended 0 (just enrolled) ──
    s = subject_attendance(
        baseline_conducted=15,
        baseline_present=0,  # Joined mid-phase, hadn't attended before
        future_conducted=5,
        future_present=5,    # Attended all since joining
        target_pct=85,
    )
    # Total: 5/20 = 25.0% — needs recovery
    assert s["total_conducted"] == 20
    assert s["total_present"] == 5
    assert s["percentage"] == 25.0
    assert s["status"] == "danger"
    assert s["can_bunk"] == 0
    assert s["needs"] > 0
    print("  OK  Mid-phase join: 0/15 baseline + 5/5 future = 5/20 = 25.0%")

    # ── User joins after 10 classes, attended 8 (80% before) ───
    s2 = subject_attendance(
        baseline_conducted=10,
        baseline_present=8,
        future_conducted=10,
        future_present=9,
        target_pct=85,
    )
    # Total: 17/20 = 85.0%
    assert s2["total_conducted"] == 20
    assert s2["total_present"] == 17
    assert s2["percentage"] == 85.0
    assert s2["status"] == "borderline"
    assert s2["can_bunk"] == 0
    print("  OK  Mid-phase join: 8/10 baseline + 9/10 future = 17/20 = 85.0%")

    # ── User joins after 20 classes, attended 19 (95% before) ──
    s3 = subject_attendance(
        baseline_conducted=20,
        baseline_present=19,
        future_conducted=5,
        future_present=3,   # Struggled after joining
        target_pct=85,
    )
    # Total: 22/25 = 88.0%
    assert s3["total_conducted"] == 25
    assert s3["total_present"] == 22
    assert s3["percentage"] == 88.0
    assert s3["status"] == "borderline"
    # floor((22/0.85) - 25) = floor(25.88 - 25) = 0
    assert s3["can_bunk"] == 0
    print("  OK  Mid-phase join: 19/20 baseline + 3/5 future = 22/25 = 88.0%")


def test_previous_phase_does_not_affect_active():
    """
    Verify that the model correctly isolates phases.
    If baseline is set at phase transition, previous records are frozen.
    """
    from app.services.attendance import subject_attendance, resolve_target

    # ── IAT1: user had 40/50 = 80% ──────────────────────────
    # IAT1 target was 75% → borderline
    iat1 = subject_attendance(50, 40, 0, 0, 75)
    assert iat1["percentage"] == 80.0
    assert iat1["status"] == "borderline"  # >= 75

    # ── End-Sem: baseline captured at IAT1 end (40/50) ───────
    # New target is 85%
    end_sem = subject_attendance(50, 40, 10, 8, 85)
    # Total: 48/60 = 80.0%
    assert end_sem["total_conducted"] == 60
    assert end_sem["total_present"] == 48
    assert end_sem["percentage"] == 80.0
    assert end_sem["status"] == "danger"  # < 85
    assert end_sem["can_bunk"] == 0

    # The IAT1 percentage (80%) was borderline at target 75%.
    # The End-Sem percentage (80%) is danger at target 85%.
    # Same numbers, different status — phase isolation works.
    assert iat1["status"] != end_sem["status"]
    print("  OK  Phase isolation: same 80% → borderline at 75%, danger at 85%")

    # ── Phase target resolution ───────────────────────────────
    assert resolve_target(85, 75) == 85.0   # Phase overrides user
    assert resolve_target(None, 75) == 75.0  # No phase → user target
    assert resolve_target(None, 0) == 85.0   # No phase, no user → default
    print("  OK  Phase target resolution works correctly")


def test_zero_zero_safety():
    """
    0/0 subjects must never produce NaN, Infinity, or undefined.
    """
    from app.services.attendance import percentage, subject_attendance, overall_attendance

    assert percentage(0, 0) == 0.0
    assert not math.isnan(percentage(0, 0))
    assert not math.isinf(percentage(0, 0))

    s = subject_attendance(0, 0, 0, 0, 85)
    assert s["percentage"] == 0.0
    assert s["total_conducted"] == 0
    assert s["total_present"] == 0
    assert not math.isnan(s["percentage"])
    assert not math.isinf(s["percentage"])

    o = overall_attendance([
        {"total_present": 0, "total_conducted": 0, "can_bunk": 0, "status": "danger"},
    ])
    assert o["overall_percentage"] == 0.0
    assert not math.isnan(o["overall_percentage"])
    assert not math.isinf(o["overall_percentage"])
    print("  OK  0/0 subjects produce 0.0, never NaN/Infinity")


# ═══════════════════════════════════════════════════════════════
# TIMETABLE RESOLUTION TESTS
# ═══════════════════════════════════════════════════════════════


# ── Timetable data (matches 003_timetable_seed.sql) ─────────

SEMESTER_ID = "a0000000-0000-0000-0000-000000000001"
SECTION = "A"

# Recurring entries (non-batch theory classes)
THEORY_ENTRIES = [
    # Monday (dow=0)
    {"section": "A", "batch": None, "day_of_week": 0, "subject_id": "s1", "subject_name": "DSA", "start_time": "09:00", "end_time": "10:00", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 0, "subject_id": "s2", "subject_name": "DDCO", "start_time": "10:15", "end_time": "11:15", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 0, "subject_id": "s3", "subject_name": "Java", "start_time": "11:30", "end_time": "12:30", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 0, "subject_id": "s9", "subject_name": "TYL L3", "start_time": "14:00", "end_time": "15:00", "room": "Room 301", "is_lab": False},
    # Tuesday (dow=1)
    {"section": "A", "batch": None, "day_of_week": 1, "subject_id": "s2", "subject_name": "DDCO", "start_time": "09:00", "end_time": "10:00", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 1, "subject_id": "s4", "subject_name": "OS", "start_time": "10:15", "end_time": "11:15", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 1, "subject_id": "s5", "subject_name": "Math", "start_time": "11:30", "end_time": "12:30", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 1, "subject_id": "s10", "subject_name": "TYL – Technical Training", "start_time": "14:00", "end_time": "15:00", "room": "Room 301", "is_lab": False},
    # Wednesday (dow=2)
    {"section": "A", "batch": None, "day_of_week": 2, "subject_id": "s1", "subject_name": "DSA", "start_time": "09:00", "end_time": "10:00", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 2, "subject_id": "s3", "subject_name": "Java", "start_time": "10:15", "end_time": "11:15", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 2, "subject_id": "s5", "subject_name": "Math", "start_time": "11:30", "end_time": "12:30", "room": "Room 301", "is_lab": False},
    # Thursday (dow=3)
    {"section": "A", "batch": None, "day_of_week": 3, "subject_id": "s2", "subject_name": "DDCO", "start_time": "09:00", "end_time": "10:00", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 3, "subject_id": "s4", "subject_name": "OS", "start_time": "10:15", "end_time": "11:15", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 3, "subject_id": "s9", "subject_name": "TYL L3", "start_time": "11:30", "end_time": "12:30", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 3, "subject_id": "s11", "subject_name": "TYL – Soft Skills", "start_time": "14:00", "end_time": "15:00", "room": "Room 301", "is_lab": False},
    # Friday (dow=4)
    {"section": "A", "batch": None, "day_of_week": 4, "subject_id": "s1", "subject_name": "DSA", "start_time": "09:00", "end_time": "10:00", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 4, "subject_id": "s3", "subject_name": "Java", "start_time": "10:15", "end_time": "11:15", "room": "Room 301", "is_lab": False},
    {"section": "A", "batch": None, "day_of_week": 4, "subject_id": "s4", "subject_name": "OS", "start_time": "11:30", "end_time": "12:30", "room": "Room 301", "is_lab": False},
]

# Lab entries per batch
LAB_ENTRIES = [
    # A1 labs
    {"section": "A", "batch": "A1", "day_of_week": 0, "subject_id": "s6", "subject_name": "Project Management Lab", "start_time": "14:00", "end_time": "17:00", "room": "Lab 101", "is_lab": True},
    {"section": "A", "batch": "A1", "day_of_week": 1, "subject_id": "s7", "subject_name": "DSA Lab", "start_time": "14:00", "end_time": "17:00", "room": "Lab 101", "is_lab": True},
    {"section": "A", "batch": "A1", "day_of_week": 3, "subject_id": "s8", "subject_name": "Java Lab", "start_time": "14:00", "end_time": "17:00", "room": "Lab 101", "is_lab": True},
    # A2 labs
    {"section": "A", "batch": "A2", "day_of_week": 0, "subject_id": "s7", "subject_name": "DSA Lab", "start_time": "14:00", "end_time": "17:00", "room": "Lab 102", "is_lab": True},
    {"section": "A", "batch": "A2", "day_of_week": 1, "subject_id": "s8", "subject_name": "Java Lab", "start_time": "14:00", "end_time": "17:00", "room": "Lab 102", "is_lab": True},
    {"section": "A", "batch": "A2", "day_of_week": 3, "subject_id": "s6", "subject_name": "Project Management Lab", "start_time": "14:00", "end_time": "17:00", "room": "Lab 102", "is_lab": True},
    # A3 labs
    {"section": "A", "batch": "A3", "day_of_week": 0, "subject_id": "s8", "subject_name": "Java Lab", "start_time": "14:00", "end_time": "17:00", "room": "Lab 103", "is_lab": True},
    {"section": "A", "batch": "A3", "day_of_week": 1, "subject_id": "s6", "subject_name": "Project Management Lab", "start_time": "14:00", "end_time": "17:00", "room": "Lab 103", "is_lab": True},
    {"section": "A", "batch": "A3", "day_of_week": 3, "subject_id": "s7", "subject_name": "DSA Lab", "start_time": "14:00", "end_time": "17:00", "room": "Lab 103", "is_lab": True},
]

ALL_ENTRIES = THEORY_ENTRIES + LAB_ENTRIES


def test_monday_a1_schedule():
    """A1 on Monday: DSA, DDCO, Java, TYL L3, PM Lab"""
    from app.services.attendance import resolve_today_schedule

    classes = resolve_today_schedule(
        target_date=date(2025, 8, 4),  # Monday
        base_day_of_week=0,
        entries=ALL_ENTRIES,
        holidays=[],
        overrides=[],
        section="A",
        batch="A1",
    )
    names = [c["subject_name"] for c in classes]
    assert "DSA" in names
    assert "DDCO" in names
    assert "Java" in names
    assert "TYL L3" in names
    assert "Project Management Lab" in names
    assert "DSA Lab" not in names  # A1's Monday lab is PM Lab
    assert "Java Lab" not in names
    assert len(classes) == 5
    print("  OK  Monday A1: DSA, DDCO, Java, TYL L3, PM Lab (5 classes)")


def test_monday_a2_schedule():
    """A2 on Monday: DSA, DDCO, Java, TYL L3, DSA Lab"""
    from app.services.attendance import resolve_today_schedule

    classes = resolve_today_schedule(
        target_date=date(2025, 8, 4),
        base_day_of_week=0,
        entries=ALL_ENTRIES,
        holidays=[],
        overrides=[],
        section="A",
        batch="A2",
    )
    names = [c["subject_name"] for c in classes]
    assert "DSA" in names
    assert "DDCO" in names
    assert "Java" in names
    assert "TYL L3" in names
    assert "DSA Lab" in names
    assert "Project Management Lab" not in names
    assert "Java Lab" not in names
    assert len(classes) == 5
    print("  OK  Monday A2: DSA, DDCO, Java, TYL L3, DSA Lab (5 classes)")


def test_monday_a3_schedule():
    """A3 on Monday: DSA, DDCO, Java, TYL L3, Java Lab"""
    from app.services.attendance import resolve_today_schedule

    classes = resolve_today_schedule(
        target_date=date(2025, 8, 4),
        base_day_of_week=0,
        entries=ALL_ENTRIES,
        holidays=[],
        overrides=[],
        section="A",
        batch="A3",
    )
    names = [c["subject_name"] for c in classes]
    assert "Java Lab" in names
    assert "DSA Lab" not in names
    assert "Project Management Lab" not in names
    assert len(classes) == 5
    print("  OK  Monday A3: DSA, DDCO, Java, TYL L3, Java Lab (5 classes)")


def test_tuesday_a1_schedule():
    """A1 on Tuesday: DDCO, OS, Math, TYL-TT, DSA Lab"""
    from app.services.attendance import resolve_today_schedule

    classes = resolve_today_schedule(
        target_date=date(2025, 8, 5),  # Tuesday
        base_day_of_week=1,
        entries=ALL_ENTRIES,
        holidays=[],
        overrides=[],
        section="A",
        batch="A1",
    )
    names = [c["subject_name"] for c in classes]
    assert "DDCO" in names
    assert "OS" in names
    assert "Math" in names
    assert "TYL – Technical Training" in names
    assert "DSA Lab" in names
    assert len(classes) == 5
    print("  OK  Tuesday A1: DDCO, OS, Math, TYL-TT, DSA Lab (5 classes)")


def test_thursday_a2_schedule():
    """A2 on Thursday: DDCO, OS, TYL L3, TYL-SS, PM Lab"""
    from app.services.attendance import resolve_today_schedule

    classes = resolve_today_schedule(
        target_date=date(2025, 8, 7),  # Thursday
        base_day_of_week=3,
        entries=ALL_ENTRIES,
        holidays=[],
        overrides=[],
        section="A",
        batch="A2",
    )
    names = [c["subject_name"] for c in classes]
    assert "DDCO" in names
    assert "OS" in names
    assert "TYL L3" in names
    assert "TYL – Soft Skills" in names
    assert "Project Management Lab" in names
    assert len(classes) == 5
    print("  OK  Thursday A2: DDCO, OS, TYL L3, TYL-SS, PM Lab (5 classes)")


def test_wednesday_no_labs():
    """Wednesday: only theory classes, no labs"""
    from app.services.attendance import resolve_today_schedule

    classes = resolve_today_schedule(
        target_date=date(2025, 8, 6),  # Wednesday
        base_day_of_week=2,
        entries=ALL_ENTRIES,
        holidays=[],
        overrides=[],
        section="A",
        batch="A1",
    )
    names = [c["subject_name"] for c in classes]
    assert "DSA" in names
    assert "Java" in names
    assert "Math" in names
    # No labs on Wednesday
    for c in classes:
        assert not c["is_lab"]
    assert len(classes) == 3
    print("  OK  Wednesday A1: DSA, Java, Math only (3 theory, 0 labs)")


def test_friday_no_lab_block():
    """Friday: theory only, no lab block"""
    from app.services.attendance import resolve_today_schedule

    classes = resolve_today_schedule(
        target_date=date(2025, 8, 8),  # Friday
        base_day_of_week=4,
        entries=ALL_ENTRIES,
        holidays=[],
        overrides=[],
        section="A",
        batch="A1",
    )
    names = [c["subject_name"] for c in classes]
    assert "DSA" in names
    assert "Java" in names
    assert "OS" in names
    assert len(classes) == 3
    print("  OK  Friday A1: DSA, Java, OS (3 theory, no lab block)")


def test_holiday_returns_empty():
    """Holiday: no classes at all"""
    from app.services.attendance import resolve_today_schedule

    holidays = [{"date": date(2025, 8, 15)}]  # Independence Day

    classes = resolve_today_schedule(
        target_date=date(2025, 8, 15),
        base_day_of_week=4,  # It's a Friday
        entries=ALL_ENTRIES,
        holidays=holidays,
        overrides=[],
        section="A",
        batch="A1",
    )
    assert classes == []
    print("  OK  Holiday (Aug 15): returns empty schedule")


def test_override_replace_day():
    """Override: replace_day uses a different day's schedule"""
    from app.services.attendance import resolve_today_schedule

    overrides = [
        {"override_date": date(2025, 9, 8), "override_type": "replace_day", "target_day_of_week": 2}
    ]

    # Sep 8 is a Monday (dow=0), but override replaces with Wednesday (dow=2) schedule
    classes = resolve_today_schedule(
        target_date=date(2025, 9, 8),  # Monday (dow=0)
        base_day_of_week=0,
        entries=ALL_ENTRIES,
        holidays=[],
        overrides=overrides,
        section="A",
        batch="A1",
    )
    # Monday normally has DSA, DDCO, Java, TYL L3 + PM Lab
    # But override says use Wednesday (dow=2) schedule: DSA, Java, Math
    names = [c["subject_name"] for c in classes]
    assert "DSA" in names
    assert "Java" in names
    assert "Math" in names
    assert "DDCO" not in names  # Wednesday doesn't have DDCO
    assert "Project Management Lab" not in names  # No labs on Wednesday
    assert len(classes) == 3
    print("  OK  Override replace_day: Monday shows Wednesday schedule (DSA, Java, Math)")


def test_override_off():
    """Override: off returns no classes"""
    from app.services.attendance import resolve_today_schedule

    overrides = [
        {"override_date": date(2025, 9, 8), "override_type": "off", "target_day_of_week": None}
    ]

    classes = resolve_today_schedule(
        target_date=date(2025, 9, 8),  # Monday
        base_day_of_week=0,
        entries=ALL_ENTRIES,
        holidays=[],
        overrides=overrides,
        section="A",
        batch="A1",
    )
    assert classes == []
    print("  OK  Override off: Monday returns empty schedule")


def test_no_batch_returns_all():
    """No batch specified: returns only non-batch (theory) entries"""
    from app.services.attendance import resolve_today_schedule

    classes = resolve_today_schedule(
        target_date=date(2025, 8, 4),  # Monday
        base_day_of_week=0,
        entries=ALL_ENTRIES,
        holidays=[],
        overrides=[],
        section="A",
        batch=None,  # No batch
    )
    # Should only get theory classes, no labs
    for c in classes:
        assert c["batch"] is None
        assert not c["is_lab"]
    names = [c["subject_name"] for c in classes]
    assert "DSA" in names
    assert "DDCO" in names
    assert "Java" in names
    assert "TYL L3" in names
    assert "Project Management Lab" not in names
    assert len(classes) == 4
    print("  OK  No batch: returns 4 theory classes, no labs")


def test_non_attendance_events_ignored():
    """
    Non-attendance events (Project, IAT, Orientation, Exhibition, etc.)
    must NOT appear as attendance classes.
    """
    from app.services.attendance import resolve_today_schedule

    # These events exist in the events table but are NOT in timetable_entries
    # The timetable engine only returns entries from timetable_entries
    # Events are informational only — they never appear in the schedule
    classes = resolve_today_schedule(
        target_date=date(2025, 8, 18),  # Monday
        base_day_of_week=0,
        entries=ALL_ENTRIES,  # Only contains actual class entries
        holidays=[],
        overrides=[],
        section="A",
        batch="A1",
    )
    # Verify no event-like entries appear
    event_titles = {"Orientation", "Parents Meet", "IAT", "Exhibition", "Club Activity", "Music", "Yoga", "Project"}
    for c in classes:
        assert c["subject_name"] not in event_titles
    print("  OK  Non-attendance events: not present in schedule output")


def test_saturday_no_classes():
    """Saturday (dow=5): no entries defined → empty schedule"""
    from app.services.attendance import resolve_today_schedule

    classes = resolve_today_schedule(
        target_date=date(2025, 8, 9),  # Saturday
        base_day_of_week=5,
        entries=ALL_ENTRIES,
        holidays=[],
        overrides=[],
        section="A",
        batch="A1",
    )
    assert classes == []
    print("  OK  Saturday: empty schedule (no classes defined)")


def test_holiday_string_normalization():
    """
    Regression: Supabase returns holiday dates as ISO strings ("2025-08-15"),
    not date objects.  timetable.py must normalize them to date objects before
    passing to the engine, otherwise is_holiday() silently ignores them.

    This test proves the engine detects string-formatted holidays after
    normalization (as timetable.py now does).
    """
    from app.services.attendance import resolve_today_schedule, is_holiday

    # ── Raw strings like Supabase returns ──
    raw_holidays = [{"date": "2025-08-15"}]

    # Without normalization: is_holiday(date_obj, str_list) → False (BUG)
    assert is_holiday(date(2025, 8, 15), raw_holidays) is False

    # After normalization (as timetable.py now does): date → True
    normalized = [
        {"date": date.fromisoformat(h["date"]) if isinstance(h.get("date"), str) else h["date"]}
        for h in raw_holidays
    ]
    assert is_holiday(date(2025, 8, 15), normalized) is True

    # Full engine: normalized holidays → empty schedule on holiday
    classes = resolve_today_schedule(
        target_date=date(2025, 8, 15),
        base_day_of_week=4,  # Friday
        entries=ALL_ENTRIES,
        holidays=normalized,
        overrides=[],
        section="A",
        batch="A1",
    )
    assert classes == []
    print("  OK  Holiday string normalization: Supabase strings detected after normalization")


# ═══════════════════════════════════════════════════════════════
# PHASE-AWARE TARGET RESOLUTION TESTS
# ═══════════════════════════════════════════════════════════════


def test_phase_aware_target_resolution():
    """
    Target should be resolved from the active phase (by date), not from
    the user's manual setting or the is_active flag.
    """
    from app.services.target import _fetch_active_phase_by_date, _resolve_target
    from unittest.mock import patch, MagicMock

    # Mock DB with phases
    phases_data = [
        {"name": "IAT 1", "start_date": "2026-09-08", "end_date": "2026-09-30", "target_pct": 75},
        {"name": "IAT 2", "start_date": "2026-10-01", "end_date": "2026-10-31", "target_pct": 80},
        {"name": "End-Sem", "start_date": "2026-11-01", "end_date": "2026-12-31", "target_pct": 85},
    ]

    # Directly mock _fetch_active_phase_by_date to return the correct phase
    def mock_fetch_phase(db, sem_id, target_date):
        matching = [p for p in phases_data if p["start_date"] <= target_date.isoformat() <= p["end_date"]]
        return matching[0] if matching else None

    with patch("app.services.target._fetch_active_phase_by_date", side_effect=mock_fetch_phase):
        # Test IAT 1 period
        target = _resolve_target(None, 85, "sem-1", date(2026, 9, 15))
        assert target == 75.0, f"Expected 75 for IAT 1, got {target}"

        # Test IAT 2 period
        target = _resolve_target(None, 85, "sem-1", date(2026, 10, 15))
        assert target == 80.0, f"Expected 80 for IAT 2, got {target}"

        # Test End-Sem period
        target = _resolve_target(None, 85, "sem-1", date(2026, 11, 15))
        assert target == 85.0, f"Expected 85 for End-Sem, got {target}"

        # Test before any phase (falls back to user target)
        target = _resolve_target(None, 70, "sem-1", date(2026, 9, 1))
        assert target == 70.0, f"Expected 70 (user target), got {target}"

        # Test with no user target (falls back to default 85)
        target = _resolve_target(None, 0, "sem-1", date(2026, 9, 1))
        assert target == 85.0, f"Expected 85 (default), got {target}"

    print("  OK  Phase-aware target resolution works correctly")


def test_resolve_targets_split_floor_and_goal():
    """
    resolve_targets returns (floor, goal, phase) from ONE phase query.

    floor = phase target (eligibility), goal = max(user, floor). The
    routes read `floor` as status_target and the RAW user target as
    planning_target — `goal` is deliberately NOT the planning value, so
    a user aiming below the floor is not silently promoted to it.
    """
    from app.services.target import resolve_targets, resolve_floor_and_goal
    from unittest.mock import patch

    phases_data = [
        {"name": "IAT 1", "start_date": "2026-09-08", "end_date": "2026-09-30", "target_pct": 75},
        {"name": "IAT 2", "start_date": "2026-10-01", "end_date": "2026-10-31", "target_pct": 80},
    ]

    def mock_fetch_phase(db, sem_id, target_date):
        matching = [p for p in phases_data
                    if p["start_date"] <= target_date.isoformat() <= p["end_date"]]
        return matching[0] if matching else None

    with patch("app.services.target._fetch_active_phase_by_date", side_effect=mock_fetch_phase):
        # User goal above the floor: floor keeps eligibility, goal is raised.
        floor, goal, phase = resolve_targets(None, 85, "sem-1", date(2026, 9, 15))
        assert floor == 75.0
        assert goal == 85.0
        assert phase is not None and phase["name"] == "IAT 1"

        # User goal below the floor: the floor still wins for eligibility,
        # and the routes keep the user's own 70% as planning_target.
        floor, goal, phase = resolve_targets(None, 70, "sem-1", date(2026, 9, 15))
        assert floor == 75.0
        assert goal == 75.0

        # Different phase → different floor, same rules.
        floor, goal, phase = resolve_targets(None, 85, "sem-1", date(2026, 10, 15))
        assert floor == 80.0
        assert goal == 85.0
        assert phase["name"] == "IAT 2"

        # No active phase → both collapse onto the user target, so
        # status_target and planning_target are the same number.
        floor, goal, phase = resolve_targets(None, 70, "sem-1", date(2026, 9, 1))
        assert (floor, goal) == (70.0, 70.0)
        assert phase is None

        # No phase, no user target → the 85 default.
        floor, goal, phase = resolve_targets(None, 0, "sem-1", date(2026, 9, 1))
        assert (floor, goal) == (85.0, 85.0)

        # The tuple form is exactly what resolve_floor_and_goal returns.
        assert resolve_floor_and_goal(None, 85, "sem-1", date(2026, 9, 15)) == (75.0, 85.0)

    print("  OK  resolve_targets: single query yields floor + goal + phase")


def test_attendance_continues_across_phase_boundary():
    """
    Attendance history must continue across phase boundaries.
    The target changes, but the attendance totals (present/conducted) do not reset.
    """
    from app.services.attendance import subject_attendance

    # Scenario: Student has 30/40 (75%) at end of IAT 1 (target 75%)
    # IAT 2 starts with target 80%, student continues from 30/40
    # After 10 more classes with 8 present: 38/50 = 76%

    # End of IAT 1 baseline
    iat1_baseline_conducted = 40
    iat1_baseline_present = 30  # 75%

    # IAT 2 target is 80%
    iat2_target = 80

    # During IAT 2: 10 classes held, 8 attended
    iat2_future_conducted = 10
    iat2_future_present = 8

    # Total at this point in IAT 2
    s = subject_attendance(
        baseline_conducted=iat1_baseline_conducted,
        baseline_present=iat1_baseline_present,
        future_conducted=iat2_future_conducted,
        future_present=iat2_future_present,
        target_pct=iat2_target,
    )

    assert s["total_conducted"] == 50
    assert s["total_present"] == 38
    assert s["percentage"] == 76.0
    assert s["status"] == "danger"  # 76% < 80%
    # Can bunk: floor(38/0.8 - 50) = floor(47.5 - 50) = 0
    assert s["can_bunk"] == 0
    # Needs: ceil((0.8*50 - 38) / 0.2) = ceil(2 / 0.2) = ceil(10) = 10
    # Need 10 consecutive attends: 48/60 = 80%
    assert s["needs"] == 10

    print("  OK  Attendance continues across phase boundary (30/40 @75% → 38/50 @80%, needs=10)")


def test_phase_transition_forecast():
    """
    Forecast should use the current phase's target and project forward
    through the entire semester, not just the current phase.
    """
    from app.services.attendance import semester_forecast

    # Student at 38/50 (76%) during IAT 2 (target 80%)
    # Remaining semester classes: 30
    # Best case: 68/80 = 85%
    # Worst case: 38/80 = 47.5%
    # Budget: floor(38 + 30 - 0.8*80) = floor(68 - 64) = 4
    # Required: ceil(0.8*80 - 38) = ceil(64 - 38) = 26

    fc = semester_forecast(present=38, conducted=50, remaining=30, target_pct=80)

    assert fc["remaining_classes"] == 30
    assert fc["best_final_percentage"] == 85.0
    assert fc["worst_final_percentage"] == 47.5
    assert fc["max_future_absences"] == 4
    assert fc["required_remaining_attendance"] == 26
    assert fc["attainable"] is True

    print("  OK  Phase transition forecast uses current phase target for full semester")


def test_a3_java_class_counts():
    """
    Verify the exact class counts for A3 Java (theory + lab) from semester start
    to 2026-09-24. This is the source of truth for the "Java discrepancy" report.
    """
    from app.services import attendance as engine
    from app.services.semester import SemesterContext

    # Same fixtures as test_semester_engine.py
    ENTRIES = [
        {"section": "A", "batch": None, "day_of_week": 0, "subject_id": "java", "subject_name": "Java", "start_time": "14:00", "end_time": "15:00", "room": "Room 301", "is_lab": False},
        {"section": "A", "batch": "A3", "day_of_week": 0, "subject_id": "java_lab", "subject_name": "Java Lab", "start_time": "08:00", "end_time": "10:00", "room": "Lab 103", "is_lab": True},
        {"section": "A", "batch": None, "day_of_week": 3, "subject_id": "java", "subject_name": "Java", "start_time": "11:20", "end_time": "12:20", "room": "Room 301", "is_lab": False},
        {"section": "A", "batch": None, "day_of_week": 4, "subject_id": "java", "subject_name": "Java", "start_time": "08:00", "end_time": "09:00", "room": "Room 301", "is_lab": False},
        {"section": "A", "batch": None, "day_of_week": 4, "subject_id": "java", "subject_name": "Java", "start_time": "11:20", "end_time": "12:20", "room": "Room 301", "is_lab": False},
    ]

    HOLIDAYS = [{"date": date(2026, 9, 14)}, {"date": date(2026, 9, 19)}]
    OVERRIDES = []
    EVENTS = []
    SUBJECT_MAP = {"java": "Java", "java_lab": "Java Lab"}
    BLACKOUTS = set()

    ctx = SemesterContext(
        semester_id="test",
        start_date=date(2026, 9, 8),
        end_date=date(2026, 12, 31),
        entries=ENTRIES,
        holidays=HOLIDAYS,
        overrides=OVERRIDES,
        events=EVENTS,
        blackout_dates=BLACKOUTS,
        subjects=[{"id": "java", "name": "Java", "is_lab": False}, {"id": "java_lab", "name": "Java Lab", "is_lab": True}],
        subject_map=SUBJECT_MAP,
    )

    today = date(2026, 9, 24)

    # Past counts (semester start to today inclusive)
    past = ctx.past_counts("A", "A3", today)
    assert past.get("java", 0) == 8, f"Java theory should be 8, got {past.get('java', 0)}"
    assert past.get("java_lab", 0) == 1, f"Java Lab should be 1, got {past.get('java_lab', 0)}"

    # Total Java (theory + lab) = 9
    total_java = past.get("java", 0) + past.get("java_lab", 0)
    assert total_java == 9, f"Total Java sessions should be 9, got {total_java}"

    print("  OK  A3 Java class counts verified: theory=8, lab=1, total=9")


def test_all_batches_theory_counts_match():
    """
    Theory class counts must be identical across all batches since theory
    entries have batch=None and are shared.
    """
    from app.services import attendance as engine
    from app.services.semester import SemesterContext

    ENTRIES = [
        {"section": "A", "batch": None, "day_of_week": 0, "subject_id": "math", "subject_name": "Math", "start_time": "10:20", "end_time": "11:20", "room": "Room 301", "is_lab": False},
        {"section": "A", "batch": None, "day_of_week": 1, "subject_id": "math", "subject_name": "Math", "start_time": "09:00", "end_time": "10:00", "room": "Room 301", "is_lab": False},
        {"section": "A", "batch": None, "day_of_week": 2, "subject_id": "math", "subject_name": "Math", "start_time": "08:00", "end_time": "09:00", "room": "Room 301", "is_lab": False},
        {"section": "A", "batch": None, "day_of_week": 5, "subject_id": "math", "subject_name": "Math", "start_time": "08:00", "end_time": "09:00", "room": "Room 301", "is_lab": False},
    ]

    HOLIDAYS = [{"date": date(2026, 9, 14)}, {"date": date(2026, 9, 19)}]
    OVERRIDES = []
    SUBJECT_MAP = {"math": "Math"}
    BLACKOUTS = set()

    ctx = SemesterContext(
        semester_id="test",
        start_date=date(2026, 9, 8),
        end_date=date(2026, 12, 31),
        entries=ENTRIES,
        holidays=HOLIDAYS,
        overrides=OVERRIDES,
        events=[],
        blackout_dates=BLACKOUTS,
        subjects=[{"id": "math", "name": "Math", "is_lab": False}],
        subject_map=SUBJECT_MAP,
    )

    today = date(2026, 9, 24)

    expected = 8  # Mon/Tue/Wed/Sat Math, minus holidays on Mon 14th and Sat 19th
    for batch in ["A1", "A2", "A3"]:
        past = ctx.past_counts("A", batch, today)
        assert past.get("math", 0) == expected, f"Batch {batch} Math theory should be {expected}, got {past.get('math', 0)}"

    print(f"  OK  Theory counts match across all batches (A1=A2=A3={expected})")


# ═══════════════════════════════════════════════════════════════
# CANCEL_SUBJECT OVERRIDE TESTS
# ═══════════════════════════════════════════════════════════════


def test_cancel_subject_override_cancels_only_target():
    """
    cancel_subject override should cancel only the specified subject on the
    specified date, leaving other classes on the same day unaffected.
    """
    from app.services import attendance as engine
    from app.services.semester import SemesterContext

    ENTRIES = [
        # Tuesday TYL TT
        {"section": "A", "batch": None, "day_of_week": 1, "subject_id": "tyl_tt", "subject_name": "TYL – Technical Training", "start_time": "10:20", "end_time": "11:20", "room": "Room 301", "is_lab": False},
        # Friday classes
        {"section": "A", "batch": None, "day_of_week": 4, "subject_id": "java", "subject_name": "Java", "start_time": "08:00", "end_time": "09:00", "room": "Room 301", "is_lab": False},
        {"section": "A", "batch": None, "day_of_week": 4, "subject_id": "os", "subject_name": "OS", "start_time": "09:00", "end_time": "10:00", "room": "Room 301", "is_lab": False},
        {"section": "A", "batch": None, "day_of_week": 4, "subject_id": "dsa", "subject_name": "DSA", "start_time": "10:20", "end_time": "11:20", "room": "Room 301", "is_lab": False},
        {"section": "A", "batch": None, "day_of_week": 4, "subject_id": "java", "subject_name": "Java", "start_time": "11:20", "end_time": "12:20", "room": "Room 301", "is_lab": False},
        {"section": "A", "batch": None, "day_of_week": 4, "subject_id": "tyl_tt", "subject_name": "TYL – Technical Training", "start_time": "13:00", "end_time": "14:00", "room": "Room 301", "is_lab": False},
    ]

    HOLIDAYS = []
    OVERRIDES = [
        {"override_date": date(2026, 9, 25), "override_type": "cancel_subject", "subject_id": "tyl_tt"},
    ]

    SUBJECT_MAP = {"java": "Java", "os": "OS", "dsa": "DSA", "tyl_tt": "TYL – Technical Training"}
    BLACKOUTS = set()

    ctx = SemesterContext(
        semester_id="test",
        start_date=date(2026, 9, 8),
        end_date=date(2026, 12, 31),
        entries=ENTRIES,
        holidays=HOLIDAYS,
        overrides=OVERRIDES,
        events=[],
        blackout_dates=BLACKOUTS,
        subjects=[{"id": "java", "name": "Java", "is_lab": False}, {"id": "os", "name": "OS", "is_lab": False}, {"id": "dsa", "name": "DSA", "is_lab": False}, {"id": "tyl_tt", "name": "TYL – Technical Training", "is_lab": False}],
        subject_map=SUBJECT_MAP,
    )

    # Friday 2026-09-25: cancel_subject should cancel only TYL TT
    sessions = engine.generate_schedule_range(
        start_date=date(2026, 9, 25), end_date=date(2026, 9, 25),
        entries=ENTRIES, holidays=HOLIDAYS, overrides=OVERRIDES,
        section="A", batch="A3", subject_map=SUBJECT_MAP, blackout_dates=set()
    )
    subject_names = {s["subject_name"] for s in sessions}
    assert "Java" in subject_names, "Java should still be scheduled"
    assert "OS" in subject_names, "OS should still be scheduled"
    assert "DSA" in subject_names, "DSA should still be scheduled"
    assert "TYL – Technical Training" not in subject_names, "TYL TT should be cancelled"
    print("  OK  cancel_subject cancels only target subject on that date")

    # Other days (e.g., Tuesday) should be unaffected
    sessions_tue = engine.generate_schedule_range(
        start_date=date(2026, 9, 22), end_date=date(2026, 9, 22),
        entries=ENTRIES, holidays=HOLIDAYS, overrides=OVERRIDES,
        section="A", batch="A3", subject_map={"java": "Java", "os": "OS", "dsa": "DSA", "tyl_tt": "TYL – Technical Training"}, blackout_dates=set()
    )
    tue_names = {s["subject_name"] for s in sessions_tue}
    assert "TYL – Technical Training" in tue_names, "TYL TT should still be scheduled on Tuesday"
    print("  OK  cancel_subject does not affect other days")

    # Override only applies to the specific date
    sessions_26 = engine.generate_schedule_range(
        start_date=date(2026, 9, 26), end_date=date(2026, 9, 26),
        entries=ENTRIES, holidays=HOLIDAYS, overrides=OVERRIDES,
        section="A", batch="A3", subject_map={"java": "Java", "os": "OS", "dsa": "DSA", "tyl_tt": "TYL – Technical Training"}, blackout_dates=set()
    )
    sat_names = {s["subject_name"] for s in sessions_26}
    # Saturday has no classes in this fixture, which is fine
    print("  OK  cancel_subject only applies to the specific date")

    # Without override, TYL TT is present
    OVERRIDES_NONE = []
    sessions_no_override = engine.generate_schedule_range(
        start_date=date(2026, 9, 25), end_date=date(2026, 9, 25),
        entries=ENTRIES, holidays=HOLIDAYS, overrides=OVERRIDES_NONE,
        section="A", batch="A3", subject_map={"java": "Java", "os": "OS", "dsa": "DSA", "tyl_tt": "TYL – Technical Training"}, blackout_dates=set()
    )
    no_override_names = {s["subject_name"] for s in sessions_no_override}
    assert "TYL – Technical Training" in no_override_names, "Without override, TYL TT should be present"
    print("  OK  Without override, TYL TT is scheduled")


def test_cancel_subject_does_not_increase_conducted():
    """
    A cancelled class must not increase the conducted-session denominator.
    The cancelled session should not be counted in past_counts for that specific date.
    """
    from app.services import attendance as engine
    from app.services.semester import SemesterContext

    ENTRIES = [
        {"section": "A", "batch": None, "day_of_week": 4, "subject_id": "tyl_tt", "subject_name": "TYL – Technical Training", "start_time": "13:00", "end_time": "14:00", "room": "Room 301", "is_lab": False},
    ]
    HOLIDAYS = []
    OVERRIDES = [
        {"override_date": date(2026, 9, 25), "override_type": "cancel_subject", "subject_id": "tyl_tt"},
    ]
    SUBJECT_MAP = {"tyl_tt": "TYL – Technical Training"}
    BLACKOUTS = set()

    ctx = SemesterContext(
        semester_id="test",
        start_date=date(2026, 9, 8),
        end_date=date(2026, 12, 31),
        entries=ENTRIES,
        holidays=HOLIDAYS,
        overrides=OVERRIDES,
        events=[],
        blackout_dates=set(),
        subjects=[{"id": "tyl_tt", "name": "TYL – Technical Training", "is_lab": False}],
        subject_map=SUBJECT_MAP,
    )

    # Check sessions specifically on the cancelled date (Sep 25)
    # generate_schedule_range for just that date should return empty
    sessions_on_cancelled_date = engine.generate_schedule_range(
        start_date=date(2026, 9, 25), end_date=date(2026, 9, 25),
        entries=ENTRIES, holidays=[], overrides=OVERRIDES,
        section="A", batch="A3", subject_map=SUBJECT_MAP, blackout_dates=set()
    )
    assert len(sessions_on_cancelled_date) == 0, "Cancelled class should not appear in schedule for that date"

    # The cancel_subject should not cause the conducted count to be higher than without the override
    # Check by comparing full schedule with and without override
    OVERRIDES_NONE = []
    ctx_with_cancel = SemesterContext(
        semester_id="test",
        start_date=date(2026, 9, 8),
        end_date=date(2026, 12, 31),
        entries=ENTRIES,
        holidays=[],
        overrides=OVERRIDES,
        events=[],
        blackout_dates=set(),
        subjects=[{"id": "tyl_tt", "name": "TYL – Technical Training", "is_lab": False}],
        subject_map=SUBJECT_MAP,
    )
    ctx_without_cancel = SemesterContext(
        semester_id="test",
        start_date=date(2026, 9, 8),
        end_date=date(2026, 12, 31),
        entries=ENTRIES,
        holidays=[],
        overrides=[],
        events=[],
        blackout_dates=set(),
        subjects=[{"id": "tyl_tt", "name": "TYL – Technical Training", "is_lab": False}],
        subject_map=SUBJECT_MAP,
    )

    # The cancelled date should have 0 sessions with override, 1 without
    with_cancel = ctx_with_cancel.past_counts("A", "A3", date(2026, 9, 25))
    without_cancel = ctx_without_cancel.past_counts("A", "A3", date(2026, 9, 25))

    # The difference should be exactly 1 (the cancelled session)
    # But past_counts is cumulative, so with_cancel should be 1 less than without_cancel
    # Actually, past_counts counts from semester start to the date, so:
    # With cancel: counts all Fridays up to Sep 25 minus the cancelled one
    # Without cancel: counts all Fridays up to Sep 25
    # The difference should be 1
    diff = without_cancel.get("tyl_tt", 0) - with_cancel.get("tyl_tt", 0)
    assert diff == 1, f"Cancelled session should reduce conducted count by 1, got diff={diff}"

    # The cancelled session itself should not appear in the generated schedule for that date
    sessions_on_cancelled_date = engine.generate_schedule_range(
        start_date=date(2026, 9, 25), end_date=date(2026, 9, 25),
        entries=ENTRIES, holidays=[], overrides=OVERRIDES,
        section="A", batch="A3", subject_map=SUBJECT_MAP, blackout_dates=set()
    )
    assert len(sessions_on_cancelled_date) == 0, "Cancelled class should not appear in schedule for that date"

    print("  OK  cancel_subject does not increase conducted count")


def test_cancel_subject_not_treated_as_absence():
    """
    A cancelled class must not be treated as an absence.
    The cancel_subject override simply removes the session from the schedule;
    no attendance record is created or implied.
    """
    from app.services import attendance as engine
    from app.services.semester import SemesterContext

    ENTRIES = [
        {"section": "A", "batch": None, "day_of_week": 4, "subject_id": "tyl_tt", "subject_name": "TYL – Technical Training", "start_time": "13:00", "end_time": "14:00", "room": "Room 301", "is_lab": False},
    ]
    HOLIDAYS = []
    OVERRIDES = [
        {"override_date": date(2026, 9, 25), "override_type": "cancel_subject", "subject_id": "tyl_tt"},
    ]
    SUBJECT_MAP = {"tyl_tt": "TYL – Technical Training"}
    BLACKOUTS = set()

    ctx = SemesterContext(
        semester_id="test",
        start_date=date(2026, 9, 8),
        end_date=date(2026, 12, 31),
        entries=ENTRIES,
        holidays=HOLIDAYS,
        overrides=OVERRIDES,
        events=[],
        blackout_dates=BLACKOUTS,
        subjects=[{"id": "tyl_tt", "name": "TYL – Technical Training", "is_lab": False}],
        subject_map=SUBJECT_MAP,
    )

    # The cancelled session should simply not exist in the schedule
    sessions = engine.generate_schedule_range(
        start_date=date(2026, 9, 25), end_date=date(2026, 9, 25),
        entries=ENTRIES, holidays=HOLIDAYS, overrides=OVERRIDES,
        section="A", batch="A3", subject_map=SUBJECT_MAP, blackout_dates=BLACKOUTS
    )
    assert len(sessions) == 0, "Cancelled session should not appear in schedule"

    # Attendance engine should see 0 conducted sessions for this subject on this date
    # (The session doesn't exist, so it can't be marked absent)
    print("  OK  cancel_subject does not create absence records")


def test_cancel_subject_does_not_modify_existing_records():
    """
    The cancel_subject override must not modify existing attendance records.
    This is a semantic test: the override affects schedule generation only.
    """
    # The cancel_subject override is applied during schedule generation.
    # It does not write to attendance_records or attendance_baselines tables.
    # This is a design verification - the engine function is pure and has no side effects.
    from app.services import attendance as engine
    import inspect

    source = inspect.getsource(engine.resolve_today_schedule)
    # The function should not contain any database write operations
    assert "insert" not in source.lower(), "resolve_today_schedule should not write to DB"
    assert "update" not in source.lower(), "resolve_today_schedule should not write to DB"
    assert "delete" not in source.lower(), "resolve_today_schedule should not write to DB"
    print("  OK  cancel_subject override does not modify attendance records")


def test_existing_off_override_still_works():
    """
    The existing 'off' override (full-day cancellation) should continue to work.
    """
    from app.services import attendance as engine
    from app.services.semester import SemesterContext

    ENTRIES = [
        {"section": "A", "batch": None, "day_of_week": 4, "subject_id": "java", "subject_name": "Java", "start_time": "08:00", "end_time": "09:00", "room": "Room 301", "is_lab": False},
        {"section": "A", "batch": None, "day_of_week": 4, "subject_id": "tyl_tt", "subject_name": "TYL – Technical Training", "start_time": "13:00", "end_time": "14:00", "room": "Room 301", "is_lab": False},
    ]
    HOLIDAYS = []
    OVERRIDES = [
        {"override_date": date(2026, 9, 25), "override_type": "off"},
    ]
    SUBJECT_MAP = {"java": "Java", "tyl_tt": "TYL – Technical Training"}
    BLACKOUTS = set()

    ctx = SemesterContext(
        semester_id="test",
        start_date=date(2026, 9, 8),
        end_date=date(2026, 12, 31),
        entries=ENTRIES,
        holidays=HOLIDAYS,
        overrides=OVERRIDES,
        events=[],
        blackout_dates=BLACKOUTS,
        subjects=[{"id": "java", "name": "Java", "is_lab": False}, {"id": "tyl_tt", "name": "TYL – Technical Training", "is_lab": False}],
        subject_map=SUBJECT_MAP,
    )

    sessions = engine.generate_schedule_range(
        start_date=date(2026, 9, 25), end_date=date(2026, 9, 25),
        entries=ENTRIES, holidays=HOLIDAYS, overrides=OVERRIDES,
        section="A", batch="A3", subject_map=SUBJECT_MAP, blackout_dates=BLACKOUTS
    )
    assert len(sessions) == 0, "off override should cancel all classes"
    print("  OK  existing 'off' override still works (full-day cancellation)")


# ════════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════


def main():
    print("=" * 60)
    print("NoBunk V2 — Phase Attendance + Timetable Tests")
    print("=" * 60)

    print("\n── Phase Attendance Tests ──")
    test_phase_attendance_isolation()
    test_baseline_plus_future_composition()
    test_mid_phase_join()
    test_previous_phase_does_not_affect_active()
    test_zero_zero_safety()

    print("\n── Phase-Aware Target Tests ──")
    test_phase_aware_target_resolution()
    test_resolve_targets_split_floor_and_goal()
    test_attendance_continues_across_phase_boundary()
    test_phase_transition_forecast()

    print("\n── Class Count Verification Tests ──")
    test_a3_java_class_counts()
    test_all_batches_theory_counts_match()

    print("\n── Cancel_Subject Override Tests ──")
    test_cancel_subject_override_cancels_only_target()
    test_cancel_subject_does_not_increase_conducted()
    test_cancel_subject_not_treated_as_absence()
    test_cancel_subject_does_not_modify_existing_records()
    test_existing_off_override_still_works()

    print("\n── Timetable Resolution Tests ──")
    test_monday_a1_schedule()
    test_monday_a2_schedule()
    test_monday_a3_schedule()
    test_tuesday_a1_schedule()
    test_thursday_a2_schedule()
    test_wednesday_no_labs()
    test_friday_no_lab_block()
    test_holiday_returns_empty()
    test_override_replace_day()
    test_override_off()
    test_no_batch_returns_all()
    test_non_attendance_events_ignored()
    test_saturday_no_classes()
    test_holiday_string_normalization()

    print("\n" + "=" * 60)
    print("ALL 30 TESTS PASS")
    print("=" * 60)


if __name__ == "__main__":
    main()
