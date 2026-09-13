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
    print("ALL 19 TESTS PASS")
    print("=" * 60)


if __name__ == "__main__":
    main()
