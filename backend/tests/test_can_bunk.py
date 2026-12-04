"""
NoBunk V2 — "Can I bunk?" calculation tests.

Verifies the core attendance contract end to end at the engine level:
- safe bunk: skipping N classes keeps attendance AT/ABOVE target,
  proven against the AFTER-absence fraction (not the current one).
- unsafe bunk: skipping would drop below target.
- recovery: minimum CONSECUTIVE attends to climb back to target.
- 0/0 subjects: 0.0%, never below target, 0 bunks, 0 needed.
- overall: total/total sums, never an average of percentages.
- labs: a 2-hour block resolves to exactly ONE class.
- target: the student's configurable target flips verdicts.

Usage:
    python -m tests.test_can_bunk
"""

import math
from datetime import date


# ── 1. Safe bunk: 18/20 @90%, target 85% ──────────────────────


def test_safe_bunk_after_absence():
    """Skipping 1 keeps 18/21 = 85.71% >= 85%; skipping 2 would not."""
    from app.services.attendance import safe_bunks, subject_attendance

    assert safe_bunks(18, 20, 85) == 1

    # Prove against the AFTER-absence fractions (minimality both ways)
    assert 18 / 21 * 100 >= 85, "1 bunk must stay at/above target"
    assert 18 / 22 * 100 < 85, "2 bunks must drop below target"

    s = subject_attendance(20, 18, 0, 0, 85)
    assert s["percentage"] == 90.0
    assert s["can_bunk"] == 1
    print("  OK  Safe bunk: 18/20 → 1 bunk (18/21 = 85.71% >= 85%)")


# ── 2. Unsafe bunk: 17/20 @85%, target 85% ────────────────────


def test_unsafe_bunk():
    """At exactly target, any skip drops below: 17/21 = 80.95% < 85%."""
    from app.services.attendance import safe_bunks, subject_attendance

    assert safe_bunks(17, 20, 85) == 0
    assert 17 / 21 * 100 < 85, "skipping once must drop below target"

    s = subject_attendance(20, 17, 0, 0, 85)
    assert s["percentage"] == 85.0
    assert s["can_bunk"] == 0
    print("  OK  Unsafe bunk: 17/20 → 0 bunks (17/21 = 80.95% < 85%)")


# ── 3. Recovery: 16/20 @80%, target 85% ───────────────────────


def test_recovery_consecutive_minimum():
    """7 straight attends reach 23/27 = 85.19%; 6 only reach 84.62%."""
    from app.services.attendance import recovery_needed, subject_attendance

    assert recovery_needed(16, 20, 85) == 7

    # Prove minimality: 6 consecutive attends are NOT enough, 7 are
    assert (16 + 6) / (20 + 6) * 100 < 85, "6 attends must stay below target"
    assert (16 + 7) / (20 + 7) * 100 >= 85, "7 attends must reach target"

    s = subject_attendance(20, 16, 0, 0, 85)
    assert s["percentage"] == 80.0
    assert s["status"] == "danger"
    assert s["needs"] == 7
    print("  OK  Recovery: 16/20 → 7 consecutive attends (23/27 = 85.19%)")


def test_recovery_zero_when_at_target():
    """No recovery needed when already at/above target."""
    from app.services.attendance import recovery_needed

    assert recovery_needed(18, 20, 85) == 0
    assert recovery_needed(17, 20, 85) == 0
    print("  OK  Recovery is 0 when at/above target")


# ── 4. Zero-zero subject ──────────────────────────────────────


def test_zero_zero_subject():
    """0/0: 0.0% (never NaN), not below target, 0 bunks, 0 needed."""
    from app.services.attendance import (
        percentage, subject_attendance,
    )

    assert percentage(0, 0) == 0.0

    s = subject_attendance(0, 0, 0, 0, 85)
    assert s["percentage"] == 0.0
    assert s["total_conducted"] == 0
    assert s["total_present"] == 0
    assert s["status"] != "danger"
    assert s["can_bunk"] == 0
    assert s["needs"] == 0
    assert not math.isnan(s["percentage"])
    assert not math.isinf(s["percentage"])
    print("  OK  0/0 subject: 0.0%, not below target, 0 bunks, 0 needed")


# ── 5. Overall is total/total, not an average ─────────────────


def test_overall_is_ratio_of_sums():
    """1/1 (100%) + 1/2 (50%) → 2/3 = 66.7%, NOT avg(100, 50) = 75%."""
    from app.services.attendance import overall_attendance

    o = overall_attendance([
        {"total_present": 1, "total_conducted": 1, "can_bunk": 0, "status": "safe"},
        {"total_present": 1, "total_conducted": 2, "can_bunk": 0, "status": "danger"},
    ])
    assert o["total_present"] == 2
    assert o["total_conducted"] == 3
    assert o["overall_percentage"] == 66.7
    assert o["overall_percentage"] != 75.0
    print("  OK  Overall 2/3 = 66.7% (sums, not average-of-percentages)")


