from datetime import date as _date, timedelta
from fastapi import APIRouter, HTTPException, Depends
from supabase import Client
from app.core.database import get_user_db
from app.core.auth import get_current_user_id
from app.models.attendance import (
    AttendanceRecordCreate,
    AttendanceRecordBulk,
    AttendanceBaselineCreate,
    AttendanceBaselineBulk,
)
from app.services.attendance import is_holiday, effective_day_of_week, resolve_today_schedule

router = APIRouter(prefix="/api/attendance", tags=["attendance"])


# ─── Helpers ──────────────────────────────────────────────────


def _validate_user(db, user_id: str) -> dict:
    """Fetch and return user, or raise 404."""
    try:
        result = db.table("users").select("id, semester_id, section, batch").eq("id", user_id).execute()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch user: {e}")
    if not result.data:
        raise HTTPException(status_code=404, detail="User not found")
    return result.data[0]


def _count_scheduled_classes(db, semester_id: str, section: str, batch: str | None) -> dict[str, int]:
    """Count scheduled classes per subject from semester start to today. Reuses timetable engine."""
    try:
        sem_result = db.table("semester_config").select("start_date").eq("id", semester_id).execute()
        semester_start = _date.fromisoformat(sem_result.data[0]["start_date"]) if sem_result.data else None
    except Exception:
        return {}
    if not semester_start:
        return {}

    today = _date.today()
    if today < semester_start:
        return {}

    try:
        entries = db.table("timetable_entries").select("*").eq("semester_id", semester_id).execute().data or []
    except Exception:
        entries = []

    try:
        holidays_raw = db.table("holidays").select("date").eq("semester_id", semester_id).execute().data or []
        holidays = [{"date": _date.fromisoformat(h["date"]) if isinstance(h["date"], str) else h["date"]} for h in holidays_raw]
    except Exception:
        holidays = []

    try:
        overrides_raw = db.table("timetable_overrides").select("*").eq("semester_id", semester_id).execute().data or []
        overrides = overrides_raw
        for o in overrides:
            if isinstance(o.get("override_date"), str):
                o["override_date"] = _date.fromisoformat(o["override_date"])
    except Exception:
        overrides = []

    try:
        subjects = db.table("subjects").select("id, name").eq("semester_id", semester_id).execute().data or []
    except Exception:
        subjects = []
    subject_map = {s["id"]: s["name"] for s in subjects}

    counts: dict[str, int] = {s["id"]: 0 for s in subjects}
    current = semester_start
    while current <= today:
        if current.weekday() < 6:
            classes = resolve_today_schedule(
                target_date=current,
                base_day_of_week=current.weekday(),
                entries=entries,
                holidays=holidays,
                overrides=overrides,
                section=section,
                batch=batch,
                subject_map=subject_map,
            )
            for cls in classes:
                sid = cls.get("subject_id", "")
                if sid in counts:
                    counts[sid] += 1
        current += timedelta(days=1)

    return counts


