from datetime import date as _date
from datetime import timedelta as _timedelta
from fastapi import APIRouter, HTTPException, Depends, Request
from supabase import Client
from app.core.database import get_db, get_user_db
from app.core.auth import get_current_user_id, get_auth_claims
from app.routes.users import ensure_user_exists
from app.models.timetable import TimetableEntryCreate, TimetableEntryBulk
from app.services import attendance as engine
from app.services.attendance import resolve_today_schedule
from app.services.semester import blackout_title_for, load_semester_context, invalidate_semester_cache

router = APIRouter(prefix="/api/timetable", tags=["timetable"])

DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


@router.post("")
def create_entry(payload: TimetableEntryCreate):
    db = get_db()
    result = db.table("timetable_entries").insert({
        "semester_id": payload.semester_id,
        "section": payload.section,
        "batch": payload.batch,
        "day_of_week": payload.day_of_week,
        "subject_id": payload.subject_id,
        "start_time": payload.start_time.isoformat(),
        "end_time": payload.end_time.isoformat(),
        "room": payload.room,
        "is_lab": payload.is_lab,
    }).execute()
    invalidate_semester_cache(payload.semester_id)
    return {"message": "entry created", "data": result.data[0]}


@router.post("/bulk")
def create_entries_bulk(payload: TimetableEntryBulk):
    db = get_db()
    rows = []
    for e in payload.entries:
        rows.append({
            "semester_id": e.semester_id,
            "section": e.section,
            "batch": e.batch,
            "day_of_week": e.day_of_week,
            "subject_id": e.subject_id,
            "start_time": e.start_time.isoformat(),
            "end_time": e.end_time.isoformat(),
            "room": e.room,
            "is_lab": e.is_lab,
        })
    result = db.table("timetable_entries").insert(rows).execute()
    if payload.entries:
        invalidate_semester_cache(payload.entries[0].semester_id)
    return {"message": "entries created", "count": len(result.data or [])}


@router.get("/semester/{semester_id}")
def get_timetable(semester_id: str, section: str | None = None, batch: str | None = None):
    db = get_db()
    query = db.table("timetable_entries").select("*, subjects(name)").eq("semester_id", semester_id)
    if section:
        query = query.eq("section", section)
    if batch:
        query = query.eq("batch", batch)
    result = query.order("day_of_week").order("start_time").execute()
    return {"entries": result.data}


@router.delete("/{entry_id}")
def delete_entry(entry_id: str):
    db = get_db()
    db.table("timetable_entries").delete().eq("id", entry_id).execute()
    invalidate_semester_cache()
    return {"message": "entry deleted"}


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
        return {"date": target_date or _date.today().isoformat(), "classes": [], "is_holiday": False}

    # ── Resolve target date ──────────────────────────────────
    if target_date:
        try:
            resolved_date = _date.fromisoformat(target_date)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD.")
    else:
        resolved_date = _date.today()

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
    section: str | None = None,
    batch: str | None = None,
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
    use_section = section or user.get("section", "A")
    # batch=None means "theory only"; default to the student's batch so
    # their lab rotation resolves to the correct lab subject.
    use_batch = batch if batch is not None else user.get("batch")
    semester_id = user.get("semester_id")

    if not semester_id:
        return {"section": use_section, "batch": use_batch, "days": []}

    try:
        ctx = load_semester_context(db, semester_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Semester not found")

    days: list[dict] = []
    today = _date.today()
    monday = today - _timedelta(days=today.weekday())
    for dow in range(7):
        day_classes = resolve_today_schedule(
            target_date=monday + _timedelta(days=dow),
            base_day_of_week=dow,
            entries=ctx.entries,
            holidays=[],
            overrides=[],
            section=use_section,
            batch=use_batch,
            subject_map=ctx.subject_map,
        )
        days.append({
            "day_of_week": dow,
            "day_name": DAY_NAMES[dow],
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
