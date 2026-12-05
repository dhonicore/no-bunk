from fastapi import APIRouter
from app.core import db_ops
from app.core.database import get_db

router = APIRouter(prefix="/api/phases", tags=["phases"])


@router.get("/semester/{semester_id}")
def get_phases(semester_id: str):
    db = get_db()
    result = db_ops.read(
        "list phases",
        lambda: (
            db.table("phases")
            .select("id, semester_id, name, start_date, end_date, target_pct, is_active")
            .eq("semester_id", semester_id)
            .order("start_date")
            .limit(100)
            .execute()
        ),
    )
    return {"phases": result.data or []}
