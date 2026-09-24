"""
Forecast + today-verdict API.

Both endpoints compose the SAME pure engine (app.services.attendance)
over the SAME semester context (app.services.semester):

  - GET /api/forecast/semester → per-subject + overall semester forecast
    ("How much attendance buffer do I have?")
  - GET /api/forecast/today     → today's classes with per-class bunk
    verdicts ("Can I bunk this class?")

No formulas here — only fetch, delegate, shape.
"""

from datetime import date as _date
from datetime import timedelta as _timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from supabase import Client

from app.core.auth import get_auth_claims, get_current_user_id
from app.core.database import get_user_db
from app.routes.users import ensure_user_exists
from app.services import attendance as engine
from app.services.semester import (
    blackout_title_for,
    load_attendance_totals,
    load_attendance_totals_and_today_status,
    load_semester_context,
)

router = APIRouter(prefix="/api/forecast", tags=["forecast"])


def _fetch_active_phase_by_date(db, semester_id: str, target_date: _date) -> dict | None:
    """Return the phase whose date range contains target_date, or None."""
    try:
        result = (
            db.table("phases")
            .select("name, start_date, end_date, target_pct")
            .eq("semester_id", semester_id)
            .lte("start_date", target_date.isoformat())
            .gte("end_date", target_date.isoformat())
            .execute()
        )
        if result.data:
            return result.data[0]
    except Exception:
        pass
    return None


def _resolve_target(db, user_target: int, semester_id: str, target_date: _date) -> float:
    """
    Resolve the effective target percentage.

    Priority:
    1. Active phase target (phase whose date range contains target_date)
    2. User's manually selected target
    3. Default (85)

    This ensures the target changes automatically at IAT boundaries
    while attendance history continues uninterrupted.
    """
    phase = _fetch_active_phase_by_date(db, semester_id, target_date)
    if phase:
        return float(phase["target_pct"])
    if user_target > 0:
        return float(user_target)
    return 85.0


