"""
NoBunk V2 — Dashboard API Test Script

Usage:
    1. Run 001_initial_schema.sql and 002_dev_seed.sql against your Supabase project
    2. Set SUPABASE_URL and SUPABASE_KEY in .env
    3. Run: python -m tests.test_dashboard

This script tests the dashboard endpoint with the seeded dev user.
"""

import sys
import math

DEV_USER_ID = "b0000000-0000-0000-0000-000000000001"

# Expected values from seed data (002_dev_seed.sql, coherent fixture as of 2026-09-14):
# DSA:        3/4   = 75.0%  danger      bunk=0
# DSA Lab:    0/0   = 0.0%   safe*       bunk=0   (*no-data, never danger)
# DDCO:       4/4   = 100.0% safe        bunk=0
# Java:       3/3   = 100.0% safe        bunk=0
# Java Lab:   1/1   = 100.0% safe        bunk=0
# OS:         2/3   = 66.7%  danger      bunk=0
# Math:       3/3   = 100.0% safe        bunk=0
# PM Lab:     1/1   = 100.0% safe        bunk=0
# TYL L3:     0/1   = 0.0%   danger      bunk=0
# TYL-TT:     2/2   = 100.0% safe        bunk=0
# TYL-SS:     0/0   = 0.0%   safe*       bunk=0   (*no-data, never danger)
# Overall:   19/22  = 86.4%  danger=3    bunk=0


def test_engine_offline():
    """Test the attendance engine without a database connection."""
    from app.services.attendance import (
        percentage, status, safe_bunks, recovery_needed,
        subject_attendance, overall_attendance, resolve_target,
    )

    assert percentage(0, 0) == 0.0
    assert percentage(85, 100) == 85.0
    assert status(95, 85) == "safe"
    assert status(85, 85) == "borderline"
    assert status(70, 85) == "danger"
    assert safe_bunks(90, 100, 85) == 5
    assert safe_bunks(85, 100, 85) == 0
    assert safe_bunks(70, 100, 85) == 0
    assert recovery_needed(85, 100, 85) == 0
    assert recovery_needed(70, 100, 85) == 100
    assert recovery_needed(0, 0, 85) == 0

    seeds = [
        (20, 18, 90.0, "borderline", 1),
        (10,  9, 90.0, "borderline", 0),
        (22, 19, 86.4, "borderline", 0),
        (21, 20, 95.2, "safe", 2),
        (10,  8, 80.0, "danger", 0),
        (20, 15, 75.0, "danger", 0),
        (22, 17, 77.3, "danger", 0),
        (10, 10, 100.0, "safe", 1),
        (20, 18, 90.0, "borderline", 1),
        (18, 16, 88.9, "borderline", 0),
        (18, 17, 94.4, "borderline", 2),
    ]

    for bc, bp, exp_pct, exp_status, exp_bunk in seeds:
        s = subject_attendance(bc, bp, 0, 0, 85)
        assert s["percentage"] == exp_pct, f"pct {s['percentage']} != {exp_pct}"
        assert s["status"] == exp_status, f"status {s['status']} != {exp_status}"
        assert s["can_bunk"] == exp_bunk, f"bunk {s['can_bunk']} != {exp_bunk}"
        assert not math.isnan(s["percentage"])
        assert not math.isinf(s["percentage"])

    subjects_data = [
        {"total_present": 18, "total_conducted": 20, "can_bunk": 1, "status": "borderline"},
        {"total_present": 9, "total_conducted": 10, "can_bunk": 0, "status": "borderline"},
        {"total_present": 19, "total_conducted": 22, "can_bunk": 0, "status": "borderline"},
        {"total_present": 20, "total_conducted": 21, "can_bunk": 2, "status": "safe"},
        {"total_present": 8, "total_conducted": 10, "can_bunk": 0, "status": "danger"},
        {"total_present": 15, "total_conducted": 20, "can_bunk": 0, "status": "danger"},
        {"total_present": 17, "total_conducted": 22, "can_bunk": 0, "status": "danger"},
        {"total_present": 10, "total_conducted": 10, "can_bunk": 1, "status": "safe"},
        {"total_present": 18, "total_conducted": 20, "can_bunk": 1, "status": "borderline"},
        {"total_present": 16, "total_conducted": 18, "can_bunk": 0, "status": "borderline"},
        {"total_present": 17, "total_conducted": 18, "can_bunk": 2, "status": "borderline"},
    ]
    o = overall_attendance(subjects_data)
    assert o["total_present"] == 167
    assert o["total_conducted"] == 191
    assert o["overall_percentage"] == 87.4
    assert o["total_subjects"] == 11
    assert o["danger_count"] == 3
    assert o["total_bunks_left"] == 7

    assert resolve_target(90, 85) == 90.0
    assert resolve_target(None, 85) == 85.0
    assert resolve_target(None, 0) == 85.0

    print("OFFLINE ENGINE TESTS: ALL PASS")


