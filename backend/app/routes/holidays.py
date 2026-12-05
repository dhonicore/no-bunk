from fastapi import APIRouter
from app.core import db_ops
from app.core.database import get_db

router = APIRouter(prefix="/api/holidays", tags=["holidays"])


@router.get("/semester/{semester_id}")
def get_holidays(semester_id: str):
    db = get_db()
    result = db_ops.read(
        "list holidays",
        lambda: (
            db.table("holidays")
            .select("id, semester_id, date, name")
            .eq("semester_id", semester_id)
            .order("date")
            .limit(500)
            .execute()
        ),
    )
    return {"holidays": result.data or []}
