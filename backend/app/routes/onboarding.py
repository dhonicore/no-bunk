from datetime import date, timedelta
from fastapi import APIRouter, HTTPException, Depends
from supabase import Client
from app.core.database import get_user_db
from app.core.auth import get_current_user_id
from app.services.attendance import resolve_today_schedule

router = APIRouter(prefix="/api/onboarding", tags=["onboarding"])


@router.get("/scheduled-counts")
def get_scheduled_counts(
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
    section: str | None = None,
    batch: str | None = None,
):
    """
    Calculate how many classes have been scheduled for each subject
    from semester start to today, for the given section/batch.

    Reuses the existing timetable resolution engine.
    Labs count as 1 class (not 2 hours).
    TYL entries are excluded when the batch has a lab that day.
    """
    # ── Fetch user ───────────────────────────────────────────
    try:
        user_result = (
            db.table("users")
            .select("section, batch, semester_id")
            .eq("id", user_id)
            .execute()
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch user: {e}")

    if not user_result.data:
        raise HTTPException(status_code=404, detail="User not found")

    user = user_result.data[0]
    semester_id = user.get("semester_id")
    if not semester_id:
        raise HTTPException(status_code=400, detail="User has no semester assigned")

    user_section = section or user.get("section", "A")
    user_batch = batch or user.get("batch")

    # ── Fetch semester start ─────────────────────────────────
    try:
        sem_result = (
            db.table("semester_config")
            .select("start_date")
            .eq("id", semester_id)
            .execute()
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch semester: {e}")

    if not sem_result.data:
        raise HTTPException(status_code=404, detail="Semester not found")

    semester_start = date.fromisoformat(sem_result.data[0]["start_date"])
    today = date.today()

    if today < semester_start:
        return {
            "semester_start": semester_start.isoformat(),
            "today": today.isoformat(),
            "subjects": [],
        }

    # ── Fetch subjects ───────────────────────────────────────
    try:
        subjects_result = (
            db.table("subjects")
            .select("id, name, is_lab")
            .eq("semester_id", semester_id)
            .execute()
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch subjects: {e}")

    subjects = subjects_result.data or []
    if not subjects:
        return {
            "semester_start": semester_start.isoformat(),
            "today": today.isoformat(),
            "subjects": [],
        }

    # ── Fetch timetable, holidays, overrides ─────────────────
    try:
        entries_result = (
            db.table("timetable_entries")
            .select("*")
            .eq("semester_id", semester_id)
            .execute()
        )
        entries = entries_result.data or []
    except Exception:
        entries = []

    try:
        holidays_result = (
            db.table("holidays")
            .select("date")
            .eq("semester_id", semester_id)
            .execute()
        )
        holidays = [{"date": date.fromisoformat(h["date"]) if isinstance(h["date"], str) else h["date"]} for h in (holidays_result.data or [])]
    except Exception:
        holidays = []

    try:
        overrides_result = (
            db.table("timetable_overrides")
            .select("*")
            .eq("semester_id", semester_id)
            .execute()
        )
        overrides = overrides_result.data or []
        for o in overrides:
            if isinstance(o.get("override_date"), str):
                o["override_date"] = date.fromisoformat(o["override_date"])
    except Exception:
        overrides = []

    # ── Count scheduled classes per subject ──────────────────
    subject_counts: dict[str, int] = {s["id"]: 0 for s in subjects}
    subject_map: dict[str, str] = {s["id"]: s["name"] for s in subjects}

    current = semester_start
    while current <= today:
        if current.weekday() < 6:  # skip only Sunday
            classes = resolve_today_schedule(
                target_date=current,
                base_day_of_week=current.weekday(),
                entries=entries,
                holidays=holidays,
                overrides=overrides,
                section=user_section,
                batch=user_batch,
                subject_map=subject_map,
            )

            for cls in classes:
                sid = cls.get("subject_id", "")
                if sid in subject_counts:
                    subject_counts[sid] += 1

        current += timedelta(days=1)

    # ── Build response ───────────────────────────────────────
    result_subjects = []
    for s in subjects:
        result_subjects.append({
            "subject_id": s["id"],
            "name": s["name"],
            "is_lab": s.get("is_lab", False),
            "scheduled_count": subject_counts.get(s["id"], 0),
        })

    return {
        "semester_start": semester_start.isoformat(),
        "today": today.isoformat(),
        "subjects": result_subjects,
    }
