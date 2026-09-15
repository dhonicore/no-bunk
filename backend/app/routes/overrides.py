from fastapi import APIRouter
from app.core.database import get_db
from app.models.override import TimetableOverrideCreate
from app.services.semester import invalidate_semester_cache

router = APIRouter(prefix="/api/overrides", tags=["overrides"])


@router.post("")
def create_override(payload: TimetableOverrideCreate):
    db = get_db()
    result = db.table("timetable_overrides").insert({
        "semester_id": payload.semester_id,
        "override_date": payload.override_date.isoformat(),
        "override_type": payload.override_type.value,
        "target_day_of_week": payload.target_day_of_week,
        "notes": payload.notes,
    }).execute()
    invalidate_semester_cache(payload.semester_id)
    return {"message": "override created", "data": result.data[0]}


@router.get("/semester/{semester_id}")
def get_overrides(semester_id: str):
    db = get_db()
    result = (
        db.table("timetable_overrides")
        .select("*")
        .eq("semester_id", semester_id)
        .order("override_date")
        .execute()
    )
    return {"overrides": result.data}


@router.delete("/{override_id}")
def delete_override(override_id: str):
    db = get_db()
    db.table("timetable_overrides").delete().eq("id", override_id).execute()
    invalidate_semester_cache()
    return {"message": "override deleted"}
