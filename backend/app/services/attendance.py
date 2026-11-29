"""
Deterministic attendance calculation engine.

All attendance math lives here. No AI, no side effects, no database access.
Pure functions that take numbers and return results.

Data flow:
  DB (baselines + records) → Service layer (fetch) → Engine (pure math) → Response

The engine never touches the database directly.

Sections:
  1. Core math (current percentage, status, safe bunks, recovery)
  2. Subject-level aggregation
  3. Overall aggregation
  4. Phase-aware target
  5. Timetable helpers (single-day resolution)
  6. Semester schedule generation (date-range engine — the ONLY source
     of truth for remaining_classes)
  7. Exam/event blackouts (IAT, CX test, orientation, exhibition)
  8. Next-class bunk verdict ("Can I bunk this class?")
  9. Semester forecast ("How much buffer do I have?")
"""

import math
from fractions import Fraction


# ─── Core math ───────────────────────────────────────────────


def percentage(attended: int, total: int) -> float:
    """Calculate attendance percentage. Returns 0.0 when total is 0."""
    if total == 0:
        return 0.0
    return round((attended / total) * 100, 1)


def status(percentage_val: float, target: float) -> str:
    """
    Determine attendance status from a DISPLAY percentage (1 decimal).

    Prefer ``status_from_fraction`` for eligibility decisions: comparing a
    rounded percentage can classify a student below the target as
    borderline (e.g. 96/113 = 84.96% displays as 85.0%).
    """
    if percentage_val >= target + 10:
        return "safe"
    elif percentage_val >= target:
        return "borderline"
    else:
        return "danger"


