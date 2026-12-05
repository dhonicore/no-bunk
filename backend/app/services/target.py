"""
Target resolution service.

Computes the floor (enforced minimum) and goal (user preference) from
phase config and user settings.

A failed phase read is a dependency failure, not "no active phase": silently
falling back to the user's target would change eligibility status and could
show a student as safe when the phase floor is higher.
"""

from datetime import date as _date
from supabase import Client

from app.core import db_ops


def _fetch_active_phase_by_date(db: Client, semester_id: str, target_date: _date) -> dict | None:
    """Return the phase whose date range contains target_date, or None.

    A legitimate empty result (no phase configured for this date) returns
    None. A failed read raises a typed dependency error.
    """
    result = db_ops.read(
        "load active phase",
        lambda: (
            db.table("phases")
            .select("name, start_date, end_date, target_pct")
            .eq("semester_id", semester_id)
            .lte("start_date", target_date.isoformat())
            .gte("end_date", target_date.isoformat())
            .execute()
        ),
    )
    if result.data:
        return result.data[0]
    return None


def resolve_targets(
    db: Client, user_target: int, semester_id: str, target_date: _date
) -> tuple[float, float, dict | None]:
    """
    Resolve floor, goal AND the active phase with a SINGLE phase query.

    Returns (floor, goal, phase) where:
      - floor  = phase.target_pct if active phase exists, else user_target (or 85)
      - goal   = max(user_target, floor) if phase active, else floor
      - phase  = the active phase row (or None)

    Routes that need both the floor and the phase label should call this
    instead of calling resolve_floor_and_goal + _fetch_active_phase_by_date
    separately — that combination issued the same query twice.
    """
    phase = _fetch_active_phase_by_date(db, semester_id, target_date)
    if phase:
        floor = float(phase["target_pct"])
        goal = max(float(user_target), floor) if user_target > 0 else floor
    else:
        floor = float(user_target) if user_target > 0 else 85.0
        goal = floor
    return floor, goal, phase


def resolve_floor_and_goal(
    db: Client, user_target: int, semester_id: str, target_date: _date
) -> tuple[float, float]:
    """
    Resolve both floor (enforced minimum) and goal (user preference).

    Returns (floor, goal) where:
      - floor = phase.target_pct if active phase exists, else user_target (or 85)
      - goal  = max(user_target, floor) if phase active, else floor
    """
    floor, goal, _ = resolve_targets(db, user_target, semester_id, target_date)
    return floor, goal


def _resolve_target(
    db: Client, user_target: int, semester_id: str, target_date: _date
) -> float:
    """
    Backward-compatible single-target resolution.
    Returns the floor value.
    """
    floor, _ = resolve_floor_and_goal(db, user_target, semester_id, target_date)
    return floor
