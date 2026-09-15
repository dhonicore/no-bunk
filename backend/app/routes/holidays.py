from fastapi import APIRouter
from app.core.database import get_db
from app.models.holiday import HolidayCreate
from app.services.semester import invalidate_semester_cache

router = APIRouter(prefix="/api/holidays", tags=["holidays"])


@router.post("")
def create_holiday(payload: HolidayCreate):
    db = get_db()
    result = db.table("holidays").insert({
        "semester_id": payload.semester_id,
        "date": payload.date.isoformat(),
        "name": payload.name,
    }).execute()
    invalidate_semester_cache(payload.semester_id)
    return {"message": "holiday created", "data": result.data[0]}


@router.get("/semester/{semester_id}")
def get_holidays(semester_id: str):
    db = get_db()
    result = (
        db.table("holidays")
        .select("*")
        .eq("semester_id", semester_id)
        .order("date")
        .execute()
    )
    return {"holidays": result.data}


@router.delete("/{holiday_id}")
def delete_holiday(holiday_id: str):
    db = get_db()
    db.table("holidays").delete().eq("id", holiday_id).execute()
    invalidate_semester_cache()
    return {"message": "holiday deleted"}
