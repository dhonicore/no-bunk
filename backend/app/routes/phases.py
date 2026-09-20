from fastapi import APIRouter
from app.core.database import get_db

router = APIRouter(prefix="/api/phases", tags=["phases"])


@router.get("/semester/{semester_id}")
def get_phases(semester_id: str):
    db = get_db()
    result = (
        db.table("phases")
        .select("*")
        .eq("semester_id", semester_id)
        .order("start_date")
        .execute()
    )
    return {"phases": result.data}