def status_from_fraction(present: int, conducted: int, target_pct: float) -> str:
    """Exact eligibility status. Display rounding must never affect danger."""
    if conducted <= 0:
        return "safe"
    exact = Fraction(present, conducted)
    if exact >= target_fraction(target_pct + 10):
        return "safe"
    if exact >= target_fraction(target_pct):
        return "borderline"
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

    # Compare EXACTLY, never via the 1-decimal display percentage:
    # 96/113 = 84.96% rounds to "85.0%", but a student at 84.96% still needs
    # one more class to actually reach an 85% target.
    if total > 0 and Fraction(attended, total) >= target_fraction(target_pct):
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
    planning_target: float | None = None,
) -> dict:
    """
    Calculate full attendance stats for one subject.

    Combines a mid-semester baseline with future logs.

    Two targets, two roles:
      - target_pct       (STATUS target / phase floor): drives eligibility
                         only — `status` (safe/borderline/danger).
      - planning_target  (PLANNING target / user goal): drives the
                         planning numbers — `can_bunk` and `needs`.

    When planning_target is None it falls back to target_pct, so a
    single-target call behaves exactly as before.

    Args:
        baseline_conducted: Total classes before the student joined (from baseline).
        baseline_present:   Classes attended before the student joined (from baseline).
        future_conducted:   Classes held after join (excludes cancelled).
        future_present:     Classes attended after join.
        target_pct:         Status (eligibility) target percentage (e.g. 75).
        planning_target:    Planning (user goal) percentage (e.g. 85).
                            None → same as target_pct.

    Returns:
        Dict with total_conducted, total_present, percentage, status, can_bunk,
        needs, status_target, planning_target.
    """
    total_conducted = baseline_conducted + future_conducted
    total_present = baseline_present + future_present

    plan = target_pct if planning_target is None else planning_target

    pct = percentage(total_present, total_conducted)
    # No classes held yet → there is no attendance to judge. Keep 0.0%
    # (never NaN) but do NOT flag as below target: a zero-data subject
    # must not count toward danger_count or render as in-danger.
    # can_bunk/needs are already 0 here ("nothing to do"), consistent
    # with the non-alarming status.
    # Eligibility uses exact arithmetic; `pct` is display-only.
    st = status_from_fraction(total_present, total_conducted, target_pct)
    can_bunk = safe_bunks(total_present, total_conducted, plan)
    needs = recovery_needed(total_present, total_conducted, plan)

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
        "status_target": float(target_pct),
        "planning_target": float(plan),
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

    Note: 'cancel_subject' overrides do not affect day-of-week resolution;
    they are handled during session filtering in resolve_today_schedule.
    """
    matching = [
        o for o in overrides
        if (o["override_date"] if isinstance(o, dict) else o.override_date) == target_date
    ]

    # Priority is by TYPE, not by row order. Several overrides can share a
    # date (e.g. replace the day AND cancel one subject); a custom or
    # cancel_subject row must never mask an "off"/"replace_day" row that
    # happens to be stored later. "custom"/"cancel_subject" do not change the
    # day of week — they are applied during session filtering instead.
    if any(
        (o["override_type"] if isinstance(o, dict) else o.override_type) == "off"
        for o in matching
    ):
        return None

    for o in matching:
        o_type = o["override_type"] if isinstance(o, dict) else o.override_type
        if o_type == "replace_day":
            target_dow = o.get("target_day_of_week") if isinstance(o, dict) else o.target_day_of_week
            if target_dow is not None:
                return target_dow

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
    blackout_dates: set | None = None,
) -> list[dict]:
    """
    Resolve the effective timetable for a given date.

    Priority: blackout (exam/event) → holiday → off override →
    replace_day override → recurring schedule → cancel_subject overrides.

    Each timetable row maps to EXACTLY ONE attendance session: a 2-hour
    lab block stored as one row resolves to one class, never two.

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
        blackout_dates: Optional set of dates (date objects or ISO
            strings) on which no normal attendance classes run
            (IAT weeks, CX test, orientation, exhibition). When the
            target date is blacked out, returns [].

    Returns:
        List of resolved class slots, each a dict with:
        subject_name, is_lab, start_time, end_time, room, batch.
    """
    from datetime import date as _date

    # Normalize target_date to a date object for comparison
    if isinstance(target_date, str):
        target_date = _date.fromisoformat(target_date)

    # 0. Exam/event blackout → no normal attendance classes
    if blackout_dates:
        normalized_blackouts = {
            _date.fromisoformat(d) if isinstance(d, str) else d
            for d in blackout_dates
        }
        if target_date in normalized_blackouts:
            return []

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

    # 5. Apply cancel_subject overrides: remove cancelled subjects for this date
    cancelled_subject_ids = set()
    for o in overrides:
        o_date = o["override_date"] if isinstance(o, dict) else o.override_date
        o_type = o["override_type"] if isinstance(o, dict) else o.override_type
        if o_date != target_date:
            continue
        if o_type == "cancel_subject":
            o_subject_id = o.get("subject_id") if isinstance(o, dict) else o.subject_id
            if o_subject_id:
                cancelled_subject_ids.add(str(o_subject_id))

    if cancelled_subject_ids:
        result = [r for r in result if r.get("subject_id") not in cancelled_subject_ids]

    # Sort by start_time
    result.sort(key=lambda x: x.get("start_time", ""))
    return result


# ─── Exact target arithmetic ─────────────────────────────────
# Float noise (e.g. 135 / 0.85 = 158.8235294117647) must never flip a
# bunk/forecast verdict by one class. All threshold DECISIONS below use
# fractions; floats are only used for 1-decimal DISPLAY percentages.


def target_fraction(target_pct: float) -> Fraction:
    """Exact target fraction. Fraction(str(...)) avoids binary-float noise."""
    return Fraction(str(float(target_pct))) / 100


# ─── Exam / event blackouts ──────────────────────────────────
# Dates on which NO normal attendance classes run. Derived from the
# events table (informational rows become schedule facts in exactly one
# place — here).

# Event categories that suppress normal attendance classes.
BLACKOUT_CATEGORIES = frozenset({"iat", "exam", "exhibition"})

# Categories that NEVER suppress classes (shown in Upcoming only).
NON_BLACKOUT_CATEGORIES = frozenset({"parents_meet", "general"})


def expand_event_blackouts(events: list) -> set:
    """
    Derive the set of blackout dates from semester events.

    - "iat" events carry an inclusive range: the row's date is the start
      and notes contain "End date: YYYY-MM-DD" (see upcoming.py).
    - "exam" / "exhibition" black out their single date.
    - "orientation" / "parents_meet" / "general" are informational only
      and never suppress classes.
    - Any other category (parents_meet, general, ...) is ignored.

    Accepts dicts or objects with .date / .category / .notes attributes.
    Dates may be date objects or ISO strings. Returns a set of
    datetime.date objects.
    """
    from datetime import date as _date
    from datetime import timedelta as _timedelta

    blackouts: set = set()
    for e in events or []:
        if isinstance(e, dict):
            raw_date = e.get("date")
            category = str(e.get("category", "general"))
            notes = str(e.get("notes", ""))
        else:
            raw_date = getattr(e, "date", None)
            category = str(getattr(e, "category", "general"))
            notes = str(getattr(e, "notes", ""))

        if category not in BLACKOUT_CATEGORIES:
            continue
        if raw_date is None:
            continue
        start = _date.fromisoformat(raw_date) if isinstance(raw_date, str) else raw_date

        end = start
        if category == "iat" and "End date:" in notes:
            try:
                end_str = notes.split("End date:")[1].strip().split()[0]
                end = _date.fromisoformat(end_str)
            except (ValueError, IndexError):
                end = start

        day = start
        while day <= end:
            blackouts.add(day)
            day += _timedelta(days=1)

    return blackouts


# ─── Semester schedule generation ────────────────────────────
# THE single source of truth for "which attendance-bearing sessions
# exist on which dates". Every remaining/scheduled count in the product
# must be derived from generate_schedule_range — never from
# "weekdays × classes-per-weekday" approximations.


def generate_schedule_range(
    start_date,
    end_date,
    entries: list[dict],
    holidays: list[dict],
    overrides: list[dict],
    section: str,
    batch: str | None = None,
    subject_map: dict[str, str] | None = None,
    blackout_dates: set | None = None,
) -> list[dict]:
    """
    Generate every attendance-bearing class session in [start_date, end_date].

    For each date: apply blackout → holiday → override → recurring
    timetable, resolve the student's lab batch, and emit one session
    per timetable row (a 2-hour lab row is ONE session).

    Dates with no entries defined (e.g. Sundays in the seed data)
    naturally produce no sessions.

    Each session dict has: date (ISO), day_of_week (0=Mon..6=Sun),
    effective_day_of_week, subject_id, subject_name, is_lab,
    start_time, end_time, room, batch.
    """
    from datetime import date as _date
    from datetime import timedelta as _timedelta

    if isinstance(start_date, str):
        start_date = _date.fromisoformat(start_date)
    if isinstance(end_date, str):
        end_date = _date.fromisoformat(end_date)
    if end_date < start_date:
        return []

    sessions: list[dict] = []
    current = start_date
    while current <= end_date:
        base_dow = current.weekday()
        classes = resolve_today_schedule(
            target_date=current,
            base_day_of_week=base_dow,
            entries=entries,
            holidays=holidays,
            overrides=overrides,
            section=section,
            batch=batch,
            subject_map=subject_map,
            blackout_dates=blackout_dates,
        )
        effective_dow = effective_day_of_week(current, base_dow, overrides or [])
        for cls in classes:
            sessions.append({
                "date": current.isoformat(),
                "day_of_week": base_dow,
                "effective_day_of_week": effective_dow,
                "subject_id": cls.get("subject_id", ""),
                "subject_name": cls.get("subject_name", ""),
                "is_lab": cls.get("is_lab", False),
                "start_time": cls.get("start_time", ""),
                "end_time": cls.get("end_time", ""),
                "room": cls.get("room", ""),
                "batch": cls.get("batch"),
            })
        current += _timedelta(days=1)

    return sessions


def count_sessions_by_subject(sessions: list[dict]) -> dict[str, int]:
    """Count sessions per subject_id from a generated schedule."""
    counts: dict[str, int] = {}
    for s in sessions:
        sid = s.get("subject_id", "")
        counts[sid] = counts.get(sid, 0) + 1
    return counts


# ─── Next-class bunk verdict ─────────────────────────────────
# Concept A: "Can I bunk the NEXT class?" — decided by the AFTER-skip
# fraction P / (C + 1), compared exactly against the target.


def can_bunk_next(
    present: int,
    conducted: int,
    target_pct: float,
) -> dict:
    """
    Verdict for skipping exactly one (the next) attendance-bearing class.

    after_skip fraction = P / (C + 1), compared EXACTLY (Fraction) to
    the target — no float noise, no arbitrary buffers.

    C == 0 is a no-data state (NOT danger): can_bunk is False with a
    clear reason, never NaN.
    """
    has_data = conducted > 0
    current_pct = percentage(present, conducted)
    after_skip_pct = round((present / (conducted + 1)) * 100, 1)

    if not has_data:
        return {
            "has_data": False,
            "current_percentage": current_pct,
            "after_skip_percentage": after_skip_pct,
            "can_bunk_today": False,
            "reason": "No attendance recorded yet",
        }

    target_frac = target_fraction(target_pct)
    # P / (C + 1) >= T  ⟺  P >= T * (C + 1), exact.
    safe = Fraction(present, 1) >= target_frac * (conducted + 1)
    return {
        "has_data": True,
        "current_percentage": current_pct,
        "after_skip_percentage": after_skip_pct,
        "can_bunk_today": bool(safe),
        "reason": (
            f"Skipping drops to {after_skip_pct}% (target {target_pct:g}%)"
            if safe
            else f"Skipping drops to {after_skip_pct}% — below target {target_pct:g}%"
        ),
    }


# ─── Semester forecast ───────────────────────────────────────
# Concept B: "How many of the R REMAINING classes can I miss and still
# finish >= target?" — decided over the whole rest of the semester.


def semester_forecast(
    present: int,
    conducted: int,
    remaining: int,
    target_pct: float,
) -> dict:
    """
    Semester-wide forecast for one subject.

    Definitions (R = remaining attendance-bearing sessions):
      best_final  = (P + R) / (C + R)          (attend everything left)
      worst_final =  P      / (C + R)          (miss everything left)
      final(X)    = (P + R - X) / (C + R)      (miss X of the R left)

      max_future_absences = largest X with final(X) >= T
                          = floor(P + R - T*(C + R)), clamped to [0, R]
      required_remaining  = smallest k with (P + k)/(C + R) >= T
                          = ceil(T*(C + R) - P), floored at 0.
                          When required > R the target is unattainable
                          even with perfect attendance (attainable=False).

    All threshold decisions use exact Fraction arithmetic; percentages
    are 1-decimal display values. C + R == 0 is a no-data state.
    """
    total = conducted + remaining
    current_pct = percentage(present, conducted)

    if total == 0:
        return {
            "has_data": False,
            "current_percentage": current_pct,
            "remaining_classes": 0,
            "max_future_absences": 0,
            "required_remaining_attendance": 0,
            "attainable": True,
            "best_final_percentage": 0.0,
            "worst_final_percentage": 0.0,
            "final_percentage_if_using_budget": 0.0,
        }

    target_frac = target_fraction(target_pct)

    best_final = round(float(Fraction(present + remaining, total)) * 100, 1)
    worst_final = round(float(Fraction(present, total)) * 100, 1)

    # Largest X with (P + R - X) / total >= T  ⟺  X <= P + R - T*total.
    raw = Fraction(present + remaining, 1) - target_frac * total
    max_absences = max(0, min(remaining, math.floor(raw)))

    # Smallest k with (P + k) / total >= T  ⟺  k >= T*total - P.
    required = math.ceil(target_frac * total - present)
    required = max(0, required)
    attainable = required <= remaining

    final_with_budget = round(
        float(Fraction(present + remaining - max_absences, total)) * 100, 1
    )

    return {
        "has_data": conducted > 0,
        "current_percentage": current_pct,
        "remaining_classes": remaining,
        "max_future_absences": max_absences,
        "required_remaining_attendance": required,
        "attainable": attainable,
        "best_final_percentage": best_final,
        "worst_final_percentage": worst_final,
        "final_percentage_if_using_budget": final_with_budget,
    }


def overall_forecast(
    total_present: int,
    total_conducted: int,
    total_remaining: int,
    target_pct: float,
) -> dict:
    """
    Overall semester forecast.

    Overall is ALWAYS sum(present) / sum(conducted) — never an average
    of subject percentages. The forecast over remaining sessions reuses
    semester_forecast on the summed totals.
    """
    fc = semester_forecast(total_present, total_conducted, total_remaining, target_pct)
    return {
        "total_present": total_present,
        "total_conducted": total_conducted,
        "overall_percentage": percentage(total_present, total_conducted),
        "total_remaining": total_remaining,
        **{k: v for k, v in fc.items() if k not in ("current_percentage", "has_data")},
    }
