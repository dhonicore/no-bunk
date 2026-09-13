from datetime import date as _date
from fastapi import APIRouter, HTTPException, Depends
from supabase import Client
from app.core.database import get_db, get_user_db
from app.core.auth import get_current_user_id
from app.models.timetable import TimetableEntryCreate, TimetableEntryBulk
from app.services.attendance import resolve_today_schedule

router = APIRouter(prefix="/api/timetable", tags=["timetable"])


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
    return {"message": "entry deleted"}


@router.get("/today")
def get_today_schedule(
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
    target_date: str | None = None,
):
    """
    Resolve today's effective timetable for a user.

    Applies: holiday → off → replace_day → recurring schedule.
    Returns only what the dashboard needs.
    """
    # ── Fetch user ───────────────────────────────────────────
    try:
        user_result = db.table("users").select("section, batch, semester_id").eq("id", user_id).execute()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch user: {e}")

    if not user_result.data:
        raise HTTPException(status_code=404, detail="User not found")

    user = user_result.data[0]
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

    base_dow = resolved_date.weekday()  # 0=Mon..6=Sun

    # ── Fetch holidays ───────────────────────────────────────
    holidays = []
    try:
        h_result = (
            db.table("holidays")
            .select("date")
            .eq("semester_id", semester_id)
            .execute()
        )
        holidays = [
            {"date": _date.fromisoformat(h["date"]) if isinstance(h.get("date"), str) else h["date"]}
            for h in (h_result.data or [])
        ]
    except Exception:
        pass

    # ── Fetch overrides ──────────────────────────────────────
    overrides = []
    try:
        o_result = (
            db.table("timetable_overrides")
            .select("override_date, override_type, target_day_of_week")
            .eq("semester_id", semester_id)
            .execute()
        )
        overrides = o_result.data or []
        # Normalize override_date to date objects for comparison
        for o in overrides:
            if isinstance(o.get("override_date"), str):
                o["override_date"] = _date.fromisoformat(o["override_date"])
    except Exception:
        pass

    # ── Fetch timetable entries ──────────────────────────────
    entries = []
    subject_map: dict[str, str] = {}
    try:
        e_result = (
            db.table("timetable_entries")
            .select("section, batch, day_of_week, subject_id, start_time, end_time, room, is_lab")
            .eq("semester_id", semester_id)
            .eq("section", section)
            .execute()
        )
        entries = e_result.data or []
    except Exception:
        pass

    try:
        s_result = (
            db.table("subjects")
            .select("id, name")
            .eq("semester_id", semester_id)
            .execute()
        )
        subject_map = {s["id"]: s["name"] for s in (s_result.data or [])}
    except Exception:
        pass

    # ── Resolve schedule ─────────────────────────────────────
    classes = resolve_today_schedule(
        target_date=resolved_date,
        base_day_of_week=base_dow,
        entries=entries,
        holidays=holidays,
        overrides=overrides,
        section=section,
        batch=batch,
        subject_map=subject_map,
    )

    is_holiday = len(classes) == 0 and any(
        (h.get("date") == resolved_date.isoformat() if isinstance(h.get("date"), str) else h.get("date") == resolved_date)
        for h in holidays
    )

    return {
        "date": resolved_date.isoformat(),
        "section": section,
        "batch": batch,
        "classes": classes,
        "is_holiday": is_holiday,
    }
