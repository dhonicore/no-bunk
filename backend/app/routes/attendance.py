from datetime import date as _date
from fastapi import APIRouter, HTTPException, Depends, Request
from supabase import Client
from app.core.database import get_user_db
from app.core.auth import get_current_user_id, get_auth_claims
from app.routes.users import ensure_user_exists
from app.models.attendance import (
    AttendanceRecordCreate,
    AttendanceRecordBulk,
    AttendanceBaselineCreate,
    AttendanceBaselineBulk,
)
from app.services.attendance import is_holiday, effective_day_of_week
from app.services.semester import load_semester_context, SemesterContext

router = APIRouter(prefix="/api/attendance", tags=["attendance"])


# ─── Helpers ──────────────────────────────────────────────────


def _validate_user(db, user_id: str, claims: dict | None = None) -> dict:
    """Fetch and return user, provisioning first-time users instead of 404."""
    return ensure_user_exists(db, user_id, claims or {})


def _count_scheduled_classes(db, semester_id: str, section: str, batch: str | None) -> dict[str, int]:
    """
    Count scheduled classes per subject from semester start to today.

    Delegates to the single semester schedule engine (blackouts,
    holidays, overrides, lab-batch resolution included) — the same
    source that produces remaining_classes.
    """
    today = _date.today()
    try:
        ctx = load_semester_context(db, semester_id)
    except ValueError:
        return {}
    if today < ctx.start_date:
        return {}
    try:
        return ctx.past_counts(section, batch, today)
    except Exception:
        return {}


def _validate_subject_from_ctx(ctx: SemesterContext, subject_id: str) -> dict:
    """Validate subject exists in the cached semester context, or raise 404."""
    if subject_id in ctx.subject_map:
        return {"id": subject_id, "name": ctx.subject_map[subject_id]}
    raise HTTPException(status_code=404, detail="Subject not found or does not belong to this semester")


def _validate_scheduled_from_ctx(
    ctx: SemesterContext,
    section: str,
    batch: str | None,
    subject_id: str,
    target_date: _date,
):
    """
    Validate that the subject is scheduled for this user's section/batch on this date.
    Uses the cached SemesterContext instead of querying the DB directly.
    Raises 400 if not scheduled.
    """
    dow = target_date.weekday()

    if is_holiday(target_date, ctx.holidays):
        raise HTTPException(status_code=400, detail="Cannot record attendance on a holiday")

    effective_dow = effective_day_of_week(target_date, dow, ctx.overrides)

    if effective_dow is None:
        raise HTTPException(status_code=400, detail="No classes scheduled for this date (day off)")

    matched = False
    for e in ctx.entries:
        e_section = e.get("section", "")
        e_batch = e.get("batch")
        e_dow = e.get("day_of_week")
        e_subject = e.get("subject_id")

        if e_section != section or e_dow != effective_dow or e_subject != subject_id:
            continue

        # Batch filtering mirrors the engine's resolve_today_schedule logic:
        # - batch=None (theory): skip batch-specific entries
        # - batch set (lab): match theory (e_batch=None) or exact batch
        if batch is not None:
            if e_batch is not None and e_batch != batch:
                continue
        else:
            if e_batch is not None:
                continue

        matched = True
        break

    if not matched:
        raise HTTPException(
            status_code=400,
            detail=f"Subject is not scheduled for your section/batch on {target_date.isoformat()}",
        )


def _check_baseline_overlap(db, user_id: str, subject_id: str, target_date: _date) -> None:
    """
    Check if the target date falls within the baseline coverage period.
    If a baseline exists for this subject with as_of_date >= target_date,
    the attendance for this date is already included in the baseline.
    Raise 400 to prevent double-counting.
    """
    try:
        baseline = (
            db.table("attendance_baselines")
            .select("as_of_date")
            .eq("user_id", user_id)
            .eq("subject_id", subject_id)
            .execute()
        )
        if baseline.data and baseline.data[0].get("as_of_date"):
            as_of = _date.fromisoformat(baseline.data[0]["as_of_date"])
            if target_date <= as_of:
                raise HTTPException(
                    status_code=400,
                    detail=f"Attendance for {target_date.isoformat()} is already covered by baseline (up to {as_of.isoformat()}). Use onboarding to adjust past attendance.",
                )
    except HTTPException:
        raise
    except Exception:
        # If baseline check fails for any reason, allow the record (fail open)
        pass


# ─── Baselines ───────────────────────────────────────────────


