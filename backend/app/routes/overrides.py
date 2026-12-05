from fastapi import APIRouter
from app.core import db_ops
from app.core.database import get_db

router = APIRouter(prefix="/api/overrides", tags=["overrides"])


@router.get("/semester/{semester_id}")
def get_overrides(semester_id: str):
    db = get_db()
    result = db_ops.read(
        "list overrides",
        lambda: (
            db.table("timetable_overrides")
            .select("id, semester_id, override_date, override_type, target_day_of_week, subject_id, notes")
            .eq("semester_id", semester_id)
            .order("override_date")
            .limit(1000)
            .execute()
        ),
    )
    return {"overrides": result.data or []}