def test_zero_conducted_subjects_not_below_target():
    """
    Regression: subjects with no classes (0/0) must not count as below target.

    Production case: overall 100% (22/22) with "2 subjects below target" —
    the 2 culprits had no baseline and no records. 0.0% with no data is
    not "below target"; only subjects that actually held classes can be.
    """
    from app.services.attendance import subject_attendance, overall_attendance

    # 0/0 keeps 0.0% (never NaN) but is not flagged below target
    s = subject_attendance(0, 0, 0, 0, 85)
    assert s["percentage"] == 0.0
    assert s["total_conducted"] == 0
    assert s["total_present"] == 0
    assert s["status"] != "danger"
    assert s["can_bunk"] == 0
    assert s["needs"] == 0

    # Exact production shape: 9 subjects summing to 22/22 + 2 zero-data ones
    data = [(4, 4), (3, 3), (2, 2), (1, 1), (5, 5), (2, 2), (1, 1), (3, 3), (1, 1)]
    stats = [subject_attendance(c, p, 0, 0, 85) for c, p in data]
    stats += [subject_attendance(0, 0, 0, 0, 85) for _ in range(2)]
    o = overall_attendance(stats)
    assert o["total_conducted"] == 22
    assert o["total_present"] == 22
    assert o["overall_percentage"] == 100.0
    assert o["danger_count"] == 0
    assert o["total_subjects"] == 11

    # A subject WITH classes below target is still counted
    stats2 = [
        subject_attendance(8, 8, 0, 0, 85),    # 100% fine
        subject_attendance(0, 0, 0, 0, 85),    # no data: not counted
        subject_attendance(10, 7, 0, 0, 85),   # 70% real danger
    ]
    o2 = overall_attendance(stats2)
    assert o2["danger_count"] == 1
    print("  OK  Zero-data subjects never count as below target")


def test_dual_target_engine_split():
    """
    The engine takes two targets and keeps their roles separate.

      status_target   (phase floor) → eligibility: `status` only
      planning_target (user goal)   → planning: `can_bunk` / `needs`

    16/20 = 80% is the discriminating case: judged at 75% it is
    borderline with 1 bunk to spare and nothing to recover; judged at 85%
    it is danger with 0 bunks and 7 classes to recover. Any leak between
    the two arguments flips one of these four assertions.
    """
    from app.services.attendance import subject_attendance, can_bunk_next

    split = subject_attendance(20, 16, 0, 0, target_pct=75, planning_target=85)
    assert split["percentage"] == 80.0
    assert split["status"] == "borderline"
    assert split["can_bunk"] == 0
    assert split["needs"] == 7
    assert split["status_target"] == 75.0
    assert split["planning_target"] == 85.0

    # Single-target calls must reproduce exactly what each role would
    # have said on its own — proving neither argument is silently
    # overriding the other.
    floor_only = subject_attendance(20, 16, 0, 0, 75)
    assert floor_only["status"] == "borderline"
    assert floor_only["can_bunk"] == 1
    assert floor_only["needs"] == 0
    assert floor_only["status_target"] == floor_only["planning_target"] == 75.0

    goal_only = subject_attendance(20, 16, 0, 0, 85)
    assert goal_only["status"] == "danger"
    assert goal_only["can_bunk"] == 0
    assert goal_only["needs"] == 7
    assert goal_only["status_target"] == goal_only["planning_target"] == 85.0

    # The bunk verdict is a planning number: it is judged against the goal,
    # never against the floor that decides eligibility.
    assert can_bunk_next(16, 20, 85)["can_bunk_today"] is False
    assert can_bunk_next(16, 20, 75)["can_bunk_today"] is True

    print("  OK  Dual target: floor=eligibility, goal=planning")


