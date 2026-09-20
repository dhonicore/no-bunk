from fastapi import APIRouter, HTTPException
from app.core.database import get_db

router = APIRouter(prefix="/api/semesters", tags=["semesters"])


@router.get("")
def list_semesters():
    db = get_db()
    result = db.table("semester_config").select("*").order("created_at", desc=True).execute()
    return {"semesters": result.data}


@router.get("/{semester_id}")
def get_semester(semester_id: str):
    db = get_db()
    result = db.table("semester_config").select("*").eq("id", semester_id).execute()
    if not result.data:
        raise HTTPException(status_code=404, detail="Semester not found")
    return result.data[0]