@router.get("/semester")
def get_semester_forecast(
    request: Request,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    user = ensure_user_exists(db, user_id, get_auth_claims(request))
    user_target = user.get("attendance_target", 85)
    semester_id = user.get("semester_id")
    section = user.get("section", "A")
    batch = user.get("batch")

    if not semester_id:
        raise HTTPException(status_code=400, detail="User is not enrolled in a semester")

    try:
        ctx = load_semester_context(db, semester_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Semester not found")

    today = _date.today()
    # Resolve target from active phase (by date) → user target → default.
    target = _resolve_target(db, user_target, semester_id, today)

    # Fetch phase for display label (matches the target's phase).
    phase = _fetch_active_phase_by_date(db, semester_id, today)
    subject_ids = [s["id"] for s in ctx.subjects]
    totals = load_attendance_totals(db, user_id, subject_ids)
    # Remaining classes through the full semester — attendance is continuous.
    remaining_counts = ctx.remaining_counts(section, batch, today)

    # Next attendance-bearing session per subject (from the same schedule
    # that produced the remaining counts — never a second source).
    next_by_subject: dict[str, dict] = {}
    for sess in ctx.remaining_sessions(section, batch, today):
        sid = sess.get("subject_id", "")
        if sid and sid not in next_by_subject:
            next_by_subject[sid] = sess

    subjects_out = []
    sum_present = sum_conducted = sum_remaining = 0
    for s in sorted(ctx.subjects, key=lambda x: x.get("name", "")):
        sid = s["id"]
        present = totals.get(sid, {}).get("present", 0)
        conducted = totals.get(sid, {}).get("conducted", 0)
        remaining = remaining_counts.get(sid, 0)

        # Current stats — identical composition to the dashboard.
        current = engine.subject_attendance(conducted, present, 0, 0, target)
        fc = engine.semester_forecast(present, conducted, remaining, target)
        verdict = engine.can_bunk_next(present, conducted, target)

        nxt = next_by_subject.get(sid)
        subjects_out.append({
            "subject_id": sid,
            "name": s.get("name", ""),
            "is_lab": s.get("is_lab", False),
            "present": present,
            "conducted": conducted,
            "current_percentage": current["percentage"],
            "status": current["status"],
            "has_data": fc["has_data"],
            "remaining_classes": fc["remaining_classes"],
            "max_future_absences": fc["max_future_absences"],
            "required_remaining_attendance": fc["required_remaining_attendance"],
            "attainable": fc["attainable"],
            "best_final_percentage": fc["best_final_percentage"],
            "worst_final_percentage": fc["worst_final_percentage"],
            "final_percentage_if_using_budget": fc["final_percentage_if_using_budget"],
            "can_bunk_today": verdict["can_bunk_today"],
            "after_skip_percentage": verdict["after_skip_percentage"],
            "next_class": (
                {
                    "date": nxt["date"],
                    "start_time": nxt.get("start_time", ""),
                    "end_time": nxt.get("end_time", ""),
                    "room": nxt.get("room", ""),
                }
                if nxt
                else None
            ),
        })
        sum_present += present
        sum_conducted += conducted
        sum_remaining += remaining

    overall_fc = engine.overall_forecast(sum_present, sum_conducted, sum_remaining, target)

    return {
        "target": target,
        "phase": {
            "name": phase.get("name", "Semester") if phase else "Semester",
            "start_date": phase.get("start_date", "") if phase else "",
            "end_date": phase.get("end_date", "") if phase else "",
            "target_pct": phase.get("target_pct", 85) if phase else 85,
        },
        "semester": {
            "id": semester_id,
            "start_date": ctx.start_date.isoformat(),
            "end_date": ctx.end_date.isoformat(),
        },
        "as_of": today.isoformat(),
        "subjects": subjects_out,
        "overall": overall_fc,
    }


@router.get("/today")
def get_today_forecast(
    request: Request,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
    target_date: str | None = None,
):
    user = ensure_user_exists(db, user_id, get_auth_claims(request))
    user_target = user.get("attendance_target", 85)
    semester_id = user.get("semester_id")
    section = user.get("section", "A")
    batch = user.get("batch")

    if not semester_id:
        raise HTTPException(status_code=400, detail="User is not enrolled in a semester")

    if target_date:
        try:
            resolved = _date.fromisoformat(target_date)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD.")
    else:
        resolved = _date.today()

    try:
        ctx = load_semester_context(db, semester_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Semester not found")

    # Resolve target from active phase (by date) → user target → default.
    target = _resolve_target(db, user_target, semester_id, resolved)

    classes = engine.resolve_today_schedule(
        target_date=resolved,
        base_day_of_week=resolved.weekday(),
        entries=ctx.entries,
        holidays=ctx.holidays,
        overrides=ctx.overrides,
        section=section,
        batch=batch,
        subject_map=ctx.subject_map,
        blackout_dates=ctx.blackout_dates,
    )

    # Combined fetch: baselines + records in parallel, with today's
    # recorded status derived from the same records result.
    subject_ids = [c.get("subject_id", "") for c in classes]
    totals, recorded = load_attendance_totals_and_today_status(
        db, user_id, subject_ids, resolved.isoformat(),
    )

    out_classes = []
    for cls in classes:
        sid = cls.get("subject_id", "")
        present = totals.get(sid, {}).get("present", 0)
        conducted = totals.get(sid, {}).get("conducted", 0)
        verdict = engine.can_bunk_next(present, conducted, target)
        rec = recorded.get(sid)
        out_classes.append({
            "subject_id": sid,
            "subject_name": cls.get("subject_name", ""),
            "is_lab": cls.get("is_lab", False),
            "start_time": cls.get("start_time", ""),
            "end_time": cls.get("end_time", ""),
            "room": cls.get("room", ""),
            "batch": cls.get("batch"),
            "recorded_status": rec if rec in ("present", "absent") else None,
            "current_percentage": verdict["current_percentage"],
            "after_skip_percentage": verdict["after_skip_percentage"],
            "can_bunk_today": verdict["can_bunk_today"],
            "reason": verdict["reason"],
        })

    is_holiday = engine.is_holiday(resolved, ctx.holidays)
    in_blackout = resolved in ctx.blackout_dates
    effective_dow = engine.effective_day_of_week(resolved, resolved.weekday(), ctx.overrides)

    return {
        "date": resolved.isoformat(),
        "section": section,
        "batch": batch,
        "is_holiday": bool(is_holiday),
        "is_blackout": bool(in_blackout),
        "blackout_title": blackout_title_for(ctx, resolved) if in_blackout else None,
        "effective_day": engine.day_of_week_name(effective_dow) if effective_dow is not None else None,
        "is_override": effective_dow is not None and effective_dow != resolved.weekday(),
        "target": target,
        "classes": out_classes,
    }


@router.get("/upcoming")
def get_upcoming_forecast(
    request: Request,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
    days: int = 7,
):
    """
    Batched upcoming schedule for the next N days (default 7).

    Loads semester context ONCE and resolves each day from the same
    context — eliminates 7× redundant DB roundtrips that the
    individual /api/forecast/today?target_date=X pattern caused.

    Target is resolved per-day from the active phase (by date).
    """
    user = ensure_user_exists(db, user_id, get_auth_claims(request))
    user_target = user.get("attendance_target", 85)
    semester_id = user.get("semester_id")
    section = user.get("section", "A")
    batch = user.get("batch")

    if not semester_id:
        return {"days": []}

    try:
        ctx = load_semester_context(db, semester_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Semester not found")

    today = _date.today()

    out_days = []
    for offset in range(1, max(1, min(days, 14)) + 1):
        resolved = today + _timedelta(days=offset)

        # Resolve target for this specific date (handles phase boundaries).
        target = _resolve_target(db, user_target, semester_id, resolved)

        classes = engine.resolve_today_schedule(
            target_date=resolved,
            base_day_of_week=resolved.weekday(),
            entries=ctx.entries,
            holidays=ctx.holidays,
            overrides=ctx.overrides,
            section=section,
            batch=batch,
            subject_map=ctx.subject_map,
            blackout_dates=ctx.blackout_dates,
        )

        is_holiday = engine.is_holiday(resolved, ctx.holidays)
        in_blackout = resolved in ctx.blackout_dates
        effective_dow = engine.effective_day_of_week(resolved, resolved.weekday(), ctx.overrides)

        out_days.append({
            "date": resolved.isoformat(),
            "section": section,
            "batch": batch,
            "is_holiday": bool(is_holiday),
            "is_blackout": bool(in_blackout),
            "blackout_title": blackout_title_for(ctx, resolved) if in_blackout else None,
            "effective_day": engine.day_of_week_name(effective_dow) if effective_dow is not None else None,
            "is_override": effective_dow is not None and effective_dow != resolved.weekday(),
            "target": target,
            "classes": classes,
        })

    return {"days": out_days}
