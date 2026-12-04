from fastapi import APIRouter
from app.core.database import get_db

router = APIRouter(prefix="/api/events", tags=["events"])


@router.get("/semester/{semester_id}")
def get_events(semester_id: str):
    db = get_db()
    result = (
        db.table("events")
        .select("id, semester_id, title, date, category, notes")
        .eq("semester_id", semester_id)
        .order("date")
        .limit(1000)
        .execute()
    )
    return {"events": result.data}