@router.post("/baseline")
def set_baseline(
    payload: AttendanceBaselineBulk,
    request: Request,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    user = _validate_user(db, user_id, get_auth_claims(request))

    # Validate conducted <= scheduled_count for each subject
    semester_id = user.get("semester_id")
    as_of_date = _date.today()  # Baseline covers attendance up to today (inclusive)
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
            "as_of_date": as_of_date.isoformat(),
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
                {"conducted": b.conducted, "present": b.present, "as_of_date": as_of_date.isoformat()}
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
    request: Request,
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
    user = _validate_user(db, user_id, get_auth_claims(request))
    semester_id = user.get("semester_id")
    section = user.get("section", "A")
    batch = user.get("batch")

    if not semester_id:
        raise HTTPException(status_code=400, detail="User is not enrolled in a semester")

    # 2. Load semester context (cached after first call)
    try:
        ctx = load_semester_context(db, semester_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Semester not found")

    # 3. Validate subject + schedule using cached context (0 DB queries)
    _validate_subject_from_ctx(ctx, record.subject_id)
    _validate_scheduled_from_ctx(ctx, section, batch, record.subject_id, record.date)

    # 4. Check baseline overlap — prevent double-counting
    _check_baseline_overlap(db, user_id, record.subject_id, record.date)

    # 5. Upsert record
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
    request: Request,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    """Mark multiple attendance records at once. Each record is validated individually."""
    user = _validate_user(db, user_id, get_auth_claims(request))
    semester_id = user.get("semester_id")
    section = user.get("section", "A")
    batch = user.get("batch")

    if not semester_id:
        raise HTTPException(status_code=400, detail="User is not enrolled in a semester")

    # Load semester context once (cached after first call)
    try:
        ctx = load_semester_context(db, semester_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Semester not found")

    # Validate all subjects + schedules using cached context (0 DB queries per record)
    for r in payload.records:
        _validate_subject_from_ctx(ctx, r.subject_id)
        _validate_scheduled_from_ctx(ctx, section, batch, r.subject_id, r.date)

    # Check baseline overlap for all records
    for r in payload.records:
        _check_baseline_overlap(db, user_id, r.subject_id, r.date)

    # Batch-fetch existing records for this user in one query instead of N queries
    dates = [r.date.isoformat() for r in payload.records]
    existing_records = (
        db.table("attendance_records")
        .select("id, subject_id, date")
        .eq("user_id", user_id)
        .in_("date", dates)
        .execute()
    ).data or []

    existing_map = {
        (rec["subject_id"], rec["date"]): rec["id"]
        for rec in existing_records
    }

    # Batch upsert: separate into inserts and updates
    updates = []
    inserts = []
    created = 0
    updated = 0

    # Track keys we've already queued for insert in this batch
    seen_keys = {}

    for r in payload.records:
        key = (r.subject_id, r.date.isoformat())
        existing_id = existing_map.get(key)

        if existing_id:
            updates.append({"id": existing_id, "status": r.status.value})
            updated += 1
        elif key in seen_keys:
            # Duplicate within the same batch: update the earlier insert
            prev_idx = seen_keys[key]
            inserts[prev_idx] = {**inserts[prev_idx], "status": r.status.value}
            updated += 1
        else:
            seen_keys[key] = len(inserts)
            inserts.append({
                "user_id": user_id,
                "subject_id": r.subject_id,
                "date": r.date.isoformat(),
                "status": r.status.value,
            })
            created += 1

    # Execute batched DB operations
    for u in updates:
        db.table("attendance_records").update(
            {"status": u["status"]}
        ).eq("id", u["id"]).execute()

    if inserts:
        db.table("attendance_records").insert(inserts).execute()

    return {"message": "records marked", "created": created, "updated": updated}


@router.delete("/record")
def delete_record(
    subject_id: str,
    date: str,
    request: Request,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    """
    Delete one attendance record (undo a mark), returning to Unmarked.

    Idempotent: deleting a non-existent record succeeds with deleted=false,
    so retries are safe. Scoped to the authenticated user by both the
    query filter and RLS (records_delete_own) — a user can never delete
    another user's attendance.

    Validation is deliberately lighter than the record (POST) endpoint:
    user enrollment + subject membership only. Schedule state is NOT
    checked — undo must keep working after timetable edits, and removing
    a row can never corrupt calculations (it restores the unmarked state).
    """
    # 1. Validate user
    user = _validate_user(db, user_id, get_auth_claims(request))
    semester_id = user.get("semester_id")

    if not semester_id:
        raise HTTPException(status_code=400, detail="User is not enrolled in a semester")

    # 2. Load semester context (cached after first call)
    try:
        ctx = load_semester_context(db, semester_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Semester not found")

    # 3. Validate subject belongs to this semester (0 DB queries)
    _validate_subject_from_ctx(ctx, subject_id)

    # 4. Validate date format
    try:
        target_date = _date.fromisoformat(date)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD.")

    # 5. Delete scoped to the authenticated user
    result = (
        db.table("attendance_records")
        .delete()
        .eq("user_id", user_id)
        .eq("subject_id", subject_id)
        .eq("date", target_date.isoformat())
        .execute()
    )

    deleted_rows = result.data or []
    return {
        "message": "record deleted" if deleted_rows else "no record found",
        "deleted": bool(deleted_rows),
    }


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
