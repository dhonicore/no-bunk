from fastapi import APIRouter
from app.core.database import get_db

router = APIRouter(prefix="/api/overrides", tags=["overrides"])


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
