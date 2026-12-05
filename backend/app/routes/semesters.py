from fastapi import APIRouter, HTTPException
from app.core import db_ops
from app.core.database import get_db

router = APIRouter(prefix="/api/semesters", tags=["semesters"])


@router.get("")
def list_semesters():
    db = get_db()
    result = db_ops.read(
        "list semesters",
        lambda: (
            db.table("semester_config")
            .select("id, name, start_date, end_date")
            .order("created_at", desc=True)
            .limit(100)
            .execute()
        ),
    )
    return {"semesters": result.data or []}


@router.get("/{semester_id}")
def get_semester(semester_id: str):
    db = get_db()
    result = db_ops.read(
        "load semester",
        lambda: (
            db.table("semester_config")
            .select("id, name, start_date, end_date")
            .eq("id", semester_id)
            .execute()
        ),
    )
    if not result.data:
        raise HTTPException(status_code=404, detail="Semester not found")
    return result.data[0]