def test_overall_matches_subject_sums():
    """Overall totals always equal the sum of subject totals."""
    from app.services.attendance import subject_attendance, overall_attendance

    stats = [
        subject_attendance(10, 8, 5, 5, 85),   # 15/13
        subject_attendance(0, 0, 4, 3, 85),    # 4/3
        subject_attendance(0, 0, 0, 0, 85),    # 0/0 contributes nothing
    ]
    o = overall_attendance(stats)
    assert o["total_conducted"] == 15 + 4 + 0
    assert o["total_present"] == 13 + 3 + 0
    assert o["overall_percentage"] == round(16 / 19 * 100, 1)
    print("  OK  Overall totals equal subject sums (19/16)")


# ── 6. Lab 2-hour block = ONE class ───────────────────────────


def test_lab_two_hour_block_is_one_class():
    """A single 08:00–10:00 lab entry resolves to exactly one class slot.

    Duration must not multiply attendance: the timetable stores one row
    per 2-hour lab block, and resolve_today_schedule maps rows 1:1.
    (Recording upserts by (user, subject, date), so it stays one record.)
    """
    from app.services.attendance import resolve_today_schedule

    monday = date(2026, 9, 14)  # a Monday
    lab_entry = {
        "section": "A",
        "batch": "A2",
        "day_of_week": 0,
        "subject_id": "lab-1",
        "start_time": "08:00",
        "end_time": "10:00",  # full 2-hour block, ONE row
        "room": "Lab 102",
        "is_lab": True,
    }
    classes = resolve_today_schedule(
        target_date=monday,
        base_day_of_week=0,
        entries=[lab_entry],
        holidays=[],
        overrides=[],
        section="A",
        batch="A2",
        subject_map={"lab-1": "DSA Lab"},
    )
    assert len(classes) == 1, f"2-hour lab must resolve to 1 class, got {len(classes)}"
    assert classes[0]["subject_id"] == "lab-1"
    assert classes[0]["is_lab"] is True
    print("  OK  2-hour lab block resolves to exactly 1 class")


# ── 7. Configurable target flips verdicts ─────────────────────


def test_configurable_target():
    """Same 17/20 record: comfortable at target 75, in danger at 90."""
    from app.services.attendance import subject_attendance

    relaxed = subject_attendance(20, 17, 0, 0, 75)
    assert relaxed["percentage"] == 85.0
    assert relaxed["status"] == "safe"
    assert relaxed["can_bunk"] == 2  # floor(17/0.75 - 20)

    strict = subject_attendance(20, 17, 0, 0, 90)
    assert strict["percentage"] == 85.0
    assert strict["status"] == "danger"
    assert strict["can_bunk"] == 0
    assert strict["needs"] == 10  # ceil((18 - 17) / 0.1)
    print("  OK  Target 75 → safe/2 bunks; target 90 → danger/10 needed")


# ── 8. Current % blends baseline + future logs ────────────────


def test_current_percentage_blends_baseline_and_future():
    """Baseline 10/8 + future 10/8 → 20/16 = 80.0%."""
    from app.services.attendance import subject_attendance

    s = subject_attendance(
        baseline_conducted=10, baseline_present=8,
        future_conducted=10, future_present=8,
        target_pct=85,
    )
    assert s["total_conducted"] == 20
    assert s["total_present"] == 16
    assert s["percentage"] == 80.0
    assert s["status"] == "danger"
    print("  OK  Current % blends baseline + future (20/16 = 80%)")


# ═══════════════════════════════════════════════════════════════
# EXACT-FRACTION STATUS (display rounding must not hide danger)
# ═══════════════════════════════════════════════════════════════


def test_below_target_is_danger_even_when_display_rounds_up():
    """96/113 = 84.96% displays as 85.0%, but is still below the floor."""
    from app.services.attendance import status_from_fraction, subject_attendance

    assert status_from_fraction(96, 113, 85) == "danger"
    stats = subject_attendance(0, 0, 113, 96, 85)
    assert stats["percentage"] == 85.0  # display only
    assert stats["status"] == "danger"
    assert stats["needs"] == 1


def test_can_bunk_next_reports_exact_below_target():
    """The UI's Recovering verdict uses an exact flag, never a rounded %."""
    from app.services.attendance import can_bunk_next, is_below_target

    # 96/113 = 84.955...% displays as 85.0% but is below an 85% goal.
    below = can_bunk_next(96, 113, 85)
    assert below["has_data"] is True
    assert below["below_target"] is True
    assert is_below_target(96, 113, 85) is True

    # Exactly at goal is not below it.
    at_goal = can_bunk_next(17, 20, 85)
    assert at_goal["below_target"] is False
    assert is_below_target(17, 20, 85) is False

    # Above goal is not below it.
    above = can_bunk_next(18, 20, 85)
    assert above["below_target"] is False
    assert is_below_target(18, 20, 85) is False

    # No data never claims the student is below target.
    empty = can_bunk_next(0, 0, 85)
    assert empty["has_data"] is False
    assert empty["below_target"] is False
    assert is_below_target(0, 0, 85) is False


def test_exact_target_is_borderline_and_exact_safe_threshold():
    from app.services.attendance import status_from_fraction

    assert status_from_fraction(17, 20, 85) == "borderline"  # exactly 85%
    assert status_from_fraction(19, 20, 85) == "safe"        # exactly 95%


# ═══════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════


def main():
    print("=" * 60)
    print("NoBunk V2 — Can-I-Bunk Calculation Tests")
    print("=" * 60)

    import pytest
    exit_code = pytest.main([__file__, "-v"])
    return exit_code


if __name__ == "__main__":
    main()