def _validate_subject(db, subject_id: str, semester_id: str) -> dict:
    """Fetch and return subject, or raise 404."""
    try:
        result = (
            db.table("subjects")
            .select("id, name, is_lab")
            .eq("id", subject_id)
            .eq("semester_id", semester_id)
            .execute()
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch subject: {e}")
    if not result.data:
        raise HTTPException(status_code=404, detail="Subject not found or does not belong to this semester")
    return result.data[0]


def _validate_scheduled(db, semester_id: str, section: str, batch: str | None, subject_id: str, target_date: _date):
    """
    Validate that the subject is scheduled for this user's section/batch on this date.
    Checks timetable_entries (recurring) and timetable_overrides.
    Raises 400 if not scheduled.
    """
    dow = target_date.weekday()

    # Check holidays
    holidays = []
    try:
        h_result = db.table("holidays").select("date").eq("semester_id", semester_id).execute()
        holidays = [{"date": _date.fromisoformat(h["date"]) if isinstance(h.get("date"), str) else h.get("date")} for h in (h_result.data or [])]
    except Exception:
        pass

    if is_holiday(target_date, holidays):
        raise HTTPException(status_code=400, detail="Cannot record attendance on a holiday")

    # Check overrides
    overrides = []
    try:
        o_result = (
            db.table("timetable_overrides")
            .select("override_date, override_type, target_day_of_week")
            .eq("semester_id", semester_id)
            .execute()
        )
        overrides = o_result.data or []
        for o in overrides:
            if isinstance(o.get("override_date"), str):
                o["override_date"] = _date.fromisoformat(o["override_date"])
    except Exception:
        pass

    effective_dow = effective_day_of_week(target_date, dow, overrides)

    if effective_dow is None:
        raise HTTPException(status_code=400, detail="No classes scheduled for this date (day off)")

    # Check timetable entries for this section/batch/subject on the effective dow
    try:
        query = (
            db.table("timetable_entries")
            .select("id")
            .eq("semester_id", semester_id)
            .eq("section", section)
            .eq("day_of_week", effective_dow)
            .eq("subject_id", subject_id)
        )
        result = query.execute()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to check schedule: {e}")

    entries = result.data or []

    # Filter by batch: include entries where batch is NULL (theory) or matches user's batch (lab)
    matched = False
    for e in entries:
        # We need the batch field to filter — re-fetch with batch
        pass

    # Re-fetch with batch info for proper filtering
    try:
        query = (
            db.table("timetable_entries")
            .select("batch, subject_id")
            .eq("semester_id", semester_id)
            .eq("section", section)
            .eq("day_of_week", effective_dow)
        )
        result = query.execute()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to check schedule: {e}")

    for e in (result.data or []):
        e_batch = e.get("batch")
        e_subject = e.get("subject_id")

        if e_subject != subject_id:
            continue

        # Theory entry (batch=None): matches all batches
        if e_batch is None:
            matched = True
            break

        # Lab entry: must match user's batch exactly
        if batch is not None and e_batch == batch:
            matched = True
            break

    if not matched:
        raise HTTPException(
            status_code=400,
            detail=f"Subject is not scheduled for your section/batch on {target_date.isoformat()}",
        )


# ─── Baselines ───────────────────────────────────────────────


@router.post("/baseline")
def set_baseline(
    payload: AttendanceBaselineBulk,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    user = _validate_user(db, user_id)

    # Validate conducted <= scheduled_count for each subject
    semester_id = user.get("semester_id")
    if semester_id:
        section = user.get("section", "A")
        batch = user.get("batch")
        scheduled = _count_scheduled_classes(db, semester_id, section, batch)

        # Fetch subject names for error messages
        try:
            subject_names = {
                s["id"]: s["name"]
                for s in db.table("subjects").select("id, name").eq("semester_id", semester_id).execute().data or []
            }
        except Exception:
            subject_names = {}

        for b in payload.baselines:
            max_scheduled = scheduled.get(b.subject_id, 0)
            if b.conducted > max_scheduled:
                name = subject_names.get(b.subject_id, b.subject_id)
                raise HTTPException(
                    status_code=400,
                    detail=f"conducted ({b.conducted}) exceeds scheduled ({max_scheduled}) for {name}",
                )

    rows = []
    for b in payload.baselines:
        row = {
            "user_id": user_id,
            "subject_id": b.subject_id,
            "conducted": b.conducted,
            "present": b.present,
        }
        existing = (
            db.table("attendance_baselines")
            .select("id")
            .eq("user_id", user_id)
            .eq("subject_id", b.subject_id)
            .execute()
        )
        if existing.data:
            db.table("attendance_baselines").update(
                {"conducted": b.conducted, "present": b.present}
            ).eq("id", existing.data[0]["id"]).execute()
        else:
            rows.append(row)

    if rows:
        db.table("attendance_baselines").insert(rows).execute()

    return {"message": "baselines set", "count": len(payload.baselines)}


@router.get("/baseline")
def get_baselines(
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    result = (
        db.table("attendance_baselines")
        .select("*, subjects(name, is_lab)")
        .eq("user_id", user_id)
        .execute()
    )
    return {"baselines": result.data}


# ─── Records ─────────────────────────────────────────────────


@router.post("/record")
def mark_record(
    record: AttendanceRecordCreate,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    """
    Mark a single attendance record. Upserts by (user_id, subject_id, date).

    Validates:
    - User exists
    - Subject exists in user's semester
    - Date has a scheduled class for user's section/batch
    - Date is not a holiday or off day
    - Status is present or absent
    """
    # 1. Validate user
    user = _validate_user(db, user_id)
    semester_id = user.get("semester_id")
    section = user.get("section", "A")
    batch = user.get("batch")

    if not semester_id:
        raise HTTPException(status_code=400, detail="User is not enrolled in a semester")

    # 2. Validate subject
    _validate_subject(db, record.subject_id, semester_id)

    # 3. Validate schedule (holiday + timetable)
    _validate_scheduled(db, semester_id, section, batch, record.subject_id, record.date)

    # 4. Upsert record
    existing = (
        db.table("attendance_records")
        .select("id")
        .eq("user_id", user_id)
        .eq("subject_id", record.subject_id)
        .eq("date", record.date.isoformat())
        .execute()
    )

    if existing.data:
        result = (
            db.table("attendance_records")
            .update({"status": record.status.value})
            .eq("id", existing.data[0]["id"])
            .execute()
        )
    else:
        result = db.table("attendance_records").insert({
            "user_id": user_id,
            "subject_id": record.subject_id,
            "date": record.date.isoformat(),
            "status": record.status.value,
        }).execute()

    return {"message": "record marked", "data": result.data[0]}


@router.post("/record/bulk")
def mark_records_bulk(
    payload: AttendanceRecordBulk,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    """Mark multiple attendance records at once. Each record is validated individually."""
    user = _validate_user(db, user_id)
    semester_id = user.get("semester_id")
    section = user.get("section", "A")
    batch = user.get("batch")

    if not semester_id:
        raise HTTPException(status_code=400, detail="User is not enrolled in a semester")

    created = 0
    updated = 0
    for r in payload.records:
        _validate_subject(db, r.subject_id, semester_id)
        _validate_scheduled(db, semester_id, section, batch, r.subject_id, r.date)

        existing = (
            db.table("attendance_records")
            .select("id")
            .eq("user_id", user_id)
            .eq("subject_id", r.subject_id)
            .eq("date", r.date.isoformat())
            .execute()
        )
        if existing.data:
            db.table("attendance_records").update(
                {"status": r.status.value}
            ).eq("id", existing.data[0]["id"]).execute()
            updated += 1
        else:
            db.table("attendance_records").insert({
                "user_id": user_id,
                "subject_id": r.subject_id,
                "date": r.date.isoformat(),
                "status": r.status.value,
            }).execute()
            created += 1

    return {"message": "records marked", "created": created, "updated": updated}


@router.get("/records")
def get_records(
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
    subject_id: str | None = None,
):
    query = db.table("attendance_records").select("*").eq("user_id", user_id)
    if subject_id:
        query = query.eq("subject_id", subject_id)
    result = query.order("date", desc=True).execute()
    return {"records": result.data}


@router.get("/records/today")
def get_today_records(
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
    target_date: str | None = None,
):
    if target_date:
        try:
            d = _date.fromisoformat(target_date)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD.")
    else:
        d = _date.today()

    result = (
        db.table("attendance_records")
        .select("subject_id, status, date")
        .eq("user_id", user_id)
        .eq("date", d.isoformat())
        .execute()
    )
    return {"date": d.isoformat(), "records": result.data or []}
