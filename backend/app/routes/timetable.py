from datetime import date as _date
from datetime import timedelta as _timedelta
from fastapi import APIRouter, HTTPException, Depends, Request
from supabase import Client
from app.core.database import get_db, get_user_db
from app.core.auth import get_current_user_id, get_auth_claims
from app.routes.users import ensure_user_exists
from app.services import attendance as engine
from app.services.attendance import resolve_today_schedule
from app.services.semester import blackout_title_for, load_semester_context
from app.core.time import today_local

router = APIRouter(prefix="/api/timetable", tags=["timetable"])

DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


@router.get("/semester/{semester_id}")
def get_timetable(semester_id: str, section: str | None = None, batch: str | None = None):
    # NOTE: the embedded join `subjects(name)` previously used here 500'd in
    # prod when PostgREST's schema cache did not know the
    # timetable_entries.subject_id → subjects.id FK (or the anon key could
    # not use it). Two plain reads + a Python-side join avoids the FK /
    # schema-cache dependency entirely; subjects is already publicly readable.
    db = get_db()
    try:
        query = (
            db.table("timetable_entries")
            .select("id, semester_id, section, batch, day_of_week, subject_id, "
                    "start_time, end_time, room, is_lab")
            .eq("semester_id", semester_id)
        )
        if section:
            query = query.eq("section", section)
        if batch:
            query = query.eq("batch", batch)
        result = query.order("day_of_week").order("start_time").limit(2000).execute()
    except Exception as e:
        raise HTTPException(status_code=500, detail="Failed to fetch timetable")
    entries = result.data or []
    try:
        subjects_result = (
            db.table("subjects")
            .select("id, name")
            .eq("semester_id", semester_id)
            .limit(1000)
            .execute()
        )
        name_map = {
            s.get("id"): s.get("name")
            for s in (subjects_result.data or [])
            if s.get("id")
        }
    except Exception:
        name_map = {}
    merged = []
    for entry in entries:
        entry = dict(entry)
        subject_name = name_map.get(entry.get("subject_id"))
        # Preserve the old embedded shape for backwards compatibility.
        entry["subjects"] = {"name": subject_name} if subject_name is not None else None
        entry["subject_name"] = subject_name
        merged.append(entry)
    return {"entries": merged}


@router.get("/today")
def get_today_schedule(
    request: Request,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
    target_date: str | None = None,
):
    """
    Resolve the effective timetable for a date (default: today).

    Uses the single semester schedule engine: blackout (exam/event) →
    holiday → off → replace_day → recurring schedule. Never looks at
    plain day-of-week alone, so override dates (e.g. Tue 29 Sep running
    the Saturday timetable) resolve correctly.

    Returns only what the dashboard needs, plus override metadata so
    the UI can explain WHY a day looks different.
    """
    # ── Fetch user (provisioning first-time users) ─────────────
    user = ensure_user_exists(db, user_id, get_auth_claims(request))
    section = user.get("section", "A")
    batch = user.get("batch")
    semester_id = user.get("semester_id")

    if not semester_id:
        return {"date": target_date or today_local().isoformat(), "classes": [], "is_holiday": False}

    # ── Resolve target date ──────────────────────────────────
    if target_date:
        try:
            resolved_date = _date.fromisoformat(target_date)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD.")
    else:
        resolved_date = today_local()

    # ── Load the single schedule context ─────────────────────
    try:
        ctx = load_semester_context(db, semester_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Semester not found")

    base_dow = resolved_date.weekday()  # 0=Mon..6=Sun

    # ── Resolve schedule via the engine ──────────────────────
    classes = resolve_today_schedule(
        target_date=resolved_date,
        base_day_of_week=base_dow,
        entries=ctx.entries,
        holidays=ctx.holidays,
        overrides=ctx.overrides,
        section=section,
        batch=batch,
        subject_map=ctx.subject_map,
        blackout_dates=ctx.blackout_dates,
    )

    is_holiday = engine.is_holiday(resolved_date, ctx.holidays)
    in_blackout = resolved_date in ctx.blackout_dates
    effective_dow = engine.effective_day_of_week(resolved_date, base_dow, ctx.overrides)

    return {
        "date": resolved_date.isoformat(),
        "section": section,
        "batch": batch,
        "classes": classes,
        "is_holiday": bool(is_holiday),
        "is_blackout": bool(in_blackout),
        "blackout_title": blackout_title_for(ctx, resolved_date) if in_blackout else None,
        "effective_day": engine.day_of_week_name(effective_dow) if effective_dow is not None else None,
        "is_override": effective_dow is not None and effective_dow != base_dow,
    }


@router.get("/week")
def get_week_schedule(
    request: Request,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    """
    Weekly timetable for the student's section/batch.

    Generated from the SAME timetable entries the schedule engine uses —
    never a hardcoded frontend copy. Each entry maps to exactly one
    attendance session (2-hour labs are one row = one class). The seed
    data already excludes non-attendance activities (Project, Club,
    Music/Yoga, Events), so every row here is attendance-bearing.
    """
    user = ensure_user_exists(db, user_id, get_auth_claims(request))
    # Always derive cohort from the authenticated user's row; query params
    # must not let a student view another section/batch's timetable.
    use_section = user.get("section", "A")
    use_batch = user.get("batch")
    semester_id = user.get("semester_id")

    if not semester_id:
        return {"section": use_section, "batch": use_batch, "days": []}

    try:
        ctx = load_semester_context(db, semester_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Semester not found")

    days: list[dict] = []
    today = today_local()
    monday = today - _timedelta(days=today.weekday())
    for dow in range(7):
        target = monday + _timedelta(days=dow)
        day_classes = resolve_today_schedule(
            target_date=target,
            base_day_of_week=dow,
            entries=ctx.entries,
            holidays=ctx.holidays,
            overrides=ctx.overrides,
            section=use_section,
            batch=use_batch,
            subject_map=ctx.subject_map,
            blackout_dates=ctx.blackout_dates,
        )
        is_holiday = engine.is_holiday(target, ctx.holidays)
        effective_dow = engine.effective_day_of_week(target, dow, ctx.overrides)
        days.append({
            "day_of_week": dow,
            "day_name": DAY_NAMES[dow],
            "is_holiday": bool(is_holiday),
            "is_override": effective_dow is not None and effective_dow != dow,
            "effective_day": DAY_NAMES[effective_dow] if effective_dow is not None and effective_dow != dow else None,
            "classes": [
                {
                    **c,
                    "attendance_bearing": True,
                }
                for c in day_classes
            ],
        })

    return {
        "section": use_section,
        "batch": use_batch,
        "semester_start": ctx.start_date.isoformat(),
        "semester_end": ctx.end_date.isoformat(),
        "days": days,
    }
