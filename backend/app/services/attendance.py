"""
Deterministic attendance calculation engine.

All attendance math lives here. No AI, no side effects, no database access.
Pure functions that take numbers and return results.

Data flow:
  DB (baselines + records) → Service layer (fetch) → Engine (pure math) → Response

The engine never touches the database directly.
"""

import math


# ─── Core math ───────────────────────────────────────────────


def percentage(attended: int, total: int) -> float:
    """Calculate attendance percentage. Returns 0.0 when total is 0."""
    if total == 0:
        return 0.0
    return round((attended / total) * 100, 1)


def status(percentage_val: float, target: float) -> str:
    """
    Determine attendance status.
    - safe:      >= target + 10
    - borderline: >= target
    - danger:    < target
    """
    if percentage_val >= target + 10:
        return "safe"
    elif percentage_val >= target:
        return "borderline"
    else:
        return "danger"


def safe_bunks(attended: int, total: int, target_pct: float) -> int:
    """
    How many more classes can be missed while staying >= target.

    Formula: floor((attended / target_frac) - total)

    Derived from:
        attended / (total + future_misses) >= target_frac
        future_misses <= (attended / target_frac) - total
    """
    if target_pct <= 0 or target_pct >= 100:
        return 0

    target_frac = target_pct / 100

    if target_frac <= 0:
        return 0

    # NOTE: tiny epsilon before floor. When the exact answer is an integer,
    # float noise (e.g. 135 / 0.54 = 249.99999999999997) can sit a hair below
    # it and floor would undershoot by one class. Rational gaps here are
    # >> 1e-9, so this only corrects float error.
    bunks = math.floor((attended / target_frac) - total + 1e-9)
    return max(0, bunks)


def recovery_needed(attended: int, total: int, target_pct: float) -> int:
    """
    How many consecutive classes must be attended to reach target.

    Formula: ceil((target_frac * total - attended) / (1 - target_frac))
    """
    if target_pct <= 0 or target_pct >= 100:
        return 0

    target_frac = target_pct / 100
    denom = 1 - target_frac

    if denom <= 0:
        return 0

    if percentage(attended, total) >= target_pct:
        return 0

    # NOTE: subtract a tiny epsilon before ceil. When the exact answer is
    # an integer, float noise (e.g. 0.9 * 20 = 18.000000000000004) can push
    # the quotient a hair above it and ceil would overshoot by one class.
    # Rational gaps here are >> 1e-9, so this only corrects float error.
    needed = math.ceil((target_frac * total - attended) / denom - 1e-9)
    return max(0, needed)


# ─── Subject-level aggregation ───────────────────────────────


def subject_attendance(
    baseline_conducted: int,
    baseline_present: int,
    future_conducted: int,
    future_present: int,
    target_pct: float,
) -> dict:
    """
    Calculate full attendance stats for one subject.

    Combines a mid-semester baseline with future logs.

    Args:
        baseline_conducted: Total classes before the student joined (from baseline).
        baseline_present:   Classes attended before the student joined (from baseline).
        future_conducted:   Classes held after join (excludes cancelled).
        future_present:     Classes attended after join.
        target_pct:         Target attendance percentage (e.g. 85).

    Returns:
        Dict with total_conducted, total_present, percentage, status, can_bunk, needs.
    """
    total_conducted = baseline_conducted + future_conducted
    total_present = baseline_present + future_present

    pct = percentage(total_present, total_conducted)
    # No classes held yet → there is no attendance to judge. Keep 0.0%
    # (never NaN) but do NOT flag as below target: a zero-data subject
    # must not count toward danger_count or render as in-danger.
    # can_bunk/needs are already 0 here ("nothing to do"), consistent
    # with the non-alarming status.
    st = "safe" if total_conducted == 0 else status(pct, target_pct)
    can_bunk = safe_bunks(total_present, total_conducted, target_pct)
    needs = recovery_needed(total_present, total_conducted, target_pct)

    return {
        "baseline_conducted": baseline_conducted,
        "baseline_present": baseline_present,
        "future_conducted": future_conducted,
        "future_present": future_present,
        "total_conducted": total_conducted,
        "total_present": total_present,
        "percentage": pct,
        "status": st,
        "can_bunk": can_bunk,
        "needs": needs,
    }


# ─── Overall aggregation ─────────────────────────────────────


def overall_attendance(subjects: list[dict]) -> dict:
    """
    Calculate overall attendance stats from a list of subject records.

    Overall = total_present / total_conducted (NOT average of percentages).

    Each subject dict must have: total_present, total_conducted, can_bunk, status.
    """
    total_present = sum(s["total_present"] for s in subjects)
    total_conducted = sum(s["total_conducted"] for s in subjects)

    overall_pct = percentage(total_present, total_conducted)
    total_bunks = sum(s.get("can_bunk", 0) for s in subjects)
    danger_count = sum(1 for s in subjects if s.get("status") == "danger")

    return {
        "overall_percentage": overall_pct,
        "total_conducted": total_conducted,
        "total_present": total_present,
        "total_bunks_left": total_bunks,
        "danger_count": danger_count,
        "total_subjects": len(subjects),
    }