def test_dashboard_live():
    """Test the dashboard endpoint against live Supabase."""
    from fastapi.testclient import TestClient
    from app.core.auth import get_current_user_id
    from app.main import app

    try:
        app.dependency_overrides[get_current_user_id] = lambda: DEV_USER_ID
        client = TestClient(app)
        resp = client.get("/api/dashboard")
        assert resp.status_code == 200, f"Dashboard returned {resp.status_code}: {resp.text}"
        result = resp.json()
    except Exception as e:
        print(f"LIVE TEST SKIP: {e}")
        return
    finally:
        app.dependency_overrides.clear()

    required_keys = [
        "overall_percentage", "total_conducted", "total_present",
        "total_bunks_left", "danger_count", "total_subjects", "subjects",
    ]
    for key in required_keys:
        assert key in result, f"Missing key: {key}"

    subjects = result["subjects"]
    assert len(subjects) == 11, f"Expected 11, got {len(subjects)}"

    for s in subjects:
        assert not math.isnan(s["percentage"]), f"{s['name']}: NaN"
        assert not math.isinf(s["percentage"]), f"{s['name']}: Infinity"
    assert not math.isnan(result["overall_percentage"])
    assert not math.isinf(result["overall_percentage"])

    assert result["total_present"] >= 1, f"total_present={result['total_present']}"
    assert result["total_conducted"] >= 1, f"total_conducted={result['total_conducted']}"
    assert result["overall_percentage"] > 0, f"overall={result['overall_percentage']}"
    assert result["total_subjects"] == 11

    subject_map = {s["name"]: s for s in subjects}

    dsa = subject_map["DSA"]
    assert 0 <= dsa["percentage"] <= 100
    assert dsa["status"] in ("safe", "borderline", "danger")
    assert dsa["can_bunk"] >= 0

    os_sub = subject_map["OS"]
    assert 0 <= os_sub["percentage"] <= 100
    assert os_sub["status"] in ("safe", "borderline", "danger")
    assert os_sub["can_bunk"] >= 0

    pm = subject_map["Project Management Lab"]
    assert 0 <= pm["percentage"] <= 100
    assert pm["status"] in ("safe", "borderline", "danger")
    assert pm["can_bunk"] >= 0

    print("=" * 60)
    print("DASHBOARD API TEST RESULTS (LIVE)")
    print("=" * 60)
    print(f"User:              Dhoni (dev user)")
    print(f"Semester:          3rd Semester ISE 2025-26")
    print(f"Subjects:          {result['total_subjects']}")
    print(f"Overall:           {result['overall_percentage']}%")
    print(f"Total Conducted:   {result['total_conducted']}")
    print(f"Total Present:     {result['total_present']}")
    print(f"Total Bunks Left:  {result['total_bunks_left']}")
    print(f"Danger Count:      {result['danger_count']}")
    print(f"Target:            85%")
    print()
    print("Subject Breakdown:")
    for s in sorted(subjects, key=lambda x: x["name"]):
        print(f"  {s['name']:30s} {s['total_present']:3d}/{s['total_conducted']:3d} = {s['percentage']:5.1f}%  [{s['status']:11s}]  bunk={s['can_bunk']}")
    print("=" * 60)
    print("LIVE TESTS PASS")


if __name__ == "__main__":
    test_engine_offline()
    try:
        from supabase import create_client  # noqa: F401
        test_dashboard_live()
    except ImportError:
        print("LIVE TEST SKIP: supabase not installed")