# ─── Phase-aware target ──────────────────────────────────────


def resolve_target(
    phase_target: int | None,
    user_target: int,
    default: int = 85,
) -> float:
    """
    Resolve the effective target percentage.
    Phase target overrides user target when present.
    """
    if phase_target is not None:
        return float(phase_target)
    if user_target > 0:
        return float(user_target)
    return float(default)


# ─── Timetable helpers ───────────────────────────────────────


def day_of_week_name(day_int: int) -> str:
    """Convert 0-6 integer to day name."""
    days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    if 0 <= day_int <= 6:
        return days[day_int]
    return "unknown"


def is_holiday(date, holidays: list) -> bool:
    """Check if a date falls on a holiday."""
    holiday_dates = {h["date"] if isinstance(h, dict) else h.date for h in holidays}
    return date in holiday_dates


def effective_day_of_week(
    target_date,
    base_day_of_week: int,
    overrides: list,
) -> int | None:
    """
    Resolve the effective day_of_week for a given date after applying overrides.

    Returns None if the day is marked as 'off'.
    Returns the override target_day_of_week for 'replace_day'.
    Returns base_day_of_week if no override applies.
    """
    for o in overrides:
        o_date = o["override_date"] if isinstance(o, dict) else o.override_date
        o_type = o["override_type"] if isinstance(o, dict) else o.override_type

        if o_date != target_date:
            continue

        if o_type == "off":
            return None

        if o_type == "replace_day":
            target_dow = o.get("target_day_of_week") if isinstance(o, dict) else o.target_day_of_week
            if target_dow is not None:
                return target_dow

        # "custom" overrides are handled at the route/service level,
        # not by the engine. Engine only sees the resolved schedule.
        break

    return base_day_of_week


# ─── Timetable resolution ────────────────────────────────────


def resolve_today_schedule(
    target_date,
    base_day_of_week: int,
    entries: list[dict],
    holidays: list[dict],
    overrides: list[dict],
    section: str,
    batch: str | None = None,
    subject_map: dict[str, str] | None = None,
) -> list[dict]:
    """
    Resolve the effective timetable for a given date.

    Priority: holiday → off override → replace_day override → recurring schedule.

    Args:
        target_date: The date to resolve (datetime.date or ISO string).
        base_day_of_week: 0=Mon..6=Sun for the target_date.
        entries: Recurring timetable entries for this semester+section.
        holidays: Holiday records for this semester.
        overrides: Override records for this semester.
        section: Section filter (e.g. "A").
        batch: Batch filter (e.g. "A1"). None returns all batches.
        subject_map: Optional dict mapping subject_id → subject_name.
            When provided, used to resolve subject_name for each entry.

    Returns:
        List of resolved class slots, each a dict with:
        subject_name, is_lab, start_time, end_time, room, batch.
    """
    from datetime import date as _date

    # Normalize target_date to a date object for comparison
    if isinstance(target_date, str):
        target_date = _date.fromisoformat(target_date)

    # 1. Holiday → no classes
    if is_holiday(target_date, holidays):
        return []

    # 2. Resolve effective day_of_week (handles overrides)
    effective_dow = effective_day_of_week(target_date, base_day_of_week, overrides)

    # 3. "off" override → no classes
    if effective_dow is None:
        return []

    # 4. Filter entries by section, batch, and resolved day_of_week
    result = []
    for e in entries:
        e_section = e.get("section", "")
        e_batch = e.get("batch")
        e_dow = e.get("day_of_week")

        if e_section != section:
            continue
        if e_dow != effective_dow:
            continue
        # If a specific batch is requested, skip entries for other batches
        # But include non-batch entries (batch=None) for all users
        if batch is not None:
            if e_batch is not None and e_batch != batch:
                continue
        else:
            # No batch requested: skip batch-specific entries
            if e_batch is not None:
                continue

        sid = e.get("subject_id", "")
        if subject_map and sid in subject_map:
            sname = subject_map[sid]
        else:
            sname = e.get("subject_name", e.get("subjects", {}).get("name", ""))

        result.append({
            "subject_name": sname,
            "subject_id": sid,
            "is_lab": e.get("is_lab", False),
            "start_time": e.get("start_time", ""),
            "end_time": e.get("end_time", ""),
            "room": e.get("room", ""),
            "batch": e_batch,
        })

    # Sort by start_time
    result.sort(key=lambda x: x.get("start_time", ""))
    return result
